"""Reads waterMonitor.ini. The program never writes to that file.

It holds the device's API key, so a mistake in it must not cost us the key.
Each time it loads cleanly a private copy is kept; if it is later broken or
missing, the device runs from that copy. With no usable copy either, the device
keeps sampling and saves its readings until the file is fixed.
"""
import os
from configparser import ConfigParser, Error

CONFIG_FILE = "waterMonitor.ini"
LAST_GOOD_FILE = "waterMonitor.last-good.ini"
PLACEHOLDER_KEYS = ("YOUR_API_KEY_HERE", "12345abcde")


def _meshOnly(config):
    """A device that only ever talks to a mesh gateway; the API key is there."""
    return (config.get("COMMS", "modem", fallback="").strip().lower() == "meshtastic"
            and config.get("COMMS", "mode", fallback="").strip().lower() == "only")


def canUpload(config):
    """Whether [SECRETS] holds what is needed to reach the API."""
    key = config.get("SECRETS", "apiKey", fallback="").strip()
    url = config.get("SECRETS", "apiURL", fallback="").strip()
    return bool(url and key and key not in PLACEHOLDER_KEYS)


def _read(path):
    """The parsed file. Raises ValueError saying what is wrong with it."""
    config = ConfigParser(interpolation=None)
    try:
        # utf-8-sig: Windows editors may add a byte-order mark.
        with open(path, encoding="utf-8-sig") as f:
            config.read_file(f)
        if int(config["GENERAL"]["sleepInterval"]) < 1:
            raise ValueError("sleepInterval must be at least 1")
        if _meshOnly(config):
            return config
        for key in ("apiURL", "apiKey"):
            if not config["SECRETS"][key].strip():
                raise ValueError(f"{key} is blank")
    except KeyError as e:
        raise ValueError(f"{e} is missing")
    except (OSError, Error, ValueError) as e:
        raise ValueError(" ".join(str(e).split()))
    if config["SECRETS"]["apiKey"].strip() in PLACEHOLDER_KEYS:
        raise ValueError("apiKey is still the placeholder")
    return config


def _keepCopy():
    with open(CONFIG_FILE, "rb") as f:
        content = f.read()
    try:
        with open(LAST_GOOD_FILE, "rb") as f:
            if f.read() == content:
                return
    except OSError:
        pass
    tmp = LAST_GOOD_FILE + ".tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(tmp, flags, 0o600), "wb") as f:
        f.write(content)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, LAST_GOOD_FILE)


def load():
    """(config, source, problem). source is "file", "lastGood" or "none"; config
    is empty for "none". problem is the text to log, or None. Never raises."""
    try:
        config = _read(CONFIG_FILE)
    except ValueError as e:
        problem = f"{CONFIG_FILE} is not usable: {e}."
    else:
        try:
            _keepCopy()
        except OSError as e:
            return config, "file", f"Could not save {LAST_GOOD_FILE}: {e}"
        return config, "file", None
    try:
        return _read(LAST_GOOD_FILE), "lastGood", f"{problem} Running from the last good copy."
    except ValueError:
        return (ConfigParser(interpolation=None), "none",
                f"{problem} There is no good copy, so readings are saved but NOT uploaded.")


def intSetting(config, key, default, minimum=0, maximum=None):
    """An optional [GENERAL] number; default when absent or invalid."""
    try:
        value = config.getint("GENERAL", key, fallback=default)
    except ValueError:
        return default
    if value < minimum or (maximum is not None and value > maximum):
        return default
    return value
