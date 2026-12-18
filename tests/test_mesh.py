"""Device and gateway run against each other over a simulated radio.

The Meshtastic library is real (packet building, parsing and dispatch); only the
radio link and the HTTPS API are simulated. No hardware or network is used.
Run from the repo root: python3 -m unittest discover tests
"""
import logging
import os
import random
import shutil
import sys
import tempfile
import time
import types
import unittest
from configparser import ConfigParser
from datetime import datetime, timezone
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "gateway")]

import requests
from meshtastic.mesh_interface import MeshInterface
from meshtastic.protobuf import mesh_pb2
from pubsub import pub

import deviceClock
import meshCodec
import meshGateway
import meshLink
import payload

SERIAL = "10000000abcdef12"
DEVICE, GATEWAY, GATEWAY2, STRANGER = 0x1a2b3c4d, 0x526dce4c, 0x526dce4d, 0x99999999
RADIO_MAX, HEADER, PKC = 255, 16, 12

log = logging.getLogger("test")
log.addHandler(logging.NullHandler())
log.propagate = False


def reading(when="2026-12-15T18:30:05.123456+00:00", **extra):
    return {"deviceID": SERIAL, "capture_datetime": when, "water_temperature": 12.375,
            "sensor_conductivity": 1413.0, "sensor_ph": 7.012, "sensor_orp": 225.3,
            "water_rgba": {"r": 120, "g": 134, "b": 99, "a": 180}, "image": None, **extra}


def comms(**extra):
    return {"port": None, "gateways": [GATEWAY], "mode": "only", "channel": 0,
            "requirePki": True, "ackTimeout": 0.2, "maxPerCycle": 6, **extra}


class Air:
    """Carries packets between nodes; deliver(packet) decides what gets lost."""

    def __init__(self):
        self.nodes, self.deliver, self.pki = {}, lambda p: True, True

    def carry(self, sender, packet):
        size = packet.decoded.ByteSize() + HEADER + PKC
        assert size <= RADIO_MAX, f"{size} bytes does not fit in a radio packet"
        target = self.nodes.get(packet.to)
        if target is None or not self.deliver(packet):
            return
        arrived = mesh_pb2.MeshPacket()
        arrived.CopyFrom(packet)
        setattr(arrived, "from", sender)
        arrived.pki_encrypted = self.pki
        target._handlePacketFromRadio(arrived)


class FakeNode(MeshInterface):
    def __init__(self, air, number):
        super().__init__(noProto=False)
        self.air, self.number = air, number
        self.myInfo = types.SimpleNamespace(my_node_num=number)
        self.nodesByNum = {}
        self.isConnected.set()
        air.nodes[number] = self

    def _sendToRadio(self, toRadio):
        if toRadio.HasField("packet"):
            self.air.carry(self.number, toRadio.packet)


class FakeApi:
    """Behaves like v2: 201 when new, 200 when already stored."""

    def __init__(self):
        self.stored, self.posts, self.checkIns, self.answer = {}, 0, [], None
        self.keys = set()

    def post(self, url, data=None, json=None, headers=None, timeout=None):
        self.keys.add(headers["x-api-key"])
        if json is not None:
            self.checkIns.append(json)
            return types.SimpleNamespace(status_code=200, text="")
        self.posts += 1
        if isinstance(self.answer, Exception):
            raise self.answer
        if self.answer:
            return types.SimpleNamespace(status_code=self.answer, text="no")
        import json as j
        body = j.loads(data)
        key = (body["deviceCode"], datetime.fromisoformat(body["captureDateTime"]))
        new = key not in self.stored
        self.stored.setdefault(key, body)
        return types.SimpleNamespace(status_code=201 if new else 200, text="")


class MeshTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.dir)
        logging.getLogger("meshGateway").setLevel(logging.CRITICAL)
        logging.getLogger("meshtastic").setLevel(logging.CRITICAL)
        self.ntp = mock.patch.object(deviceClock, "_ntpSynced", return_value=True)
        self.ntp.start()
        self.addCleanup(self.ntp.stop)
        with open("devices.csv", "w") as f:
            f.write(f"node_id,device_code\n!{DEVICE:08x},{SERIAL}\n")
        self.air = Air()
        self.device = FakeNode(self.air, DEVICE)
        self.devices = meshGateway.Devices("devices.csv")
        self.api = FakeApi()
        self.receivers = []
        self.inbox, self.uploader = self.addGateway(GATEWAY, "inbox.db")

    def addGateway(self, number, path):
        node = FakeNode(self.air, number)
        inbox = meshGateway.Inbox(path)
        self.addCleanup(inbox.db.close)
        receive = meshGateway.makeReceiver(self.devices, inbox, True, 0)

        def only(packet, interface):
            if interface is node:
                receive(packet, interface)
        self.receivers.append(only)
        pub.subscribe(only, "meshtastic.receive")
        self.addCleanup(pub.unsubscribe, only, "meshtastic.receive")
        return inbox, meshGateway.Uploader(inbox, "gatewayKey", "http://api", "http://status", self.api)

    def queueReadings(self, count):
        for i in range(count):
            self.assertTrue(meshLink.enqueue(reading(f"2026-12-15T18:{i:02d}:00+00:00"), log))

    def queued(self):
        q = meshLink.MeshQueue()
        try:
            return q.count()
        finally:
            q.close()

    def session(self, **extra):
        return meshLink.runSession(self.device, comms(**extra), SERIAL, log, 900)


