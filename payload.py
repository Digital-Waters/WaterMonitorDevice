import requests
import os
import json
from requests_toolbelt.multipart.encoder import MultipartEncoder
from datetime import datetime, timezone

import deviceClock
import deviceStatus
import serviceWatchdog


# The device's payloadData still uses the historical snake_case keys, but the v2
# API (POST /api/v1/captures) expects camelCase and identifies a device by its
# hardware serial in `deviceCode`. All of that translation happens here so that
# mainloop.py and the sensor modules stay untouched.
#
# Only these optional measurements have a matching v2 column.
_OPTIONAL_FIELD_MAP = {
    'water_temperature':   'waterTemperature',
    'sensor_ph':           'pH',
    'sensor_orp':          'orp',
    'sensor_conductivity': 'conductivity',
}


# Outcome of trying to upload one capture.
SENT = "sent"
RETRY = "retry"       # network, server, API key or unregistered device: try later
REFUSED = "refused"   # the server says this capture itself is invalid

_TOO_LARGE = 413
_REFUSED_CODES = (400, 422, _TOO_LARGE)


def _isSuccess(statusCode):
    """A capture is safely stored on either status.

    201 -> a new capture was created.
    200 -> an identical (device, captureDateTime) was already stored; the device
           is resending from its backlog and v2 answered idempotently. Either way
           the server has the data, so treat both as success and stop retrying.
    """
    return statusCode in (200, 201)


def _buildCaptureBody(payloadData, log):
    """Translate the device's snake_case payloadData into the v2 upload schema."""
    body = {
        # Required by v2. deviceCode is the hardware serial (the device's
        # /proc/cpuinfo Serial), which must be provisioned in v2 or the upload
        # 404s. captureDateTime is required and must be present.
        'deviceCode': payloadData.get('deviceID', 'UNKNOWN'),
        'captureDateTime': payloadData.get(
            'capture_datetime', datetime.now(timezone.utc).isoformat()
        ),
    }

    for src, dst in _OPTIONAL_FIELD_MAP.items():
        value = payloadData.get(src)
        if value is not None:
            body[dst] = value
        else:
            log.info(f"Field '{src}' is null or not present, excluding from capture.")

    # waterRgba is a String column in v2. getRgbaFromImage() returns a dict; its
    # Python repr ({'r': .., 'g': .., 'b': .., 'a': ..}, single-quoted) is the
    # exact format legacy consumers (e.g. the public dashboard) already parse, so
    # match it rather than emitting JSON.
    rgba = payloadData.get('water_rgba')
    if rgba is not None:
        body['waterRgba'] = str(rgba)

    return body


def _imageFilePath(payloadData):
    """Absolute path of the payload's image (which may not exist), or None."""
    image = payloadData.get("image")
    if image is None:
        return None
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), image)


def _recordBytes(payloadData):
    """Approximate upload size of one backlog record, used for the sync ETA.
    Images dominate, so count the image file plus the JSON body."""
    size = len(json.dumps(payloadData))
    imagePath = _imageFilePath(payloadData)
    if imagePath is not None:
        try:
            size += os.path.getsize(imagePath)
        except OSError:
            pass  # image already deleted; it will upload imageless
    return size


def _resolveImagePath(payloadData, log):
    """Absolute path of the image to upload, or None to upload imageless.

    A saved/backlogged payload may reference an image that has since been deleted
    from disk (e.g. by image cleanup). Degrading to an imageless upload keeps the
    measurement landing and clears the poison entry from the backlog instead of
    blocking the drain forever.
    """
    filePath = _imageFilePath(payloadData)
    if filePath is None:
        log.warning("No image available, uploading capture without image.")
        return None

    if not os.path.exists(filePath):
        log.warning(
            f"Image file no longer exists, uploading capture without image: {filePath}"
        )
        return None
    return filePath


def _retryLoop(doPost, log, maxRetries):
    """Run doPost() up to maxRetries times, retrying only on network errors.

    A 4xx/5xx is a definitive answer (validation, auth, unknown device, oversized
    image) that a retry will not change, so we log the detail and stop. Only a
    transient connection/timeout is worth another attempt.

    Returns (outcome, status code), the code being None if there was no answer.
    """
    for attempt in range(1, maxRetries + 1):
        serviceWatchdog.ping()
        try:
            log.info(f"Upload attempt {attempt} of {maxRetries}")
            response = doPost()

            if _isSuccess(response.status_code):
                log.info(f"Successfully uploaded capture to API ({response.status_code})")
                return SENT, response.status_code

            log.error(f"Upload failed: {response.status_code} - {response.reason}")
            log.error(f"Response Text: {response.text}")
            log.error(f"Response Headers: {response.headers}")
            refused = response.status_code in _REFUSED_CODES
            return (REFUSED if refused else RETRY), response.status_code

        except (requests.ConnectionError, requests.Timeout) as e:
            log.warning(f"Network error on attempt {attempt}: {e}")

        except requests.RequestException as e:
            log.error(f"Request exception: {e}")
            return RETRY, None

        except Exception as e:
            log.error(f"Unexpected exception during upload: {e}")
            return RETRY, None

    return RETRY, None


