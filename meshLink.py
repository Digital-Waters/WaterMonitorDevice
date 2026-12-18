"""Sends readings to a gateway over a Meshtastic modem.

Every reading is queued on disk and stays there until a gateway confirms it has
saved the reading to its own disk. The radio's built-in acknowledgement is not
enough: it only says a radio heard the packet.

The radio work runs in a child process (this file run as a script) with a time
limit, so a stuck modem or a crash in the Meshtastic library can never stop the
device from sampling.

Configured by [COMMS] in waterMonitor.ini; see the README.
"""
import json
import logging
import os
import queue
import re
import sqlite3
import subprocess
import sys
import time

import deviceClock
import meshCodec
import serviceWatchdog

QUEUE_FILE = os.path.join("payload", "meshQueue.db")
MODES = ("fallback", "always", "only")
SESSION_SECONDS = 240      # stop starting new sends after this long
CONNECT_SECONDS = 60       # how long the modem may take to answer


# --- configuration -----------------------------------------------------------

def parseComms(config, log):
    """Settings from [COMMS], or None when no usable mesh modem is configured.

    Never raises: a mistake here must not stop the device, which then carries on
    using wifi and its normal backlog.
    """
    if "COMMS" not in config or config["COMMS"].get("modem", "").strip().lower() != "meshtastic":
        return None
    section = config["COMMS"]
    try:
        gateways = []
        for node in section.get("dest", "").split(","):
            node = node.strip()
            if not node:
                continue
            if not re.fullmatch(r"(!|0x)?[0-9a-fA-F]{8}", node):
                raise ValueError(f"dest '{node}' is not a node ID such as !526dce4c")
            gateways.append(int(node[-8:], 16))
        if not gateways:
            raise ValueError("dest is missing; set it to the gateway's node ID")
        mode = section.get("mode", "fallback").strip().lower()
        if mode not in MODES:
            raise ValueError(f"mode '{mode}' is not one of {', '.join(MODES)}")
        return {
            "port": section.get("port", "").strip() or None,   # None: find it
            "gateways": gateways,
            "mode": mode,
            "channel": section.getint("ch", fallback=0),
            "requirePki": section.getboolean("require_pki", fallback=True),
            "ackTimeout": section.getint("ack_timeout", fallback=60),
            "maxPerCycle": max(1, section.getint("max_per_cycle", fallback=6)),
        }
    except ValueError as e:
        log.error(f"[COMMS] ignored, the mesh modem will NOT be used: {e}")
        return None


# --- queue -------------------------------------------------------------------

class MeshQueue:
    """Readings waiting for a gateway. SQLite, so a power cut cannot tear it."""

    def __init__(self, path=QUEUE_FILE):
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        try:
            self._open(path)
        except sqlite3.DatabaseError as e:
            if isinstance(e, sqlite3.OperationalError):
                raise   # locked or disk full, not a damaged file
            self.db.close()
            os.replace(path, f"{path}.damaged-{int(time.time())}")
            self._open(path)

    def _open(self, path):
        self.db = sqlite3.connect(path, timeout=30)
        self.db.execute("PRAGMA synchronous=FULL")
        with self.db:
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS queue (id INTEGER PRIMARY KEY, "
                "captured TEXT, record TEXT NOT NULL, in_backlog INTEGER NOT NULL)")
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS unsendable (record TEXT NOT NULL, reason TEXT)")

    def add(self, record, inBacklog):
        with self.db:
            self.db.execute(
                "INSERT INTO queue (captured, record, in_backlog) VALUES (?, ?, ?)",
                (record["capture_datetime"], json.dumps(record), int(inBacklog)))

    def count(self):
        return self.db.execute("SELECT COUNT(*) FROM queue").fetchone()[0]

    def nextBatch(self, limit):
        """The newest reading first so the dashboard stays current, then the
        oldest ones to work through any backlog."""
        newest = self.db.execute(
            "SELECT id, record FROM queue ORDER BY id DESC LIMIT 1").fetchall()
        rest = self.db.execute(
            "SELECT id, record FROM queue WHERE id < ? ORDER BY id LIMIT ?",
            (newest[0][0], limit - 1)).fetchall() if newest else []
        return [(rowId, json.loads(record)) for rowId, record in newest + rest]

    def remove(self, rowId):
        with self.db:
            self.db.execute("DELETE FROM queue WHERE id = ?", (rowId,))

    def setAside(self, rowId, reason):
        """Move a reading that can never be sent out of the way, but keep it."""
        with self.db:
            self.db.execute(
                "INSERT INTO unsendable SELECT record, ? FROM queue WHERE id = ?",
                (reason, rowId))
            self.db.execute("DELETE FROM queue WHERE id = ?", (rowId,))

    def dropUploaded(self, stillInBacklog):
        """Forget readings that wifi has since delivered: those that were also
        in the wifi backlog and no longer are."""
        keep = set(stillInBacklog)
        rows = self.db.execute(
            "SELECT id, captured FROM queue WHERE in_backlog = 1").fetchall()
        with self.db:
            self.db.executemany(
                "DELETE FROM queue WHERE id = ?",
                [(rowId,) for rowId, captured in rows if captured not in keep])

    def close(self):
        self.db.close()


