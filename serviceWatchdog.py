"""Tells systemd the program is still making progress.

dw_monitor.service sets WatchdogSec: if ping() is not called for that long, the
program is stuck (a hung camera, a blocked bus) and systemd restarts it. Does
nothing when not run by systemd.
"""
import os
import socket
import time

PING_EVERY_SECONDS = 30


def ping():
    address = os.environ.get("NOTIFY_SOCKET")
    if not address:
        return
    if address.startswith("@"):
        address = "\0" + address[1:]
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.connect(address)
            s.send(b"WATCHDOG=1")
    except OSError:
        pass


def sleep(seconds):
    """time.sleep() that keeps pinging, so a long interval is not a hang."""
    end = time.monotonic() + seconds
    while True:
        ping()
        left = end - time.monotonic()
        if left <= 0:
            return
        time.sleep(min(left, PING_EVERY_SECONDS))