def _postCapture(session, url, apiKey, body, imagePath, log, maxRetries, timeoutSeconds):
    """POST one capture to v2, with or without an image.

    Imageless -> a plain JSON body. With an image -> multipart/form-data carrying
    a `metadata` part (the JSON body) plus an `image` file part, which is the
    shape v2's POST /api/v1/captures expects.

    Posts go through the shared `session` so the TCP connection and TLS handshake
    are reused across every capture in a backlog drain instead of being rebuilt
    per request.

    Returns SENT, RETRY or REFUSED.
    """
    if imagePath is None:
        def doPost():
            headers = {'Content-Type': 'application/json', 'x-api-key': apiKey}
            return session.post(
                url, data=json.dumps(body), headers=headers, timeout=timeoutSeconds
            )
        return _retryLoop(doPost, log, maxRetries)[0]

    log.info(f"Uploading capture with image: {imagePath}")
    try:
        with open(imagePath, 'rb') as f:
            def doPost():
                # Rewind so each retry re-reads the file from the start.
                f.seek(0)
                # `metadata` is sent as a plain string field (no filename), so v2
                # parses it as the JSON body rather than treating it as a file.
                fields = {
                    'metadata': json.dumps(body),
                    'image': (os.path.basename(imagePath), f, 'image/jpeg'),
                }
                m = MultipartEncoder(fields=fields)
                headers = {'Content-Type': m.content_type, 'x-api-key': apiKey}
                return session.post(
                    url, data=m, headers=headers, timeout=timeoutSeconds
                )
            outcome, statusCode = _retryLoop(doPost, log, maxRetries)
        if statusCode == _TOO_LARGE:
            log.error("Photo is too large for the server; uploading the reading without it.")
            return _postCapture(session, url, apiKey, body, None, log, maxRetries, timeoutSeconds)
        return outcome
    except OSError as fileError:
        # The image vanished between the existence check and open(), or is
        # otherwise unreadable. Fall back to an imageless upload so one bad image
        # does not permanently block this measurement and the backlog behind it.
        log.error(f"Error opening image file, uploading without image: {fileError}")
        return _postCapture(session, url, apiKey, body, None, log, maxRetries, timeoutSeconds)


def uploadPayload(payloadData, log, secrets, fromFile, maxRetries=3, session=None,
                  lastCapture=None, deviceConfig=None):
    """lastCapture (sensor snapshot) and deviceConfig (current settings) are
    reported in the device status for a live capture (see deviceStatus).
    Unused for backlog replays.

    Returns SENT, RETRY or REFUSED. A live capture that was not sent has been
    added to the backlog."""
    url = secrets["apiURL"]
    apiKey = secrets["apiKey"]
    timeoutSeconds = 15  # network timeout so we don't hang

    # Reuse one HTTP connection across the live upload and the backlog drain it
    # triggers. A caller mid-drain passes its own session (and owns closing it);
    # a top-level call creates one here and closes it when done.
    ownsSession = session is None
    if ownsSession:
        session = requests.Session()

    try:
        body = _buildCaptureBody(payloadData, log)
        imagePath = _resolveImagePath(payloadData, log)

        outcome = _postCapture(
            session, url, apiKey, body, imagePath, log, maxRetries, timeoutSeconds
        )

        # Backlog replays (fromFile) report nothing themselves; the drain that
        # replays them reports progress.
        reporter = None
        if not fromFile:
            reporter = deviceStatus.StatusReporter(
                session, secrets, log, body['deviceCode'], lastCapture, deviceConfig
            )

        if outcome == SENT:
            # Only a live capture drains the backlog; a backlog replay (fromFile)
            # must not recurse into another drain. Hand the same session down so
            # the whole drain rides one connection.
            if not fromFile:
                try:
                    uploadSavedPayloads(log, secrets, session=session, reporter=reporter)
                except Exception as e:
                    log.error(f"Error draining saved payloads: {e}")
            return outcome

        if not fromFile:
            savePayload(payloadData, log)
            # Check in even though the upload failed: the status endpoint may
            # still be reachable when the capture API is refusing uploads.
            try:
                reporter.queued(_pendingSummary(_readBacklog()[0]))
            except Exception as e:
                log.error(f"Error reporting queued status: {e}")
        return outcome
    finally:
        if ownsSession:
            session.close()


