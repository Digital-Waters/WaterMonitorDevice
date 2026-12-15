"""Storage, config, backlog and crash recovery. No hardware or network is used.
Run from the repo root: python3 -m unittest discover tests
"""
import json
import logging
import os
import shutil
import socket
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import requests

import configStore
import deviceStatus
import imageCleanup
import payload
import serviceWatchdog
import temperatureSensor

# imageToRGBA needs numpy and is not what is being tested.
sys.modules.setdefault("imageToRGBA", types.SimpleNamespace(
    getRgbaFromImage=lambda path: {"r": 1, "g": 2, "b": 3, "a": 4}))
import mainloop

log = logging.getLogger("test")
log.addHandler(logging.NullHandler())
log.propagate = False

GOOD = ("[SECRETS]\napiurl = https://api\napikey = REALKEY\nstatusurl =\n"
        "[GENERAL]\nsleepinterval = 300\n")
SERIAL = "10000000abcdef12"


class TempDir(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.dir)
        for module, name, value in (
                (imageCleanup, "DEVICE_DIR", self.dir),
                (imageCleanup, "IMAGE_DIR", os.path.join(self.dir, "images")),
                (imageCleanup, "STATE_FILE", os.path.join(self.dir, "payload", "imageCleanup.json")),
                (payload, "__file__", os.path.join(self.dir, "payload.py"))):
            p = mock.patch.object(module, name, value)
            p.start()
            self.addCleanup(p.stop)
        imageCleanup._count["at"] = None


class Config(TempDir):
    def write(self, text):
        with open("waterMonitor.ini", "wb") as f:
            f.write(text if isinstance(text, bytes) else text.encode())

    def test_good_file_is_used_and_copied(self):
        self.write(GOOD)
        config, source, problem = configStore.load()
        self.assertEqual((config["SECRETS"]["apiKey"], source, problem), ("REALKEY", "file", None))
        self.assertTrue(os.path.exists(configStore.LAST_GOOD_FILE))

    def test_every_kind_of_breakage_falls_back_and_leaves_the_file_alone(self):
        self.write(GOOD)
        configStore.load()
        for broken in ("", "garbage", GOOD.replace("300", "five"), GOOD.replace("300", "0"),
                       GOOD.replace("REALKEY", ""), GOOD.replace("REALKEY", "YOUR_API_KEY_HERE"),
                       GOOD.replace("[GENERAL]", "[GENERL]"), GOOD + "[GENERAL]\n",
                       b"\x00" * 50, b"\xff\xfe\x00bad"):
            self.write(broken)
            config, source, problem = configStore.load()
            self.assertEqual((config["SECRETS"]["apiKey"], source), ("REALKEY", "lastGood"), broken)
            self.assertIn("not usable", problem)
            with open("waterMonitor.ini", "rb") as f:
                self.assertEqual(f.read(), broken if isinstance(broken, bytes) else broken.encode())
        os.remove("waterMonitor.ini")
        self.assertEqual(configStore.load()[1], "lastGood")
        self.assertFalse(os.path.exists("waterMonitor.ini"))

    def test_no_usable_config_at_all(self):
        config, source, problem = configStore.load()
        self.assertEqual(source, "none")
        self.assertEqual(configStore.intSetting(config, "LogFileCount", 20), 20)
        self.assertFalse(os.path.exists("waterMonitor.ini"))

    def test_windows_edited_file_is_accepted(self):
        self.write(b"\xef\xbb\xbf" + GOOD.replace("\n", "\r\n").encode())
        self.assertEqual(configStore.load()[1], "file")

    def test_bad_optional_numbers_use_defaults(self):
        self.write(GOOD + "logfilecount = lots\n")
        config = configStore.load()[0]
        self.assertEqual(configStore.intSetting(config, "LogFileCount", 20, 1), 20)


class Card:
    """A pretend SD card: `other` bytes plus whatever is really in images/."""

    def __init__(self, test, size, other):
        self.test, self.size, self.other = test, size, other
        p = mock.patch.object(imageCleanup.shutil, "disk_usage", self.usage)
        p.start()
        test.addCleanup(p.stop)

    def usage(self, _path):
        used = self.other + sum(size for _, size, _ in imageCleanup._images())
        return types.SimpleNamespace(total=self.size, used=used, free=self.size - used)

    def photos(self, count, size=1000):
        names = []
        for i in range(count):
            day = os.path.join("images", f"2026-12-{i // 10 + 1:02d}")
            os.makedirs(day, exist_ok=True)
            name = os.path.join(day, f"p{i:03d}.jpg")
            with open(name, "wb") as f:
                f.write(b"x" * size)
            os.utime(name, (1.7e9 + i, 1.7e9 + i))
            names.append(name)
        return names


