import os
import time
from datetime import datetime, timezone
import logging
from logging.handlers import RotatingFileHandler
import cameraSensor
import temperatureSensor
import conductivitySensor
import phSensor
import orpSensor
import payload
import platform
import configStore
import deviceClock
import imageCleanup
import imageToRGBA
import meshLink
import sensorHealth
import serviceWatchdog


interval = 300  # seconds between captures; set by sleepInterval in the ini
# Rolling-log defaults (overridable in waterMonitor.ini [GENERAL]):
# each log file grows to LogMaxFileSizeMB, then rolls over; we keep LogFileCount
# files total (the active file plus rolled backups), so at most
# LogMaxFileSizeMB * LogFileCount MB on disk.
LogMaxFileSizeMB = 5
LogFileCount = 20
# Photo cleanup (see imageCleanup): starts at this % of the SD card used, and
# stops at this %. Overridable in waterMonitor.ini [GENERAL].
ImageCleanupStartPercent = 80
ImageCleanupStopPercent = 70
secrets = None        # [SECRETS], or None when there is no usable config
configSource = None   # where the settings came from, see configStore.load
payloadData = {}
sensorStatus = {}  # per-sensor health for the latest capture, see sensorHealth
logFile = 'waterDeviceLog.txt'
apikey = ""
comms = None  # Meshtastic settings, or None when no mesh modem is configured

# Function to get device ID dynamically from /proc/cpuinfo
def load_device_id():
    try:
        with open('/proc/cpuinfo', 'r') as file:
            for line in file:
                if line.startswith('Serial'):
                    device_id = line.split(':')[1].strip()
                    return device_id
        raise RuntimeError("Serial number not found in /proc/cpuinfo")
    except Exception as e:
        raise RuntimeError("Failed to load device ID") from e

def getConfig(config, source, problem):
    global interval, secrets, configSource, comms
    global ImageCleanupStartPercent, ImageCleanupStopPercent

    configSource = source
    if problem:
        log.error(problem)
    if source == "none":
        return

    interval = int(config["GENERAL"]["sleepInterval"])
    secrets = config["SECRETS"] if configStore.canUpload(config) else None
    comms = meshLink.parseComms(config, log)
    start = configStore.intSetting(config, "ImageCleanupStartPercent", 80, 1, 99)
    stop = configStore.intSetting(config, "ImageCleanupStopPercent", 70, 0, 98)
    if stop >= start:
        log.error("ImageCleanupStopPercent must be below ImageCleanupStartPercent; using 80 and 70")
        start, stop = 80, 70
    ImageCleanupStartPercent, ImageCleanupStopPercent = start, stop
    log.info(f"Config loaded ({source})")


def runStep(step, *args):
    """Run one part of a cycle. A failure is logged and costs only that part."""
    serviceWatchdog.ping()
    try:
        step(*args)
        return True
    except Exception:
        log.exception(f"{step.__name__} failed")
        return False


def stampFromMesh():
    """A mesh-only device has no NTP, so its time comes from the gateway; see
    deviceClock."""
    stamp, unsure = deviceClock.stamp()
    payloadData['capture_datetime'] = stamp
    if unsure:
        payloadData[deviceClock.UNSURE_KEY] = unsure


def runCycle(deviceID):
    runStep(imageCleanup.run, log, payload.unsentImages,
            ImageCleanupStartPercent, ImageCleanupStopPercent)

    # Start empty, so a sensor that fails now can't resend its last value.
    payloadData.clear()
    sensorStatus.clear()
    payloadData['deviceID'] = deviceID

    runStep(capturePhoto, deviceID)
    runStep(captureTemperature)
    runStep(captureConductivity)
    runStep(capturepH)
    runStep(captureORP)
    #captureTerpidity()

    # UTC with an explicit offset: v2 interprets a naive timestamp as
    # UTC, so sending local Pi time (no offset) would store the wrong
    # instant if the device's clock is not on UTC.
    payloadData['capture_datetime'] = datetime.now(timezone.utc).isoformat()
    if comms:
        runStep(stampFromMesh)

    if not runStep(sendDataPayload):
        # Never lose a reading to a bug. If it was in fact uploaded or queued
        # already, the server recognises the duplicate.
        runStep(payload.savePayload, payloadData, log)


def main():
    # Load the device ID
    deviceID = load_device_id()

    # Main loop. Gather all sensor data and upload
    log.info(f"Device ID loaded: {deviceID}")
    log.info("Starting main loop...")

    while True:
        try:
            runCycle(deviceID)
            log.info(f"*** In main(). Sleeping for {interval} seconds...")
            serviceWatchdog.sleep(interval)
        except KeyboardInterrupt:
            log.info("Shutting down...")
            break