BACKLOG_FILE = os.path.join("payload", "payloadData.txt")
# Lines that could not be parsed are moved here rather than deleted, so nothing
# is silently lost and they can be inspected or recovered by hand.
REJECTED_FILE = os.path.join("payload", "payloadData.rejected.txt")
# Readable captures that the server refused as invalid, one JSON object per line:
# {"refusedAt": ..., "capture": {...}}. See requeueRefused().
REFUSED_FILE = os.path.join("payload", "payloadData.refused.txt")


# The backlog is one JSON object per line, appended on a device that can lose
# power at any moment. A cut mid-append leaves a torn line: a partial record,
# NUL bytes where the filesystem had allocated but not yet written the block, or
# both, and with no trailing newline the NEXT append lands on the same line. One
# such line used to make every read of the backlog raise, so the drain failed
# every cycle and the whole backlog was stuck until someone edited the file.
#
# Reading is therefore line-by-line and forgiving: NULs are stripped, a line that
# parses is kept, a good record glued onto the end of a torn one is recovered,
# and anything else is set aside (see REJECTED_FILE) instead of failing the read.

def _parseBacklogLine(line):
    """(record, junk) for one backlog line.

    record is the payload dict, or None if nothing usable was found. junk is the
    unusable text to set aside, or None if the whole line was clean.
    """
    text = line.replace('\x00', '').strip()
    if not text:
        return None, None

    decoder = json.JSONDecoder()
    # Try the whole line first, then each later '{' in turn: after a torn write
    # the last complete record sits at the end of the line, behind the junk.
    start = 0
    while start != -1:
        try:
            record, end = decoder.raw_decode(text, start)
        except ValueError:
            pass
        else:
            if isinstance(record, dict) and not text[end:].strip():
                junk = text[:start].strip() or None
                return record, junk
        start = text.find('{', start + 1)

    return None, text


def _readBacklog(log=None):
    """(records, rejected): every usable queued payload, oldest first, plus the
    text of any lines that could not be used. Never raises on bad content."""
    if not os.path.exists(BACKLOG_FILE):
        return [], []

    records, rejected = [], []
    # errors='replace' so stray non-UTF-8 bytes from a torn write are just more
    # junk on that line, not a UnicodeDecodeError for the whole file.
    with open(BACKLOG_FILE, 'r', encoding='utf-8', errors='replace') as f:
        for lineNumber, line in enumerate(f, start=1):
            record, junk = _parseBacklogLine(line)
            if junk is not None:
                rejected.append(junk)
                if log:
                    preview = junk if len(junk) <= 120 else junk[:120] + '...'
                    log.warning(f"Unreadable backlog line {lineNumber} set aside: {preview!r}")
            if record is not None:
                records.append(record)
    return records, rejected


def _syncToDisk(f):
    f.flush()
    os.fsync(f.fileno())


def _writeBacklog(records):
    """Replace the backlog with `records` in one atomic step.

    Written to a temp file, synced, then renamed over the original, so a power
    cut leaves either the old backlog or the new one -- never an empty or
    half-written file. (Rewriting in place truncates first, which used to put the
    whole queue at risk on every drain.)
    """
    tmpName = BACKLOG_FILE + '.tmp'
    with open(tmpName, 'w', encoding='utf-8') as f:
        for record in records:
            f.write(json.dumps(record) + '\n')
        _syncToDisk(f)
    os.replace(tmpName, BACKLOG_FILE)


def _setAsideRejected(rejected, log):
    stamp = datetime.now(timezone.utc).isoformat()
    with open(REJECTED_FILE, 'a', encoding='utf-8') as f:
        for junk in rejected:
            f.write(f"{stamp}\t{junk}\n")
        _syncToDisk(f)
    log.warning(f"Moved {len(rejected)} unreadable backlog line(s) to {REJECTED_FILE}")


def _pendingSummary(logs):
    """[(captureDateTime, bytes)] for the device status backlog / sync ETA."""
    return [(p.get('capture_datetime'), _recordBytes(p)) for p in logs]


def backlogCaptureTimes():
    """Capture times still waiting in the backlog, as originally recorded."""
    return [p.get('capture_datetime') for p in _readBacklog()[0]]


def _setAsideRefused(record, log):
    """Keep a capture the server refused, out of the way of the backlog."""
    line = json.dumps({"refusedAt": datetime.now(timezone.utc).isoformat(), "capture": record})
    with open(REFUSED_FILE, 'a', encoding='utf-8') as f:
        f.write(line + '\n')
        _syncToDisk(f)
    log.error(f"Server refused the capture from {record.get('capture_datetime')}; "
              f"moved it to {REFUSED_FILE} so the rest can upload.")


