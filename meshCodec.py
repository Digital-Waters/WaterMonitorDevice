"""Message format shared by the device (meshLink.py) and gateway/meshGateway.py.

Short-keyed JSON sent as Meshtastic text, so it stays readable in the
Meshtastic app. A packet carries at most 233 bytes, less when encrypted as a
direct message, and airtime grows with size, so every byte counts.

Device -> gateway, a reading:
    v  format version          d  last 4 characters of the device serial
    t  capture time (epoch)    T  water temperature    p  pH
    o  ORP                     c  conductivity         w  [r, g, b, a]
    n  readings queued on the device
    i  seconds between readings
    u  1 if the capture time could not be verified
Device -> gateway, asking for the time:  {"v":1,"d":"ef12","hi":1}
Gateway -> device:                       {"v":1,"ack":<t>,"now":<epoch>}
                                         ("ack" is absent when answering "hi")

The full serial is never sent: the gateway looks it up from the sending node's
ID, and uses "d" to catch a modem moved to a different box.
"""
import json
import math
from datetime import datetime, timezone

VERSION = 1
MAX_TEXT_BYTES = 220   # 255 radio - 16 header - 12 encryption - packet fields

# payloadData key -> (message key, v2 API field)
MEASUREMENTS = {
    'water_temperature':   ('T', 'waterTemperature'),
    'sensor_ph':           ('p', 'pH'),
    'sensor_orp':          ('o', 'orp'),
    'sensor_conductivity': ('c', 'conductivity'),
}


def _dumps(message):
    return json.dumps(message, separators=(',', ':'), allow_nan=False)


def _isNumber(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value))


def deviceTag(deviceCode):
    return str(deviceCode)[-4:].lower()


def captureEpoch(captureDatetime):
    moment = datetime.fromisoformat(captureDatetime)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    epoch = moment.timestamp()
    return int(epoch) if epoch == int(epoch) else round(epoch, 6)


def encodeReading(record, pending=0, unsure=False, interval=None):
    """Message text for one payloadData record. Raises ValueError if the record
    cannot be sent."""
    message = {
        'v': VERSION,
        'd': deviceTag(record['deviceID']),
        't': captureEpoch(record['capture_datetime']),
    }
    for source, (key, _) in MEASUREMENTS.items():
        if _isNumber(record.get(source)):
            message[key] = round(record[source], 3)
    # imageToRGBA returns {"error": ...} instead of a colour when it fails.
    rgba = record.get('water_rgba')
    if isinstance(rgba, dict) and all(_isNumber(rgba.get(k)) for k in 'rgba'):
        message['w'] = [int(rgba[k]) for k in 'rgba']
    if pending:
        message['n'] = pending
    if interval:
        message['i'] = interval
    if unsure:
        message['u'] = 1

    text = _dumps(message)
    if len(text.encode()) > MAX_TEXT_BYTES:
        raise ValueError(f"reading is {len(text.encode())} bytes, limit {MAX_TEXT_BYTES}")
    return text


def encodeHello(deviceCode):
    return _dumps({'v': VERSION, 'd': deviceTag(deviceCode), 'hi': 1})


def encodeReply(now, ack=None):
    reply = {'v': VERSION, 'now': int(now)}
    if ack is not None:
        reply['ack'] = ack
    return _dumps(reply)


def decode(text):
    """The message as a dict, or None if it is not one of ours."""
    try:
        message = json.loads(text)
    except (ValueError, TypeError, RecursionError):
        return None
    if not isinstance(message, dict) or message.get('v') != VERSION:
        return None
    return message


def captureBody(message, deviceCode):
    """The v2 API upload for a decoded reading. Raises ValueError if malformed."""
    if not _isNumber(message.get('t')):
        raise ValueError("reading has no valid capture time")
    try:
        captured = datetime.fromtimestamp(message['t'], timezone.utc)
    except (OverflowError, OSError) as e:
        raise ValueError(f"capture time out of range: {e}")
    body = {'deviceCode': deviceCode, 'captureDateTime': captured.isoformat()}
    for key, field in MEASUREMENTS.values():
        if key in message:
            if not _isNumber(message[key]):
                raise ValueError(f"'{key}' is not a number")
            body[field] = message[key]
    if 'w' in message:
        colour = message['w']
        if not (isinstance(colour, list) and len(colour) == 4
                and all(_isNumber(c) for c in colour)):
            raise ValueError("'w' is not [r, g, b, a]")
        # Same string format as payload._buildCaptureBody, which the dashboard parses.
        body['waterRgba'] = str(dict(zip('rgba', colour)))
    if message.get('u'):
        # No column for this; the API keeps unknown fields in rawPayload.
        body['captureTimeUncertain'] = True
    return body