class EndToEnd(MeshTest):
    def test_reading_arrives_identical_to_a_wifi_upload(self):
        record = reading()
        meshLink.enqueue(record, log)
        self.assertTrue(self.session())
        self.assertEqual(self.queued(), 0)
        self.assertEqual(self.uploader.step(), 1)
        (body,) = self.api.stored.values()
        self.assertEqual(body, payload._buildCaptureBody(record, log))
        (checkIn,) = self.api.checkIns
        self.assertEqual((checkIn["deviceCode"], checkIn["config"]),
                         (SERIAL, {"sleepIntervalSec": 900}))
        self.assertEqual(self.api.keys, {"gatewayKey"})

    def test_lost_reading_is_kept_then_delivered(self):
        self.queueReadings(3)
        self.air.deliver = lambda p: False
        self.assertFalse(self.session())
        self.assertEqual(self.queued(), 3)
        self.air.deliver = lambda p: True
        self.session()
        self.uploader.step()
        self.assertEqual((self.queued(), len(self.api.stored)), (0, 3))

    def test_lost_confirmation_causes_resend_but_no_duplicate(self):
        self.queueReadings(1)
        self.air.deliver = lambda p: p.to == GATEWAY    # replies are lost
        self.assertFalse(self.session())
        self.assertEqual(self.queued(), 1)
        self.air.deliver = lambda p: True
        self.session()
        self.uploader.step()
        self.assertEqual((self.queued(), len(self.api.stored)), (0, 1))

    def test_random_loss_eventually_delivers_everything_once(self):
        self.queueReadings(40)
        rng = random.Random(1)
        self.air.deliver = lambda p: rng.random() > 0.4
        for _ in range(400):
            if not self.queued():
                break
            self.session(ackTimeout=0.1)
        self.uploader.step()
        self.assertEqual((self.queued(), len(self.api.stored)), (0, 40))

    def test_second_gateway_takes_over(self):
        inbox2, uploader2 = self.addGateway(GATEWAY2, "inbox2.db")
        self.queueReadings(3)
        self.air.deliver = lambda p: p.to != GATEWAY    # first gateway is down
        self.assertTrue(self.session(gateways=[GATEWAY, GATEWAY2]))
        self.assertEqual(uploader2.step(), 3)

    def test_both_gateways_hold_a_reading_without_duplicating_it(self):
        _, uploader2 = self.addGateway(GATEWAY2, "inbox2.db")
        self.queueReadings(1)
        self.air.deliver = lambda p: p.to != DEVICE
        self.session(gateways=[GATEWAY, GATEWAY2])
        self.uploader.step()
        uploader2.step()
        self.assertEqual((self.api.posts, len(self.api.stored)), (2, 1))

    def test_backlog_is_paced_and_newest_goes_first(self):
        self.queueReadings(10)
        self.session(maxPerCycle=3)
        self.assertEqual(self.queued(), 7)
        minutes = [datetime.fromtimestamp(r["captured"], timezone.utc).minute
                   for r in self.inbox.due(time.time())]
        self.assertEqual(minutes, [0, 1, 9])

    def test_unsendable_readings_do_not_block_the_queue(self):
        for _ in range(8):
            meshLink.enqueue(reading("not a date"), log)
        self.queueReadings(1)
        for _ in range(3):
            self.session()
        self.assertEqual((self.queued(), len(self.inbox.due(time.time()))), (0, 1))