class Cleanup(TempDir):
    def left(self, names):
        return [n for n in names if os.path.exists(n)]

    def test_nothing_is_deleted_below_the_limit(self):
        card = Card(self, 100000, 39000)
        names = card.photos(40)                      # 79%
        imageCleanup.run(log, self.fail)             # must not even read the backlog
        self.assertEqual(self.left(names), names)

    def test_oldest_photos_go_until_the_lower_limit(self):
        card = Card(self, 100000, 40000)
        names = card.photos(45)                      # 85%
        imageCleanup.run(log, lambda: [])
        self.assertEqual(self.left(names), names[15:])   # 70%
        self.assertFalse(os.path.exists("images/2026-12-01"))
        summary = imageCleanup.summary()
        self.assertEqual((summary["diskUsedPercent"], summary["imageCount"], summary["imagesDeleted"]),
                         (70.0, 30, 15))

    def test_unsent_photos_are_spared_while_uploaded_ones_remain(self):
        card = Card(self, 100000, 40000)
        names = card.photos(45)
        imageCleanup.run(log, lambda: names[:20])    # the oldest are unsent
        self.assertEqual(self.left(names), names[:20] + names[35:])

    def test_unsent_photos_go_last_and_only_as_many_as_needed(self):
        card = Card(self, 100000, 40000)
        names = card.photos(45)                      # 85%, none uploaded
        imageCleanup.run(log, lambda: names)
        self.assertEqual(self.left(names), names[6:])    # 79%
        self.assertEqual(imageCleanup.summary()["unsentImagesDeleted"], 6)

    def test_unsent_photos_are_kept_when_something_else_fills_the_card(self):
        card = Card(self, 100000, 85000)
        names = card.photos(5)                       # 90%
        with self.assertLogs(log, "ERROR") as logged:
            imageCleanup.run(log, lambda: names)
        self.assertEqual(self.left(names), names)
        self.assertIn("STILL 90.0% FULL", logged.output[-1])
        card.other = 91000                           # 96%: critical
        imageCleanup.run(log, lambda: names)
        self.assertEqual(len(self.left(names)), 3)

    def test_rolls_along_at_the_limit_for_months(self):
        card = Card(self, 100000, 40000)
        card.photos(39)
        for i in range(300):
            os.makedirs("images/new", exist_ok=True)
            name = f"images/new/{i:04d}.jpg"
            with open(name, "wb") as f:
                f.write(b"x" * 1000)
            os.utime(name, (1.8e9 + i, 1.8e9 + i))
            imageCleanup.run(log, lambda: [])
            self.assertLess(imageCleanup.usage()[0], 80)
            self.assertTrue(os.path.exists(name))    # the newest always survives

    def test_failure_is_contained(self):
        with mock.patch.object(imageCleanup, "usage", side_effect=OSError("card gone")):
            imageCleanup.run(log, lambda: [])


class Server:
    """Stands in for the API. answer(body, hasImage) returns a status code."""

    def __init__(self, test):
        self.answer, self.got, self.statuses = lambda body, image: 201, [], []
        p = mock.patch.object(requests.Session, "post", self.post)
        p.start()
        test.addCleanup(p.stop)

    def post(self, url, data=None, json=None, headers=None, timeout=None):
        if json is not None:
            self.statuses.append(json)
            return types.SimpleNamespace(status_code=200, text="{}", json=lambda: {})
        hasImage = not isinstance(data, str)
        body = self.loads(data.fields["metadata"] if hasImage else data)
        code = self.answer(body, hasImage)
        if isinstance(code, Exception):
            raise code
        if code in (200, 201):
            self.got.append((body["captureDateTime"], hasImage))
        return types.SimpleNamespace(status_code=code, reason="", text="", headers={})

    loads = staticmethod(json.loads)


