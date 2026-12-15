"""UTC timestamps for a device that may have no internet time.

A Pi without a battery-backed clock boots with roughly the time it was last
shut down, and only NTP corrects it. A mesh-only device never reaches NTP, so
its gateway sends the time in every reply instead (see meshLink.py).

The service user may not set the system clock, so the correction is kept as an
"anchor": UTC minus the monotonic clock, which counts from boot and never jumps.

A reading taken before any trusted time is known is marked with the boot it
belongs to and its monotonic time. Once an anchor for that boot is learned,
restamp() works out when the reading was really taken. The FIRST anchor of a
boot is used for that and never changes, so every copy of a reading (mesh queue
and wifi backlog) gets the identical timestamp and the API can spot duplicates.

Only used when a Meshtastic modem is configured.
"""
import json
import os
import time
from datetime import datetime, timezone

STATE_FILE = os.path.join("payload", "clockState.json")
NTP_SYNCED_FLAG = "/run/systemd/timesync/synchronized"
BOOT_ID_FILE = "/proc/sys/kernel/random/boot_id"

UNSURE_KEY = "clock_unsure"
EARLIEST_SANE = 1767225600   # 2026-01-01; anything older is not a real time
KEEP_BOOTS = 50
MAX_DRIFT_SECONDS = 10       # re-anchor only past normal radio delay


def _bootId():
    try:
        with open(BOOT_ID_FILE) as f:
            return f.read().strip()
    except OSError:
        return "unknown"


def _ntpSynced():
    return os.path.exists(NTP_SYNCED_FLAG)


def _load():
    try:
        with open(STATE_FILE) as f:
            state = json.load(f)
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(state):
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, STATE_FILE)


def _iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def learn(utcEpoch):
    """Record trusted time (from a gateway or NTP) for the current boot."""
    if not isinstance(utcEpoch, (int, float)) or utcEpoch < EARLIEST_SANE:
        return
    boot, anchor = _bootId(), utcEpoch - time.monotonic()
    state = _load()
    entry = state.pop(boot, None)
    if entry is None:
        entry = {"first": anchor, "current": anchor}
    elif abs(entry["current"] - anchor) > MAX_DRIFT_SECONDS:
        entry["current"] = anchor
    else:
        return
    state[boot] = entry      # re-inserted last, so the oldest boots drop off
    _save(dict(list(state.items())[-KEEP_BOOTS:]))


def isTrusted():
    return _ntpSynced() or _bootId() in _load()


def stamp():
    """(ISO UTC timestamp, marker). marker is None when the time is trusted."""
    if _ntpSynced():
        learn(time.time())
        return _iso(time.time()), None
    entry = _load().get(_bootId())
    if entry:
        return _iso(entry["current"] + time.monotonic()), None
    return _iso(time.time()), {"boot": _bootId(), "mono": time.monotonic()}


def restamp(record):
    """A copy of record with its true capture time if that is now known.
    Otherwise the record is returned as it is, still carrying its marker."""
    marker = record.get(UNSURE_KEY)
    if not marker:
        return record
    entry = _load().get(marker.get("boot"))
    if not entry:
        return record
    fixed = dict(record)
    fixed["capture_datetime"] = _iso(entry["first"] + marker["mono"])
    del fixed[UNSURE_KEY]
    return fixed