class Security(MeshTest):
    def test_stranger_is_ignored(self):
        stranger = FakeNode(self.air, STRANGER)
        stranger.sendText(meshCodec.encodeReading(reading()), destinationId=GATEWAY)
        self.assertEqual(len(self.inbox.due(time.time())), 0)

    def test_unencrypted_message_is_ignored(self):
        self.queueReadings(1)
        self.air.pki = False
        self.assertFalse(self.session())
        self.assertEqual((self.queued(), len(self.inbox.due(time.time()))), (1, 0))

    def test_stranger_cannot_confirm_a_reading(self):
        self.queueReadings(1)
        stranger = FakeNode(self.air, STRANGER)
        record = meshCodec.captureEpoch("2026-12-15T18:00:00+00:00")

        def deliver(packet):
            if packet.to == GATEWAY:
                stranger.sendText(meshCodec.encodeReply(time.time(), record), destinationId=DEVICE)
            return packet.to == DEVICE and packet.decoded.payload.startswith(b'{"v":1,"now"')
        self.air.deliver = deliver
        self.assertFalse(self.session())
        self.assertEqual(self.queued(), 1)

    def test_modem_moved_to_another_box_is_refused(self):
        meshLink.enqueue(reading(deviceID="1000000000009999"), log)
        self.assertFalse(self.session())
        self.assertEqual((self.queued(), len(self.inbox.due(time.time()))), (1, 0))

    def test_junk_never_raises(self):
        for text in ("hello", "", "[]", "null", "{}", '{"v":1}', '{"v":1,"d":"ef12"}',
                     '{"v":1,"d":"ef12","t":"x"}', '{"v":1,"d":"ef12","t":1e99}',
                     '{"v":1,"d":"ef12","t":NaN}', '{"v":1,"d":"ef12","t":1,"w":"red"}',
                     '{"v":1,"d":"ef12","t":1,"p":"7"}', "[" * 200, '"deviceCode"'):
            self.assertIsNone(meshGateway.handleText(DEVICE, True, text, self.devices, self.inbox), text)


class Uploads(MeshTest):
    def hold(self, count=1):
        self.queueReadings(count)
        self.session()

    def test_api_outage_keeps_readings_and_does_not_hammer(self):
        self.hold(3)
        self.api.answer = requests.ConnectionError("down")
        now = time.time()
        for second in range(0, 20, 2):
            self.uploader.step(now + second)
        self.assertEqual(self.api.posts, 1)
        self.api.answer = None
        self.uploader.step(now + 4000)
        self.assertEqual(len(self.api.stored), 3)

    def test_fixable_errors_are_retried(self):
        self.hold()
        now = time.time()
        for code in (404, 429, 500):
            self.api.answer = code
            now += 4000
            self.uploader.step(now)
        self.api.answer = None
        self.assertEqual(self.uploader.step(now + 4000), 1)

    def test_bad_gateway_key_stops_uploads_until_it_is_fixed(self):
        self.hold(3)
        self.api.answer = 401
        now = time.time()
        for second in range(0, 200, 2):
            self.uploader.step(now + second)
        self.assertEqual(self.api.posts, 1)
        self.api.answer = None
        self.assertEqual(self.uploader.step(now + 400), 3)

    def test_restart_retries_at_once(self):
        self.hold(2)
        self.api.answer = 500
        self.uploader.step()
        self.assertEqual(self.inbox.due(time.time()), [])
        self.inbox.retryNow()
        self.assertEqual(len(self.inbox.due(time.time())), 2)

    def test_gateway_will_not_start_without_its_key(self):
        config = ConfigParser()
        for key in ("", "YOUR_API_KEY_HERE"):
            config.read_dict({"API": {"api_key": key, "captures_url": "x"}})
            with self.assertRaisesRegex(ValueError, "api_key"):
                meshGateway.run(config, self.inbox, self.devices)

    def test_invalid_reading_is_kept_and_can_be_retried(self):
        self.hold()
        self.api.answer = 422
        self.uploader.step()
        self.api.answer = None
        self.assertEqual(self.uploader.step(time.time() + 9000), 0)
        self.assertEqual(self.inbox.retryRejected(), 1)
        self.assertEqual(self.uploader.step(), 1)

    def test_inbox_survives_a_restart(self):
        self.hold(2)
        reopened = meshGateway.Inbox("inbox.db")
        self.addCleanup(reopened.db.close)
        self.assertEqual(len(reopened.due(time.time())), 2)