class Backlog(TempDir):
    def setUp(self):
        super().setUp()
        self.server = Server(self)
        self.secrets = {"apiURL": "http://api", "apiKey": "k", "statusURL": "http://status"}
        p = mock.patch.object(deviceStatus, "collectHealth", lambda: {})
        p.start()
        self.addCleanup(p.stop)

    def send(self, when, image=None):
        return payload.uploadPayload(
            {"deviceID": SERIAL, "capture_datetime": when, "image": image}, log, self.secrets, False)

    def waiting(self):
        return [r["capture_datetime"] for r in payload._readBacklog()[0]]

    def test_refused_reading_does_not_block_the_rest(self):
        self.server.answer = lambda body, image: requests.ConnectionError("down")
        for when in ("1", "bad", "3"):
            self.assertEqual(self.send(when), payload.RETRY)
        self.server.answer = lambda body, image: 422 if body["captureDateTime"] == "bad" else 201
        self.assertEqual(self.send("4"), payload.SENT)
        self.assertEqual([w for w, _ in self.server.got], ["4", "1", "3"])
        self.assertEqual(self.waiting(), [])
        self.assertEqual([c["capture_datetime"] for c in payload._readRefused()], ["bad"])
        last = self.server.statuses[-1]
        self.assertEqual((last["result"], last["backlog"]["pendingRecords"], last["backlog"]["sentThisSync"]),
                         ("complete", 0, 2))

        self.assertEqual(payload.requeueRefused(log), 1)
        self.server.answer = lambda body, image: 201
        self.send("5")
        self.assertEqual((self.waiting(), payload._readRefused()), ([], []))
        self.assertIn(("bad", False), self.server.got)

    def test_problems_on_our_side_keep_everything_queued(self):
        for code in (401, 403, 404, 429, 500, 503):
            self.server.answer = lambda body, image: code
            self.assertEqual(self.send(str(code)), payload.RETRY)
        self.assertEqual(len(self.waiting()), 6)
        self.assertEqual(payload._readRefused(), [])

    def test_server_refusing_everything_sets_nothing_aside(self):
        self.server.answer = lambda body, image: 422
        self.send("1")
        self.send("2")
        self.assertEqual((self.waiting(), payload._readRefused()), (["1", "2"], []))

    def test_photo_too_large_still_sends_the_reading(self):
        os.makedirs("images")
        with open("images/a.jpg", "wb") as f:
            f.write(b"x")
        self.server.answer = lambda body, image: 413 if image else 201
        self.assertEqual(self.send("1", "images/a.jpg"), payload.SENT)
        self.assertEqual(self.server.got, [("1", False)])

    def test_unsent_images_cover_backlog_and_refused(self):
        payload.savePayload({"capture_datetime": "1", "image": "images/a.jpg"}, log)
        payload.savePayload({"capture_datetime": "2", "image": None}, log)
        payload._setAsideRefused({"capture_datetime": "3", "image": "images/c.jpg"}, log)
        self.assertEqual(payload.unsentImages(), ["images/a.jpg", "images/c.jpg"])


class MainLoop(TempDir):
    def setUp(self):
        super().setUp()
        mainloop.log = log
        mainloop.payloadData.clear()
        self.sensors = {}
        for name in ("capturePhoto", "captureTemperature", "captureConductivity", "capturepH",
                     "captureORP"):
            p = mock.patch.object(mainloop, name, mock.Mock(__name__=name))
            self.sensors[name] = p.start()
            self.addCleanup(p.stop)

    def saved(self):
        return payload._readBacklog()[0]

    def test_one_crashing_sensor_does_not_lose_the_reading(self):
        mainloop.getConfig(*configStore.load())      # no config: saves, never uploads
        self.sensors["capturePhoto"].side_effect = RuntimeError("camera")
        self.sensors["captureORP"].side_effect = lambda: mainloop.payloadData.update(sensor_orp=5)
        mainloop.secrets = None
        mainloop.runCycle(SERIAL)
        (record,) = self.saved()
        self.assertEqual((record["sensor_orp"], record["deviceID"]), (5, SERIAL))

    def test_old_values_are_not_resent_when_a_sensor_fails(self):
        mainloop.secrets = None
        self.sensors["capturePhoto"].side_effect = lambda d: mainloop.payloadData.update(
            water_rgba={"r": 1}, image="a.jpg")
        mainloop.runCycle(SERIAL)
        self.sensors["capturePhoto"].side_effect = lambda d: mainloop.payloadData.update(image=None)
        mainloop.runCycle(SERIAL)
        self.assertIn("water_rgba", self.saved()[0])
        self.assertNotIn("water_rgba", self.saved()[1])

    def test_crash_while_uploading_saves_the_reading(self):
        mainloop.secrets = {"apiKey": "k"}           # no apiURL: uploadPayload raises
        mainloop.runCycle(SERIAL)
        self.assertEqual(len(self.saved()), 1)

    def test_cleanup_limits_must_make_sense(self):
        with open("waterMonitor.ini", "w") as f:
            f.write(GOOD + "imagecleanupstartpercent = 50\nimagecleanupstoppercent = 60\n")
        mainloop.getConfig(*configStore.load())
        self.assertEqual((mainloop.ImageCleanupStartPercent, mainloop.ImageCleanupStopPercent), (80, 70))