def _readRefused():
    """Every capture in REFUSED_FILE, skipping lines torn by a power cut."""
    captures = []
    if os.path.exists(REFUSED_FILE):
        with open(REFUSED_FILE, 'r', encoding='utf-8', errors='replace') as f:
            for line in f:
                record, _ = _parseBacklogLine(line)
                if record and isinstance(record.get("capture"), dict):
                    captures.append(record["capture"])
    return captures


def requeueRefused(log):
    """Put refused captures back in the backlog, once the cause is fixed. The old
    file is renamed, not deleted."""
    captures = _readRefused()
    for capture in captures:
        savePayload(capture, log)
    if captures:
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')
        os.replace(REFUSED_FILE, f"{REFUSED_FILE}.requeued-{stamp}")
    return len(captures)


def unsentImages():
    """Image paths that have not reached the server yet (see imageCleanup)."""
    records = _readBacklog()[0] + _readRefused()
    return [r["image"] for r in records if r.get("image")]


def savePayload(payload, log):
    os.makedirs(os.path.dirname(BACKLOG_FILE), exist_ok=True)

    try:
        with open(BACKLOG_FILE, 'a+b') as f:
            # If the last append was torn (no trailing newline), start on a fresh
            # line so this record isn't glued onto the broken one.
            prefix = b''
            if f.tell() > 0:
                f.seek(-1, os.SEEK_END)
                if f.read(1) != b'\n':
                    prefix = b'\n'
            f.write(prefix + (json.dumps(payload) + '\n').encode('utf-8'))
            _syncToDisk(f)
        log.info("Payload data wrote to file")
    except Exception as e:
        log.error(f"Error saving payload: {e}")


def uploadSavedPayloads(log, secrets, session=None, reporter=None):
    """Drain the backlog. With a reporter, also send the device status: a
    realtime check-in when nothing is queued, otherwise start / in_progress /
    finished around the drain."""

    if not os.path.exists(BACKLOG_FILE):
        log.info("No saved payloads to upload.")
        if reporter:
            reporter.realtime()
        return

    # Reuse one connection for the whole drain. If a caller already opened a
    # session, ride it (and let them close it); otherwise own one here.
    ownsSession = session is None
    if ownsSession:
        session = requests.Session()

    try:
        logs, rejected = _readBacklog(log)

        # Set unreadable lines aside before anything else, and drop them from
        # the backlog right away, so a torn line can never block the queue
        # (even if the drain below uploads nothing).
        if rejected:
            _setAsideRejected(rejected, log)
            _writeBacklog(logs)

        if reporter:
            if not logs:
                reporter.realtime()
                return
            reporter.start(_pendingSummary(logs))

        # Drain oldest-first, stopping at the first failure (network most likely
        # dropped again); everything from that point stays queued in order.
        # A live capture was accepted just before this, so the server is working:
        # if it refuses a saved one, that capture is at fault and is set aside.
        handledCount = 0
        for payload in logs:
            # Correct the time of anything captured before the clock was known
            # (mesh devices only; other records pass through untouched).
            payload = deviceClock.restamp(payload)
            outcome = uploadPayload(payload, log, secrets, fromFile=True, session=session)
            if outcome == RETRY:
                break
            if outcome == REFUSED:
                _setAsideRefused(payload, log)
                if reporter:
                    reporter.recordRefused()
            else:
                log.info(f"Payload uploaded successfully: {payload.get('deviceID')}")
                if reporter:
                    reporter.recordSent()
            handledCount += 1

        remaining = logs[handledCount:]

        # Rewrite the backlog exactly once, with only what is left. The previous
        # code rewrote the entire file after every single success -> O(n^2) SD
        # writes for a large backlog. A single final rewrite trades per-record
        # checkpointing for speed; if power is lost mid-drain the already-sent
        # records simply replay next time and v2 answers them idempotently
        # (200 == already stored), so no data is lost or duplicated.
        if handledCount > 0:
            _writeBacklog(remaining)

        if not remaining:
            log.info("All saved payloads successfully uploaded.")
        else:
            log.error(
                f"{len(remaining)} payload(s) could not be uploaded, kept in the file."
            )

        # After the backlog rewrite, so the server only hears "complete" once
        # the queue on disk is actually empty.
        if reporter:
            reporter.finished(complete=not remaining)
    finally:
        if ownsSession:
            session.close()


if __name__ == "__main__":
    import logging
    import sys
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    if sys.argv[1:] == ["--requeue-refused"]:
        print(f"{requeueRefused(logging.getLogger())} capture(s) put back in the backlog")
    else:
        print("Usage: python3 payload.py --requeue-refused   (stop dw_monitor first)")