class Clock(MeshTest):
    def setUp(self):
        super().setUp()
        deviceClock._ntpSynced.return_value = False

    def test_time_comes_from_the_gateway_and_fixes_earlier_readings(self):
        with mock.patch("time.time", return_value=1767226000.0):   # wrong, months ago
            stamp, unsure = deviceClock.stamp()
        self.assertIsNotNone(unsure)
        record = reading(stamp, **{deviceClock.UNSURE_KEY: unsure})
        meshLink.enqueue(record, log)
        self.assertTrue(self.session())
        (row,) = self.inbox.due(time.time())
        self.assertAlmostEqual(row["captured"], time.time(), delta=5)
        self.assertNotIn("captureTimeUncertain", row["body"])
        # The wifi backlog copy must end up with exactly the same time.
        self.assertEqual(meshCodec.captureEpoch(deviceClock.restamp(record)["capture_datetime"]),
                         row["captured"])
        self.assertIsNone(deviceClock.stamp()[1])

    def test_unfixable_time_from_an_earlier_boot_is_flagged(self):
        meshLink.enqueue(reading(**{deviceClock.UNSURE_KEY: {"boot": "old", "mono": 5}}), log)
        self.session()
        (row,) = self.inbox.due(time.time())
        self.assertIn('"captureTimeUncertain": true', row["body"])

    def test_nonsense_time_is_not_believed(self):
        for value in (None, "soon", 0, 1000):
            deviceClock.learn(value)
        self.assertFalse(deviceClock.isTrusted())


class Codec(unittest.TestCase):
    def test_largest_reading_fits(self):
        big = reading(water_temperature=-99.999, sensor_ph=14.999, sensor_orp=-1999.999,
                      sensor_conductivity=500000.123, water_rgba=dict.fromkeys("rgba", 255))
        size = len(meshCodec.encodeReading(big, pending=99999, unsure=True, interval=86400))
        self.assertLess(size, 160)

    def test_timestamps_survive_exactly(self):
        rng = random.Random(2)
        # Up to 2038-01-19: the devices run 32-bit Python, whose time_t ends there.
        for _ in range(5000):
            iso = datetime.fromtimestamp(rng.uniform(1.76e9, 2**31 - 1), timezone.utc).isoformat()
            message = meshCodec.decode(meshCodec.encodeReading(reading(iso)))
            self.assertEqual(meshCodec.captureBody(message, SERIAL)["captureDateTime"], iso)

    def test_missing_and_failed_sensors_are_left_out(self):
        message = meshCodec.decode(meshCodec.encodeReading(reading(
            sensor_ph=None, sensor_orp=float("nan"), water_rgba={"error": "no camera"})))
        self.assertEqual(sorted(message), ["T", "c", "d", "t", "v"])


class Config(unittest.TestCase):
    def parse(self, text):
        config = ConfigParser(interpolation=None)
        config.read_string(text)
        return meshLink.parseComms(config, log)

    def test_parsing(self):
        self.assertIsNone(self.parse("[GENERAL]\na=1"))
        self.assertIsNone(self.parse("[COMMS]\nmodem=meshtastic"))           # README trap
        self.assertIsNone(self.parse("[COMMS]\nmodem=meshtastic\ndest=bob"))
        self.assertIsNone(self.parse("[COMMS]\nmodem=meshtastic\ndest=!526dce4c\nmode=x"))
        got = self.parse("[COMMS]\nmodem=meshtastic\ndest=!526dce4c, 0x526dce4d")
        self.assertEqual((got["gateways"], got["mode"], got["port"]),
                         ([GATEWAY, GATEWAY2], "fallback", None))