def enqueue(record, log, inBacklog=False):
    try:
        meshQueue = MeshQueue()
        try:
            meshQueue.add(record, inBacklog)
        finally:
            meshQueue.close()
        return True
    except Exception as e:
        log.error(f"Could not queue reading for the mesh: {e}")
        return False


def dropUploaded(stillInBacklog, log):
    try:
        meshQueue = MeshQueue()
        try:
            meshQueue.dropUploaded(stillInBacklog)
        finally:
            meshQueue.close()
    except Exception as e:
        log.error(f"Could not tidy the mesh queue: {e}")


def _runChild(args, limit):
    """(output, exit code), the code being None if it had to be stopped. Keeps
    telling systemd we are alive, since a session can take many minutes."""
    process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    deadline = time.monotonic() + limit
    while True:
        serviceWatchdog.ping()
        left = max(0.0, deadline - time.monotonic())
        try:
            output, _ = process.communicate(
                timeout=min(left, serviceWatchdog.PING_EVERY_SECONDS))
            return output, process.returncode
        except subprocess.TimeoutExpired:
            if time.monotonic() >= deadline:
                process.kill()
                return process.communicate()[0], None


def send(comms, deviceID, interval, log):
    """Run one radio session in a child process. Never raises, never hangs.
    interval (seconds between readings) tells the server when to expect us."""
    args = [sys.executable, os.path.abspath(__file__), json.dumps(comms), deviceID,
            str(interval)]
    # Longest honest run: connect, a full session, one last ask of every gateway.
    limit = (CONNECT_SECONDS + SESSION_SECONDS + 60
             + comms["ackTimeout"] * len(comms["gateways"]))
    output, failure = b"", None
    try:
        output, exitCode = _runChild(args, limit)
        if exitCode is None:
            failure = "timed out and was stopped"
        elif exitCode != 0:
            failure = f"exit code {exitCode}"
    except Exception as e:
        failure = str(e)
    for line in (output or b"").decode("utf-8", "replace").splitlines():
        if line.strip():
            log.info(f"mesh: {line}")
    if failure:
        log.warning(f"Mesh session incomplete ({failure}); unsent readings stay queued.")
    return failure is None


# --- radio session (child process) -------------------------------------------

