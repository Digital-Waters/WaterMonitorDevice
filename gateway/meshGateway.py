#!/usr/bin/env python3
"""Digital Waters mesh gateway: Meshtastic on one side, the HTTPS API on the other.

Runs on a machine with internet and its own Meshtastic node -- NOT on a
monitoring device. For every reading that arrives it:

  1. checks the sending node against devices.csv,
  2. saves the reading to an SQLite inbox on disk,
  3. replies to the device, which only then deletes its own copy,
  4. uploads it to the API, retrying until the API answers.

Two or more gateways can run at once. A device tries them in order, and the API
ignores a reading it already has, so overlap is harmless.

Usage: meshGateway.py [config.ini]            run the gateway
       meshGateway.py [config.ini] --status   show what is waiting or rejected
       meshGateway.py [config.ini] --retry    queue rejected readings again
"""
import csv
import json
import logging
import os
import sqlite3
import sys
import threading
import time
from configparser import ConfigParser

import requests

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import meshCodec  # noqa: E402  (shared with the device, lives at the repo root)

log = logging.getLogger("meshGateway")

# These say the reading itself is unacceptable, so resending cannot help.
# Anything else (no network, 5xx, 429, a bad key, an unregistered device) can be
# fixed on our side, so the reading waits.
REJECT_CODES = (400, 413, 422)
MAX_RETRY_SECONDS = 3600
TIMEOUT_SECONDS = 15
OUTAGE_PAUSE_SECONDS = 30   # between attempts while the API is unreachable
BAD_KEY_CODES = (401, 403)
BAD_KEY_PAUSE_SECONDS = 300
PLACEHOLDER_KEY = "YOUR_API_KEY_HERE"


class Devices:
    """devices.csv: node_id,device_code. Re-read whenever it changes."""

    def __init__(self, path):
        self.path, self.mtime, self.byNode = path, None, {}
        self._refresh()   # fail at startup if the file is missing or invalid

    def _refresh(self):
        mtime = os.stat(self.path).st_mtime_ns
        if mtime == self.mtime:
            return
        byNode = {}
        with open(self.path, newline="", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                byNode[int(row["node_id"].strip()[-8:], 16)] = row["device_code"].strip()
        self.byNode, self.mtime = byNode, mtime
        log.info(f"Loaded {len(byNode)} device(s) from {self.path}")

    def forNode(self, node):
        """The serial of the device this node is fitted to, or None."""
        try:
            self._refresh()
        except (OSError, KeyError, ValueError, AttributeError) as e:
            log.error(f"Could not re-read {self.path}, using the last good copy: {e}")
        return self.byNode.get(node)


class Inbox:
    """Every reading ever received, with its upload state."""

    def __init__(self, path):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        # Readings arrive on the Meshtastic library's thread, uploads run on main.
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path, timeout=30, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA synchronous=FULL")
        with self.db:
            self.db.execute("""
                CREATE TABLE IF NOT EXISTS readings (
                    device_code TEXT NOT NULL,
                    captured    REAL NOT NULL,
                    body        TEXT NOT NULL,
                    node        TEXT NOT NULL,
                    received_at REAL NOT NULL,
                    pending     INTEGER,
                    interval    INTEGER,
                    state       TEXT NOT NULL DEFAULT 'waiting',
                    attempts    INTEGER NOT NULL DEFAULT 0,
                    next_try    REAL NOT NULL DEFAULT 0,
                    note        TEXT,
                    PRIMARY KEY (device_code, captured))""")

    def add(self, body, captured, node, pending, interval):
        """True if new, False if already held. On disk once this returns."""
        with self.lock, self.db:
            cursor = self.db.execute(
                "INSERT OR IGNORE INTO readings "
                "(device_code, captured, body, node, received_at, pending, interval) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (body["deviceCode"], captured, json.dumps(body), node, time.time(),
                 pending, interval))
            return cursor.rowcount == 1

    def due(self, now, limit=50):
        with self.lock:
            return self.db.execute(
                "SELECT rowid, * FROM readings WHERE state = 'waiting' AND next_try <= ? "
                "ORDER BY captured LIMIT ?", (now, limit)).fetchall()

    def mark(self, rowId, state, attempts, nextTry=0, note=None):
        with self.lock, self.db:
            self.db.execute(
                "UPDATE readings SET state = ?, attempts = ?, next_try = ?, note = ? "
                "WHERE rowid = ?", (state, attempts, nextTry, note, rowId))

    def retryNow(self):
        """Forget earlier delays; a restart usually means something was fixed."""
        with self.lock, self.db:
            self.db.execute("UPDATE readings SET next_try = 0 WHERE state = 'waiting'")

    def retryRejected(self):
        with self.lock, self.db:
            return self.db.execute(
                "UPDATE readings SET state = 'waiting', next_try = 0 "
                "WHERE state = 'rejected'").rowcount

    def summary(self):
        with self.lock:
            return self.db.execute(
                "SELECT device_code, state, COUNT(*) AS n, MAX(captured) AS latest, "
                "MAX(note) AS note FROM readings GROUP BY device_code, state "
                "ORDER BY device_code, state").fetchall()