class Hardware(TempDir):
    def test_probe_that_never_gives_a_valid_checksum_gives_up(self):
        with mock.patch.object(temperatureSensor.glob, "glob", return_value=["28-x"]), \
                mock.patch.object(temperatureSensor.time, "sleep"):
            for lines in (["crc=00 NO\n", "t=85000\n"], []):
                with mock.patch.object(temperatureSensor, "_read_temp_raw", return_value=lines) as read:
                    value, status = temperatureSensor._read_ds18b20(log)
                    self.assertIsNone(value)
                    self.assertEqual(read.call_count, temperatureSensor.DS18B20_MAX_READS)
            with mock.patch.object(temperatureSensor, "_read_temp_raw",
                                   side_effect=[["NO\n", "t=1\n"], ["YES\n", "t=12375\n"]]):
                self.assertEqual(temperatureSensor._read_ds18b20(log)[0], 12.375)

    def test_all_zero_reply_is_a_fault_not_freezing_water(self):
        zeros = ["00 00 00 00 00 00 00 00 00 : crc=00 YES\n", "00 00 00 00 00 00 00 00 00 t=0\n"]
        freezing = ["00 00 4b 46 7f ff 0c 10 ea : crc=ea YES\n", "00 00 4b 46 7f ff 0c 10 ea t=0\n"]
        with mock.patch.object(temperatureSensor.glob, "glob", return_value=["28-x"]), \
                mock.patch.object(temperatureSensor.time, "sleep"):
            with mock.patch.object(temperatureSensor, "_read_temp_raw", return_value=zeros) as read:
                value, status = temperatureSensor._read_ds18b20(log)
                self.assertIsNone(value)
                self.assertEqual(status["status"], temperatureSensor.sensorHealth.ERROR)
                self.assertIn("zeros", str(status))
                self.assertEqual(read.call_count, temperatureSensor.DS18B20_MAX_READS)
            with mock.patch.object(temperatureSensor, "_read_temp_raw", return_value=freezing):
                self.assertEqual(temperatureSensor._read_ds18b20(log)[0], 0.0)
            # A brief glitch recovers within the same capture.
            with mock.patch.object(temperatureSensor, "_read_temp_raw", side_effect=[zeros, freezing]):
                self.assertEqual(temperatureSensor._read_ds18b20(log)[0], 0.0)

    def test_led_goes_off_when_a_photo_fails(self):
        import cameraSensor
        gpio = types.SimpleNamespace(HIGH=1, LOW=0, output=mock.Mock())
        for failure in (None, RuntimeError("timeout"), KeyError("odd")):
            camera = mock.Mock()
            camera.capture_file.side_effect = failure
            with mock.patch.multiple(cameraSensor, _camera_available=True, GPIO=gpio, picam2=camera,
                                     sleep=mock.Mock(), cropImage=mock.Mock()):
                cameraSensor.captureCameraImage(log, SERIAL)
            self.assertEqual(gpio.output.call_args_list[-1], mock.call(cameraSensor.PIN17, 0))
            camera.stop.assert_called_once()

    def test_sleep_keeps_the_watchdog_fed(self):
        clock = [0.0]
        with mock.patch.object(serviceWatchdog, "ping") as ping, \
                mock.patch.object(serviceWatchdog.time, "monotonic", lambda: clock[0]), \
                mock.patch.object(serviceWatchdog.time, "sleep",
                                  lambda s: clock.__setitem__(0, clock[0] + s)):
            serviceWatchdog.sleep(3600)
        self.assertEqual(clock[0], 3600)
        self.assertGreaterEqual(ping.call_count, 120)

    @unittest.skipUnless(hasattr(socket, "AF_UNIX"), "needs Linux")
    def test_ping_reaches_systemd(self):
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.bind(os.path.join(self.dir, "n"))
            s.settimeout(2)
            with mock.patch.dict(os.environ, NOTIFY_SOCKET=os.path.join(self.dir, "n")):
                serviceWatchdog.ping()
            self.assertEqual(s.recv(99), b"WATCHDOG=1")


if __name__ == "__main__":
    unittest.main()
