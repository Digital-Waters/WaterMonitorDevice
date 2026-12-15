"""Keeps photos from filling the SD card.

Runs before every capture. Checking how full the card is costs almost nothing,
so there is no need to wait for a daily check. Once usage reaches startPercent:

  1. uploaded photos are deleted, oldest first, until usage is at stopPercent;
  2. only if that is not enough, photos still waiting to upload are deleted,
     oldest first, just until usage is back under startPercent. Their readings
     are kept and upload without a photo.

If something other than photos is filling the card, deleting unsent photos would
lose them for nothing, so they are kept until usage reaches CRITICAL_PERCENT.
"""
import json
import os
import shutil
import time
from datetime import datetime, timezone

DEVICE_DIR = os.path.dirname(os.path.abspath(__file__))
IMAGE_DIR = os.path.join(DEVICE_DIR, "images")
STATE_FILE = os.path.join(DEVICE_DIR, "payload", "imageCleanup.json")
IMAGE_TYPES = (".jpg", ".jpeg", ".png")

CRITICAL_PERCENT = 95
COUNT_EVERY_SECONDS = 3600   # walking a large image folder is slow on a Pi Zero

_count = {"at": None, "images": None, "imageMB": None}


def usage():
    """(percent used, bytes used, bytes usable), counted the way df does."""
    disk = shutil.disk_usage(DEVICE_DIR)
    usable = disk.used + disk.free
    return 100.0 * disk.used / usable, disk.used, usable


def _images():
    """[(modified, size, path)], oldest first."""
    found = []
    for folder, _, names in os.walk(IMAGE_DIR):
        for name in names:
            if name.lower().endswith(IMAGE_TYPES):
                path = os.path.join(folder, name)
                try:
                    info = os.stat(path)
                except OSError:
                    continue
                found.append((info.st_mtime, info.st_size, path))
    return sorted(found)


def _key(path):
    return os.path.normcase(os.path.normpath(os.path.join(DEVICE_DIR, path)))


def _delete(images, excess, log):
    """Delete from the front of images until excess bytes are freed."""
    freed = deleted = 0
    for _, size, path in images:
        if freed >= excess:
            break
        try:
            os.remove(path)
        except OSError as e:
            log.error(f"Could not delete {path}: {e}")
            continue
        freed += size
        deleted += 1
        try:
            os.rmdir(os.path.dirname(path))   # only succeeds once the day is empty
        except OSError:
            pass
    return deleted, freed


def _loadState():
    try:
        with open(STATE_FILE) as f:
            state = json.load(f)
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def _saveState(state, log):
    tmp = STATE_FILE + ".tmp"
    try:
        os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
        with open(tmp, "w") as f:
            json.dump(state, f)
        os.replace(tmp, STATE_FILE)
    except OSError as e:
        log.warning(f"Could not write {STATE_FILE}: {e}")


def run(log, unsentImages, startPercent=80, stopPercent=70):
    """unsentImages() returns the image paths still waiting to upload; it is only
    called when a cleanup is needed. Never raises."""
    try:
        _run(log, unsentImages, startPercent, stopPercent)
    except Exception as e:
        log.error(f"Image cleanup failed: {type(e).__name__}: {e}")


def _run(log, unsentImages, startPercent, stopPercent):
    percent, used, usable = usage()
    if percent < startPercent:
        return
    log.warning(f"SD card is {percent:.1f}% full (limit {startPercent}%); "
                "deleting the oldest photos")

    waiting = {_key(path) for path in unsentImages()}
    images = _images()
    uploaded = [i for i in images if _key(i[2]) not in waiting]
    unsent = [i for i in images if _key(i[2]) in waiting]

    deleted, freed = _delete(uploaded, used - usable * stopPercent / 100.0, log)
    unsentDeleted = 0
    percent, used, _ = usage()
    if percent >= startPercent and unsent:
        target = startPercent
        if used - sum(size for _, size, _ in unsent) >= usable * startPercent / 100.0:
            target = CRITICAL_PERCENT    # photos are not what is filling the card
        if percent >= target:
            # One byte more than the excess, to end up below the limit.
            unsentDeleted, unsentFreed = _delete(
                unsent, used - usable * target / 100.0 + 1, log)
            freed += unsentFreed

    percent, _, _ = usage()
    if deleted or unsentDeleted:
        log.warning(f"Deleted {deleted} uploaded and {unsentDeleted} unsent photo(s), "
                    f"{freed / 1048576:.1f} MB; SD card now {percent:.1f}% full")
        state = _loadState()
        state["imagesDeleted"] = state.get("imagesDeleted", 0) + deleted + unsentDeleted
        state["unsentImagesDeleted"] = state.get("unsentImagesDeleted", 0) + unsentDeleted
        state["lastCleanupAt"] = datetime.now(timezone.utc).isoformat()
        _saveState(state, log)
        _count["at"] = None
    if percent >= startPercent:
        log.error(f"SD CARD STILL {percent:.1f}% FULL after image cleanup. "
                  "Something other than uploaded photos is filling it.")


def summary():
    """Storage fields for the device status. Values are None if unavailable."""
    try:
        percent = round(usage()[0], 1)
    except OSError:
        percent = None
    now = time.monotonic()
    if _count["at"] is None or now - _count["at"] > COUNT_EVERY_SECONDS:
        images = _images()
        _count.update(at=now, images=len(images),
                      imageMB=sum(size for _, size, _ in images) // 1048576)
    state = _loadState()
    return {
        "diskUsedPercent": percent,
        "imageCount": _count["images"],
        "imageMB": _count["imageMB"],
        "imagesDeleted": state.get("imagesDeleted", 0),
        "unsentImagesDeleted": state.get("unsentImagesDeleted", 0),
        "lastCleanupAt": state.get("lastCleanupAt"),
    }