class MainLoop(MeshTest):
    """The real mainloop and payload modules, with sensors stubbed out."""

    def setUp(self):
        super().setUp()
        # imageToRGBA needs numpy and is not what is being tested.
        sys.modules.setdefault("imageToRGBA", types.SimpleNamespace(
            getRgbaFromImage=lambda path: {"r": 1, "g": 2, "b": 3, "a": 4}))
        import mainloop
        self.main = mainloop
        mainloop.log = log
        mainloop.secrets = {"apiURL": "http://api", "apiKey": "k", "statusURL": ""}
        self.addCleanup(setattr, mainloop, "comms", None)
        self.net, self.webStatus = True, 201
        self.web = []

        def post(session, url, data=None, headers=None, timeout=None, **kw):
            if not self.net:
                raise requests.ConnectionError("no network")
            import json
            self.web.append(json.loads(data)["captureDateTime"])
            return types.SimpleNamespace(status_code=self.webStatus, text="", reason="", headers={})
        for p in (mock.patch.object(requests.Session, "post", post),
                  mock.patch.object(meshLink, "send", self.fakeSend)):
            p.start()
            self.addCleanup(p.stop)
        self.sends = 0

    def fakeSend(self, settings, deviceID, interval, _log):
        self.sends += 1
        return meshLink.runSession(self.device, settings, deviceID, log, interval)

    def cycle(self, minute, settings):
        self.main.comms = settings
        self.main.payloadData.clear()
        self.main.payloadData.update(reading(f"2026-12-15T19:{minute:02d}:00+00:00"))
        self.main.sendDataPayload()

    def test_wifi_only_device_drains_its_backlog_as_before(self):
        self.net = False
        self.cycle(1, None)
        self.cycle(2, None)
        self.net = True
        self.cycle(3, None)
        self.assertEqual(len(self.web), 3)
        self.assertEqual(payload.backlogCaptureTimes(), [])
        self.assertEqual(self.sends, 0)
        self.assertFalse(os.path.exists(meshLink.QUEUE_FILE))

    def test_fallback_uses_mesh_only_while_wifi_is_down(self):
        settings = comms(mode="fallback")
        self.cycle(1, settings)
        self.assertEqual(self.sends, 0)
        self.net = False
        self.cycle(2, settings)                       # mesh delivers it
        self.air.deliver = lambda p: False
        self.cycle(3, settings)                       # mesh down too
        self.assertEqual(self.queued(), 1)
        self.net = True
        self.cycle(4, settings)                       # wifi back: drains both
        self.assertEqual((self.queued(), payload.backlogCaptureTimes()), (0, []))
        self.assertEqual(len(set(self.web)), 4)

    def test_only_mode_never_touches_the_internet(self):
        self.cycle(1, comms(mode="only"))
        self.assertEqual((self.web, payload.backlogCaptureTimes()), ([], []))
        self.assertEqual(len(self.inbox.due(time.time())), 1)

    def test_reading_the_server_refuses_is_not_sent_by_mesh(self):
        self.webStatus = 422
        self.cycle(1, comms(mode="fallback"))
        self.assertEqual((self.sends, len(payload.backlogCaptureTimes())), (0, 1))

    def load(self, text):
        with open("waterMonitor.ini", "w") as f:
            f.write(text)
        self.main.getConfig(*self.main.configStore.load())

    def test_bad_comms_section_leaves_wifi_working(self):
        self.load("[SECRETS]\napiurl = https://real/\napikey = REALKEY\n[GENERAL]\n"
                  "sleepinterval = 300\n[COMMS]\nmodem = meshtastic\n")
        self.assertIsNone(self.main.comms)
        self.assertEqual(self.main.secrets["apiKey"], "REALKEY")

    def test_mesh_only_device_needs_no_api_key(self):
        text = ("[SECRETS]\napiurl = https://real/\napikey = YOUR_API_KEY_HERE\n[GENERAL]\n"
                "sleepinterval = 900\n[COMMS]\nmodem = Meshtastic\ndest = !526dce4c\nmode = {}\n")
        self.load(text.format("only"))
        self.assertEqual((self.main.configSource, self.main.comms["mode"], self.main.secrets),
                         ("file", "only", None))
        os.remove("waterMonitor.last-good.ini")
        self.load(text.format("fallback"))      # this one does use wifi
        self.assertEqual(self.main.configSource, "none")

    def test_whole_cycle_stamps_time_from_the_mesh(self):
        self.main.comms = comms(mode="only")
        unsure = {"boot": "b", "mono": 5.0}
        with mock.patch.multiple(
                self.main, **{n: mock.Mock(__name__=n) for n in (
                    "capturePhoto", "captureTemperature", "captureConductivity",
                    "capturepH", "captureORP")}), \
                mock.patch.object(self.main.imageCleanup, "run", mock.Mock(__name__="run")), \
                mock.patch.object(deviceClock, "stamp", return_value=("2026-12-15T20:00:00+00:00", unsure)):
            self.main.runCycle(SERIAL)
        (row,) = self.inbox.due(time.time())
        self.assertIn("2026-12-15T20:00:00", row["body"])
        self.assertIn('"captureTimeUncertain": true', row["body"])


class ChildProcess(MeshTest):
    def test_missing_modem_is_contained(self):
        self.queueReadings(1)
        self.assertFalse(meshLink.send(comms(port="/dev/nope"), SERIAL, 900, log))
        self.assertEqual(self.queued(), 1)

    def test_hung_session_is_stopped_and_the_watchdog_stays_fed(self):
        hang = [sys.executable, "-c", "import time; print('stuck', flush=True); time.sleep(60)"]
        with mock.patch.object(meshLink.serviceWatchdog, "ping") as ping, \
                mock.patch.object(meshLink.serviceWatchdog, "PING_EVERY_SECONDS", 0.3):
            started = time.monotonic()
            output, code = meshLink._runChild(hang, 3)
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual((output.strip(), code), (b"stuck", None))
        self.assertGreaterEqual(ping.call_count, 5)


if __name__ == "__main__":
    unittest.main()
