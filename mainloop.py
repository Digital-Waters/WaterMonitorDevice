import os
import shutil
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
from configparser import ConfigParser
import configWriter
import imageToRGBA
import sensorHealth
import deviceClock
import meshLink


interval = 5  # Set interval in seconds
# Rolling-log defaults (overridable in waterMonitor.ini [GENERAL]):
# each log file grows to LogMaxFileSizeMB, then rolls over; we keep LogFileCount
# files total (the active file plus rolled backups), so at most
# LogMaxFileSizeMB * LogFileCount MB on disk.
LogMaxFileSizeMB = 5
LogFileCount = 20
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

def getConfig(): 
    global interval, sensors, secrets, comms
    config = ConfigParser(interpolation=None)

    try:
        config.read("waterMonitor.ini")
        interval = int(config["GENERAL"]["sleepInterval"])
        secrets = config["SECRETS"]
        comms = meshLink.parseComms(config, log)
        log.info("successfully parsed the config file!")
    except:
        # createConfig() overwrites the file, which holds this device's API key,
        # so keep a copy of whatever was there.
        if os.path.exists("waterMonitor.ini"):
            backup = f"waterMonitor.ini.bad-{int(time.time())}"
            shutil.copy2("waterMonitor.ini", backup)
            log.error(f"waterMonitor.ini is not usable; saved a copy as {backup}")
        configWriter.createConfig()
        getConfig()
        log.error("error parsing config file, will use default values!")


def main():
    # Load the device ID
    deviceID = load_device_id()

    # Main loop. Gather all sensor data and upload
    log.info(f"Device ID loaded: {deviceID}")
    log.info("Starting main loop...")

    while True:
        try:
            # Capture sensor data
            capturePhoto(deviceID)
            captureTemperature()
            captureConductivity()
            capturepH()
            captureORP()
            #captureTerpidity()
            
            # Add device ID to payload data
            payloadData['deviceID'] = deviceID
            # UTC with an explicit offset: v2 interprets a naive timestamp as
            # UTC, so sending local Pi time (no offset) would store the wrong
            # instant if the device's clock is not on UTC.
            payloadData['capture_datetime'] = datetime.now(timezone.utc).isoformat()
            if comms:
                # A mesh-only device has no NTP; see deviceClock.
                stamp, unsure = deviceClock.stamp()
                payloadData['capture_datetime'] = stamp
                payloadData.pop(deviceClock.UNSURE_KEY, None)
                if unsure:
                    payloadData[deviceClock.UNSURE_KEY] = unsure
            
            log.info(f"Config file apiurl: {secrets}")
    
            # Upload the payload
            sendDataPayload()

        except KeyboardInterrupt:
            log.info("Shutting down...")
            break

        #finally:
        log.info(f"*** In main(). Sleeping for {interval} seconds...")
        time.sleep(interval)

def initlog():
    # Create a custom log
    log = logging.getLogger('DWLogger')

    osVersion = platform.version()
    deviceID = load_device_id()  # Dynamically retrieve device ID

    # Clear existing handlers to prevent duplicate logs
    if log.hasHandlers():
        log.handlers.clear()

    # Set the overall logging level
    log.setLevel(logging.DEBUG)

    # Read rolling-log settings from the config with safe fallbacks. initlog()
    # runs before getConfig(), so we read the ini directly here; if it is missing
    # (fresh device) the fallbacks apply.
    logConfig = ConfigParser(interpolation=None)
    logConfig.read("waterMonitor.ini")
    maxFileSizeMB = logConfig.getint("GENERAL", "LogMaxFileSizeMB", fallback=LogMaxFileSizeMB)
    fileCount = logConfig.getint("GENERAL", "LogFileCount", fallback=LogFileCount)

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
    # Snapshot of this capture's sensors, reported in the device status.
    lastCapture = {
        "captureDateTime": payloadData.get('capture_datetime'),
        "sensors": dict(sensorStatus),
    }
    # Current settings, so the server knows how often to expect this device.
    deviceConfig = {"sleepIntervalSec": interval}

    # Mesh only: there is no internet, so don't try HTTP or fill its backlog.
    # If the mesh queue can't be written, save to the backlog instead.
    if comms and comms["mode"] == "only":
        if not meshLink.enqueue(payloadData, log):
            payload.savePayload(payloadData, log)
        meshLink.send(comms, payloadData['deviceID'], log)
        return

    uploaded = payload.uploadPayload(payloadData, log, secrets, fromFile=False,
                                     lastCapture=lastCapture, deviceConfig=deviceConfig)
    if not comms:
        return

    if comms["mode"] == "always":
        meshLink.enqueue(payloadData, log)
        meshLink.send(comms, payloadData['deviceID'], log)
    elif uploaded:
        # Wifi/LTE works, so leave the mesh quiet and forget what wifi delivered.
        meshLink.dropUploaded(payload.backlogCaptureTimes(), log)
    else:
        # The full reading and its photo are in the wifi backlog; also send the
        # measurements over the mesh now.
        meshLink.enqueue(payloadData, log, inBacklog=True)
        meshLink.send(comms, payloadData['deviceID'], log)

if __name__ == "__main__":
    log = initlog()
    getConfig()
    main()