class GatewayLink:
    """Request/reply with the configured gateways over an open interface."""

    def __init__(self, iface, comms, log):
        from pubsub import pub
        self.iface, self.comms, self.log = iface, comms, log
        self.gateways = list(comms["gateways"])
        self.replies = queue.Queue()
        pub.subscribe(self._onReceive, "meshtastic.receive")

    def close(self):
        from pubsub import pub
        pub.unsubscribe(self._onReceive, "meshtastic.receive")

    def _onReceive(self, packet, interface):
        if interface is not self.iface:
            return
        decoded = packet.get("decoded", {})
        if decoded.get("portnum") != "TEXT_MESSAGE_APP" or packet.get("from") not in self.gateways:
            return
        # A forged reply could delete a reading, so insist on an encrypted
        # direct message, which proves who sent it.
        if self.comms["requirePki"] and not packet.get("pkiEncrypted"):
            self.log.warning("Ignored a gateway reply that was not PKI encrypted")
            return
        reply = meshCodec.decode(decoded.get("payload", b"").decode("utf-8", "replace"))
        if reply:
            self.replies.put(reply)

    def ask(self, text, accept):
        """Send text to each gateway in turn until one gives a reply that
        accept() approves. Returns the reply, or None."""
        for gateway in list(self.gateways):
            self.iface.sendText(text, destinationId=gateway, wantAck=True,
                                channelIndex=self.comms["channel"])
            deadline = time.monotonic() + self.comms["ackTimeout"]
            while True:
                try:
                    reply = self.replies.get(timeout=max(0.0, deadline - time.monotonic()))
                except queue.Empty:
                    self.log.warning(f"No reply from gateway !{gateway:08x}")
                    break
                if accept(reply):
                    # Start with the one that works for the rest of the session.
                    self.gateways.remove(gateway)
                    self.gateways.insert(0, gateway)
                    return reply
        return None


def runSession(iface, comms, deviceID, log, interval=None, sessionSeconds=SESSION_SECONDS):
    """Deliver queued readings. True if nothing that was tried went unanswered."""
    started = time.monotonic()
    meshQueue = MeshQueue()
    link = GatewayLink(iface, comms, log)
    try:
        if not deviceClock.isTrusted():
            reply = link.ask(meshCodec.encodeHello(deviceID), lambda r: "now" in r)
            if reply is None:
                log.warning("No gateway answered; will retry next cycle")
                return False
            deviceClock.learn(reply["now"])
            log.info("Clock set from the gateway")

        for rowId, record in meshQueue.nextBatch(comms["maxPerCycle"]):
            if time.monotonic() - started > sessionSeconds:
                log.info("Session time used up; the rest wait for the next cycle")
                break
            record = deviceClock.restamp(record)
            try:
                text = meshCodec.encodeReading(
                    record, pending=meshQueue.count() - 1,
                    unsure=deviceClock.UNSURE_KEY in record, interval=interval)
                captured = meshCodec.captureEpoch(record["capture_datetime"])
            except (KeyError, TypeError, ValueError) as e:
                log.error(f"Queued reading {rowId} cannot be sent, setting aside: {e}")
                meshQueue.setAside(rowId, str(e))
                continue
            reply = link.ask(text, lambda r: r.get("ack") == captured)
            if reply is None:
                log.warning(f"Reading {record['capture_datetime']} not confirmed; kept")
                return False
            deviceClock.learn(reply.get("now"))
            meshQueue.remove(rowId)
            log.info(f"Reading {record['capture_datetime']} confirmed by the gateway")
        log.info(f"{meshQueue.count()} reading(s) still queued")
        return True
    finally:
        link.close()
        meshQueue.close()


def _childMain():
    logging.basicConfig(stream=sys.stdout, level=logging.WARNING, format="%(message)s")
    log = logging.getLogger("meshLink")
    log.setLevel(logging.INFO)
    comms, deviceID, interval = json.loads(sys.argv[1]), sys.argv[2], int(sys.argv[3])
    try:
        from meshtastic.serial_interface import SerialInterface
    except ImportError as e:
        log.error(f"The meshtastic package is not installed ({e}); run tools/install.sh")
        return 2
    if comms["port"] and not os.path.exists(comms["port"]):
        log.error(f"No modem at {comms['port']}")
        return 3
    iface = None
    try:
        iface = SerialInterface(devPath=comms["port"], noNodes=True,
                                timeout=CONNECT_SECONDS)
        return 0 if runSession(iface, comms, deviceID, log, interval) else 1
    except Exception as e:
        log.error(f"Mesh session failed: {type(e).__name__}: {e}")
        return 4
    finally:
        if iface is not None:
            iface.close()


if __name__ == "__main__":
    code = _childMain()
    sys.stdout.flush()
    os._exit(code)   # the library's threads can otherwise keep the process alive