def initlog(config):
    # Create a custom log
    log = logging.getLogger('DWLogger')

    osVersion = platform.version()
    deviceID = load_device_id()  # Dynamically retrieve device ID

    # Clear existing handlers to prevent duplicate logs
    if log.hasHandlers():
        log.handlers.clear()

    # Set the overall logging level
    log.setLevel(logging.DEBUG)

    # Rolling-log settings, with the defaults above when absent or invalid.
    maxFileSizeMB = configStore.intSetting(config, "LogMaxFileSizeMB", LogMaxFileSizeMB, 1)
    fileCount = configStore.intSetting(config, "LogFileCount", LogFileCount, 1)

    # Create handlers
    console_handler = logging.StreamHandler()  # Outputs to the CLI
    # Rolling file handler: once the active log passes maxFileSizeMB it is rolled
    # to waterDeviceLog.txt.1, existing backups shift up (.1 -> .2 -> ...), and
    # the oldest beyond backupCount is deleted. Keeping (fileCount - 1) backups
    # plus the active file gives fileCount files, capped at fileCount * maxFileSizeMB.
    file_handler = RotatingFileHandler(
        logFile,
        maxBytes=maxFileSizeMB * 1024 * 1024,
        backupCount=max(fileCount - 1, 0),
    )  # Outputs to a rolling set of files

    # Set logging levels for each handler
    console_handler.setLevel(logging.INFO)
    file_handler.setLevel(logging.DEBUG)

    # Create formatters and add them to the handlers
    console_formatter = logging.Formatter(f'%(asctime)s - {deviceID} - {osVersion} - %(name)s - %(levelname)s - %(message)s')
    file_formatter = logging.Formatter(f'%(asctime)s - {deviceID} - {osVersion} - %(name)s - %(levelname)s - %(message)s')

    console_handler.setFormatter(console_formatter)
    file_handler.setFormatter(file_formatter)

    # Add the handlers to the logger
    log.addHandler(console_handler)
    log.addHandler(file_handler)

    return log

def recordSensorStatus(name, status, value=None):
    entry = dict(status or sensorHealth.error("no status reported"))
    if value is not None:
        entry["value"] = value
    sensorStatus[name] = entry

def capturePhoto(deviceID):
    imagePath = cameraSensor.captureCameraImage(log, deviceID)
    if imagePath:
        payloadData.update({"image": imagePath})
        rgba = imageToRGBA.getRgbaFromImage(imagePath)
        log.info(f"RGBA: {rgba}")
        payloadData.update({"water_rgba": rgba})
    else:
        payloadData.update({"image": None})

    # captureCameraImage() can return a path even when the capture failed, so
    # only call the camera ok if the image actually landed on disk.
    if imagePath and os.path.exists(imagePath):
        recordSensorStatus("camera", sensorHealth.ok())
    elif not cameraSensor.isCameraAvailable():
        recordSensorStatus("camera", sensorHealth.absent())
    else:
        recordSensorStatus("camera", sensorHealth.error("image capture failed"))

def captureTemperature():
    value = temperatureSensor.captureTemperature(log)
    payloadData.update({"water_temperature": value})
    recordSensorStatus("temperature", temperatureSensor.lastStatus, value)

# Conductivity and pH use the water temperature captured earlier in the same
# cycle for compensation, so captureTemperature() must run before them.
def captureConductivity():
    value = conductivitySensor.captureConductivity(log, payloadData.get("water_temperature"))
    payloadData.update({"sensor_conductivity": value})
    recordSensorStatus("conductivity", conductivitySensor.lastStatus, value)

def capturepH():
    value = phSensor.capturepH(log, payloadData.get("water_temperature"))
    payloadData.update({"sensor_ph": value})
    recordSensorStatus("ph", phSensor.lastStatus, value)

def captureORP():
    value = orpSensor.captureORP(log)
    payloadData.update({"sensor_orp": value})
    recordSensorStatus("orp", orpSensor.lastStatus, value)

def sendDataPayload():
    # Mesh only: there is no internet, so don't try HTTP or fill its backlog.
    # If the mesh queue can't be written, save to the backlog instead.
    if comms and comms["mode"] == "only":
        if not meshLink.enqueue(payloadData, log):
            payload.savePayload(payloadData, log)
        meshLink.send(comms, payloadData['deviceID'], interval, log)
        return

    if secrets is None:
        log.error("No usable config, so this reading is saved, not uploaded. "
                  "Fix waterMonitor.ini and restart.")
        payload.savePayload(payloadData, log)
        return

    # Snapshot of this capture's sensors, reported in the device status.
    lastCapture = {
        "captureDateTime": payloadData.get('capture_datetime'),
        "sensors": dict(sensorStatus),
    }
    # Current settings, so the server knows how often to expect this device.
    deviceConfig = {"sleepIntervalSec": interval, "configSource": configSource}
    outcome = payload.uploadPayload(payloadData, log, secrets, fromFile=False,
                                    lastCapture=lastCapture, deviceConfig=deviceConfig)
    if not comms:
        return

    if comms["mode"] == "always":
        meshLink.enqueue(payloadData, log)
        meshLink.send(comms, payloadData['deviceID'], interval, log)
    elif outcome == payload.SENT:
        # Wifi/LTE works, so leave the mesh quiet and forget what wifi delivered.
        meshLink.dropUploaded(payload.backlogCaptureTimes(), log)
    elif outcome == payload.RETRY:
        # The full reading and its photo are in the wifi backlog; also send the
        # measurements over the mesh now. (A REFUSED reading would be refused
        # from the gateway too.)
        meshLink.enqueue(payloadData, log, inBacklog=True)
        meshLink.send(comms, payloadData['deviceID'], interval, log)

if __name__ == "__main__":
    loadedConfig = configStore.load()
    log = initlog(loadedConfig[0])
    getConfig(*loadedConfig)
    main()