def _count(value):
    """value if it is a sensible positive whole number, else None."""
    return value if type(value) is int and 0 < value < 2 ** 31 else None


def handleText(node, pkiEncrypted, text, devices, inbox, requirePki=True):
    """Process one text message. Returns the reply to send, or None.

    Strangers get no reply: on a shared mesh that would only waste airtime.
    """
    message = meshCodec.decode(text)
    if message is None:
        return None     # ordinary chat
    name = f"!{node:08x}"
    deviceCode = devices.forNode(node)
    if deviceCode is None:
        log.warning(f"Message from {name}, which is not in devices.csv; ignored")
        return None
    if requirePki and not pkiEncrypted:
        # Without PKI anyone holding the channel key could pose as this node.
        log.warning(f"Message from {name} was not PKI encrypted; ignored")
        return None
    if message.get("d") != meshCodec.deviceTag(deviceCode):
        log.error(f"{name} is listed as device {deviceCode} but says it is "
                  f"'{message.get('d')}'. Was the modem moved? Ignored; fix devices.csv")
        return None
    if message.get("hi"):
        return meshCodec.encodeReply(time.time())
    try:
        body = meshCodec.captureBody(message, deviceCode)
    except ValueError as e:
        log.error(f"Unusable reading from {name}: {e}")
        return None
    isNew = inbox.add(body, message["t"], name,
                      _count(message.get("n")), _count(message.get("i")))
    log.info(f"{deviceCode} {body['captureDateTime']} "
             f"{'saved' if isNew else 'already held, confirming again'}")
    return meshCodec.encodeReply(time.time(), ack=message["t"])


class Uploader:
    def __init__(self, inbox, apiKey, apiUrl, statusUrl=None, session=None):
        self.inbox, self.headers = inbox, {"x-api-key": apiKey}
        self.apiUrl, self.statusUrl = apiUrl, statusUrl
        self.session = session or requests.Session()
        self.pausedUntil = 0

    def step(self, now=None):
        """Upload whatever is due. Returns how many readings were delivered."""
        now = time.time() if now is None else now
        if now < self.pausedUntil:
            return 0
        latest = {}
        delivered = 0
        for row in self.inbox.due(now):
            attempts = row["attempts"] + 1
            retryAt = now + min(MAX_RETRY_SECONDS, 30 * 2 ** min(attempts - 1, 10))
            try:
                response = self.session.post(
                    self.apiUrl, data=row["body"], timeout=TIMEOUT_SECONDS,
                    headers={"Content-Type": "application/json", **self.headers})
            except requests.RequestException as e:
                # The network is down, not this reading, so leave the others due.
                log.warning(f"API unreachable, will retry: {type(e).__name__}")
                self.inbox.mark(row["rowid"], "waiting", attempts, retryAt, type(e).__name__)
                self.pausedUntil = now + OUTAGE_PAUSE_SECONDS
                break
            label = f"{row['device_code']} captured {row['captured']:.0f}"
            if response.status_code in (200, 201):
                self.inbox.mark(row["rowid"], "sent", attempts)
                log.info(f"{label} uploaded ({response.status_code})")
                latest[row["device_code"]] = row
                delivered += 1
                continue
            note = f"{response.status_code} {response.text[:200]}"
            if response.status_code in BAD_KEY_CODES:
                # Our key, so every reading would get the same answer.
                log.error(f"The API refused this gateway's API key; check gateway.ini: {note}")
                self.inbox.mark(row["rowid"], "waiting", attempts, now, note)
                self.pausedUntil = now + BAD_KEY_PAUSE_SECONDS
                break
            if response.status_code in REJECT_CODES:
                log.error(f"{label} REJECTED by the API, kept for review: {note}")
                self.inbox.mark(row["rowid"], "rejected", attempts, note=note)
            else:
                log.error(f"{label} not accepted yet, will retry: {note}")
                self.inbox.mark(row["rowid"], "waiting", attempts, retryAt, note)
        for deviceCode, row in latest.items():
            self._checkIn(deviceCode, row["pending"], row["interval"])
        return delivered

    def _checkIn(self, deviceCode, pending, interval):
        """Check in for a device that cannot, so the admin site does not show it
        as offline. Best effort."""
        if not self.statusUrl:
            return
        body = {"deviceCode": deviceCode, "syncStatus": "realtime", "via": "meshtastic",
                "backlog": {"pendingRecords": pending or 0}}
        if interval:
            # Decides how long a silence counts as offline.
            body["config"] = {"sleepIntervalSec": interval}
        try:
            response = self.session.post(
                self.statusUrl, timeout=TIMEOUT_SECONDS, headers=self.headers, json=body)
            if response.status_code not in (200, 201, 204):
                log.warning(f"Check-in for {deviceCode} refused: {response.status_code}")
        except requests.RequestException as e:
            log.warning(f"Check-in for {deviceCode} failed: {type(e).__name__}")


def connect(config):
    """Open the radio: [RADIO] host for a node on the network, else port (USB)."""
    host = config.get("RADIO", "host", fallback="").strip()
    if host:
        from meshtastic.tcp_interface import TCPInterface
        return TCPInterface(hostname=host, timeout=60)
    from meshtastic.serial_interface import SerialInterface
    port = config.get("RADIO", "port", fallback="").strip()
    if port and not os.path.exists(port):
        raise OSError(f"no radio at {port}")
    return SerialInterface(devPath=port or None, timeout=60)


def makeReceiver(devices, inbox, requirePki, channel):
    def onReceive(packet, interface):
        try:
            decoded = packet.get("decoded", {})
            if decoded.get("portnum") != "TEXT_MESSAGE_APP":
                return
            if interface.myInfo is None or packet.get("to") != interface.myInfo.my_node_num:
                return
            text = decoded.get("payload", b"").decode("utf-8", "replace")
            reply = handleText(packet["from"], bool(packet.get("pkiEncrypted")), text,
                               devices, inbox, requirePki)
            if reply:
                interface.sendText(reply, destinationId=packet["from"], wantAck=True,
                                   channelIndex=channel)
        except Exception:
            # No reply went out, so the device keeps the reading and resends it.
            log.exception("Could not process a message")
    return onReceive


def run(config, inbox, devices):
    from pubsub import pub

    apiKey = config.get("API", "api_key", fallback="").strip()
    if apiKey in ("", PLACEHOLDER_KEY):
        raise ValueError("set api_key in gateway.ini")
    inbox.retryNow()

    lost = threading.Event()
    onReceive = makeReceiver(devices, inbox,
                             config.getboolean("RADIO", "require_pki", fallback=True),
                             config.getint("RADIO", "channel", fallback=0))

    def onLost(interface):
        lost.set()

    pub.subscribe(onReceive, "meshtastic.receive")
    pub.subscribe(onLost, "meshtastic.connection.lost")
    uploader = Uploader(inbox, apiKey, config["API"]["captures_url"].strip(),
                        config.get("API", "status_url", fallback="").strip())

    iface = connect(config)
    log.info(f"Listening as node !{iface.myInfo.my_node_num:08x}")
    heartbeat = time.monotonic()
    while not lost.wait(2):
        uploader.step()
        if time.monotonic() - heartbeat > 60:
            iface.sendHeartbeat()   # raises if the radio has gone away
            heartbeat = time.monotonic()
    raise OSError("lost the connection to the radio")


def main(argv):
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
    log.setLevel(logging.INFO)
    flags = [a for a in argv if a.startswith("--")]
    paths = [a for a in argv if not a.startswith("--")]
    path = os.path.abspath(paths[0] if paths else "gateway.ini")
    config = ConfigParser(interpolation=None)
    if not config.read(path, encoding="utf-8"):
        log.error(f"Cannot read {path}; copy gateway.example.ini to get started")
        return 2
    base = os.path.dirname(path)    # relative paths are relative to the config
    inbox = Inbox(os.path.join(base, config.get("FILES", "inbox", fallback="inbox.db")))

    if "--status" in flags:
        for row in inbox.summary():
            latest = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(row["latest"]))
            print(f"{row['device_code']}  {row['state']:<9} {row['n']:>6}  latest {latest}"
                  f"  {row['note'] or ''}")
        return 0
    if "--retry" in flags:
        print(f"{inbox.retryRejected()} rejected reading(s) queued again")
        return 0
    try:
        devices = Devices(os.path.join(base, config.get("FILES", "devices", fallback="devices.csv")))
        run(config, inbox, devices)
    except KeyboardInterrupt:
        return 0
    except Exception as e:
        # systemd restarts us, which is also how we reconnect to the radio.
        log.error(f"Stopping: {type(e).__name__}: {e}")
        return 1


if __name__ == "__main__":
    code = main(sys.argv[1:])
    sys.stdout.flush()
    os._exit(code)   # the library's threads can otherwise keep the process alive
