# WaterMonitorDevice
All the code that runs on our water monitoring devices. 

Our monitoring devices are the basis of our operation. They generate all the data that we use to find actionable insights. As such, it's extremely important that the data they create is consistent and the photo's of water are captured with specific hardware and configuration settings.

The big idea behind our system is to find patterns in lots of data. Taking a photo of water is relatively inexpensive. By taking the photo underwater, in a light-contained enclosure, we're removing all light as a variable in our data. 
Because the only light all our devices will use is the same, we can take photos regardless of external conditions (like time of day, weather, shade, etc) and ensure our data is consistent. For this reason, we also insist all our devices use the same camera. Different camera manufacteurers will have small differences in the image and light quality that can impact our data. 

These devices will be bought and maintained by field volunteers. People who might have zero technical know-how. 
As such, ensure that any work you do is done in the spirit of making their lives and volunteer duties as easy as possible.

# Contribution Guidelines
There are plenty of issues that are open that represent work that needs to be done. You can choose something there to get started or create your own issues. 
There is nothing too small. If you see any spelling or grammar errors, or no documentation at all, please feel free to create an issues and submit a pull request. 
All contributions / pull requests will need to be approved by Digital Waters engineering. 

Also, feel free to introduce yourself in a comment or in our repo Discussions board! We'd love to connect and collaborate with like-minded people. Don't be a stranger :D

## Testing the Camera Code on Raspberry Pi Zero 2 W
Before uploading the cam_code make sure the pi is tested for the camera module and working

### Requirements
1. Raspberry Pi Zero 2 W
2. Camera Module (e.g., Raspberry Pi Camera Module V2)
3. Camera Ribbon Cable
4. MicroSD Card (with Raspberry Pi OS installed)
5. Power Supply
6. Display and Keyboard/Mouse (or remote access setup)

### Step-by-Step Guide
#### 1. Hardware Setup
1. Power Off the Raspberry Pi: Ensure the Raspberry Pi Zero 2 W is powered off before connecting any hardware.
2. Connect the Camera Module: 
   - Attach the camera module to the Raspberry Pi Zero 2 W using the camera ribbon cable.
   - Ensure the blue side of the cable is facing away from the Raspberry Pi board and insert the cable into the camera connector (CSI port) on the Raspberry Pi. Secure the connector by gently pressing the tabs on either side.
3. Insert the MicroSD Card: Make sure the MicroSD card with the Raspberry Pi OS installed is inserted into the Raspberry Pi.

#### 2. Connecting to your Raspberry Pi
We use SSH to connect to our RPi. 
On Windows: WinSCP, Putty. Visual Studio also has plugins that enable this.

#### 3. Software Installation
1. Power On the Raspberry Pi: Connect the power supply to the Raspberry Pi Zero 2 W and wait for it to boot up.
2. Update the System: Open a terminal and run the following commands to update the system:
   ```
   sudo apt-get update
   sudo apt-get upgrade
   ```
3. Enable the Camera Interface: Use the Raspberry Pi Configuration tool to enable the camera interface.
   - Open the Raspberry Pi Configuration tool by running:
     ```
     sudo raspi-config
     ```
   - Navigate to `Interfacing Options` > `Camera` and select `Enable`.
   - Reboot the Raspberry Pi for the changes to take effect:
     ```
     sudo reboot
     ```
4. Install Required Packages: Install the `libcamera` utilities which include `libcamera-hello`.
   ```
   sudo apt-get install libcamera-apps
   ```

#### 4. Testing the Camera Module
1. Check Camera Connection: After rebooting, verify that the camera module is detected by running:
   ```
   vcgencmd get_camera
   ```
   The output should be:
   ```
   supported=1 detected=1
   ```
   This indicates that the camera module is supported and detected.

2. Run `libcamera-hello` Command: Use the `libcamera-hello` command to test the camera module.
   ```
   libcamera-hello
   ```
   This command opens a preview window and displays the live camera feed. This is a good test to ensure that the camera module is working correctly.

3. Capture an Image: Use the `libcamera-still` command to capture an image.
   ```
   libcamera-still -o test_image.jpg
   ```
   This command captures an image and saves it as `test_image.jpg` in the current directory.

4. Record a Video: Use the `libcamera-vid` command to record a video.
   ```
   libcamera-vid -o test_video.h264 -t 10000
   ```
   This command records a 10-second video and saves it as `test_video.h264` in the current directory.

5. View the Captured Image and Video: Use an image viewer or media player to view the captured image and video to ensure the camera module is working correctly.

### Troubleshooting
- Camera Not Detected: If the camera is not detected (`vcgencmd get_camera` returns `detected=0`), check the ribbon cable connection and ensure it is properly seated in the CSI port.
- No Image or Video Output: If no image or video is captured, ensure that the camera interface is enabled in the Raspberry Pi Configuration tool and that the camera module is properly connected.







# Prototyping the temperature Code on Raspberry Pi Zero 2 W
To run the sense_Temp1.py code on a Raspberry Pi Zero 2 W, which is designed to read temperature data from a DS18B20 sensor, you need to follow pre-requisite steps for both hardware and software setup:

### Hardware Setup
1. DS18B20 Sensor: Ensure you have a DS18B20 temperature sensor.
2. Wiring:
   - GND: Connect the GND pin of the DS18B20 to a ground pin on the Raspberry Pi.
   - VCC: Connect the VCC pin of the DS18B20 to a 3.3V or 5V pin on the Raspberry Pi.
   - Data: Connect the data pin of the DS18B20 to a GPIO pin on the Raspberry Pi (e.g., GPIO4).

### Software Setup
1. Enable 1-Wire Interface:
   - Open the Raspberry Pi configuration tool:
     ```
     sudo raspi-config
     ```
   - Navigate to `Interfacing Options` > `1-Wire` and select `Enable`.
   - Reboot the Raspberry Pi to apply the changes:
     ```
     sudo reboot
     ```

2. Install Required Packages:
   - Ensure you have the necessary packages installed:
     ```
     sudo apt-get update
     sudo apt-get install python3 python3-pip
     ```

3. Load 1-Wire Kernel Modules:
   - Ensure the 1-Wire kernel modules are loaded. Add the following lines to `/boot/config.txt`:
     ```
     dtoverlay=w1-gpio
     ```
   - You may also need to manually load the modules:
     ```
     sudo modprobe w1-gpio
     sudo modprobe w1-therm
     ```

4. Check for the Sensor:
   - Verify the sensor is detected. After rebooting, you should see a directory named `/sys/bus/w1/devices/` that contains directories with names starting with `28-` (the DS18B20 sensor's family code). You can check it by:
     ```
     ls /sys/bus/w1/devices/
     ```

### Running the Script
1. Create the Script File:
   - Download the Python script file (`sense_Temp1.py'`).

2. Run the Script:
   - Run the code in an IDE such as Thonny, Geany, etc.

   				OR

   - Make the script executable:
     ```
     chmod +x sense_Temp1.py
     ```
   - Run the script using Python 3:
     ```
     ./sense_Temp1.py
     ```

## Payload Script for Water Monitoring Device

This script (`Payload.py`) is designed to upload photos taken by water monitoring devices to a specified server. The script ensures the data consistency required for analysis by uploading photos with specific hardware and configuration settings.

### Requirements

- Python 3
- Necessary Python Packages: `requests`, `requests-toolbelt`



1. **Update the System:** Open a terminal and run the following commands to update the system:
  ```
   sudo apt-get update
   sudo apt-get upgrade
 ```
2. **Install Required Python Packages:** 
  ```
  sudo apt-get install python3 python3-pip
  pip3 install requests requests-toolbelt
  ```
3. **Create a Virtual Environment: (optional but recommended):** 
  ```
 python3 -m venv myenv
 source myenv/bin/activate
  ```
4. **Run the Script:** 
  ```
python3 Payload.py
  ```
### Troubleshooting
- **Upload Failures**: If uploads fail (500 Internal Server Error), check the server logs for any errors. You can view the logs by using the Heroku CLI:
 ```
heroku logs --tail --app your-heroku-app-name
  ```

## Automatic start of script on start-up
The following instructions allow the mainloop to start at the start-up of the raspberryPI.

1. create a service file using the following command: 

```
sudo nano /etc/systemd/system/myscript.service
```

2. write the following configuration details to the service file. This requires the path of the mainloop.py file, this can be obtained by typing `readlink -f mainloop.py` in the working directory: 

```
[Unit]
Description=My Python Script
After=network.target

[Service]
ExecStart=/usr/bin/python3 [path to mainloop.py]
WorkingDirectory=[path to the directory that main.py is in]
StandardOutput=inherit
StandardError=inherit
Restart=always
User=pi

[Install]
WantedBy=multi-user.target

```

next `ctrl-s` to save and `ctrl-x` to exit



3. Enable the service file by typing the following commands: 

```
sudo systemctl daemon-reload
sudo systemctl enable myscript.service
```

4. test the service file by manually starting it:

```
sudo systemctl start myscript.service
```

5. monitoring the terminal of the file: 

```
sudo systemctl status myscript.service
```

6. stop service: 

```
sudo systemctl stop myscript.service
```

7. restart the service: 

```
sudo systemctl restart myscript.service
```

8. disable the service: 

```
sudo systemctl disable myscript.service
```

# Storage and recovery
**Photos.** Before each capture the device checks how full the SD card is. At 80%
it deletes the oldest uploaded photos until the card is at 70%. Photos still
waiting to upload are deleted only if that is not enough, and their readings
still upload. Change the limits with `imagecleanupstartpercent` and
`imagecleanupstoppercent` in `waterMonitor.ini`. Usage and deletions are logged
and reported in the device status.

**Config.** The program never writes to `waterMonitor.ini`. It keeps a copy of the
last version that worked in `waterMonitor.last-good.ini` and runs from that if the
file is broken or missing. With neither, it keeps sampling and saves readings
until the file is fixed. Restart the service after editing the file.

**Refused readings.** If the server says a saved reading is invalid, it moves to
`payload/payloadData.refused.txt` so it cannot block the ones behind it. After
fixing the cause, put them back with:

```
sudo systemctl stop dw_monitor
cd /home/rpi/dw && python3 payload.py --requeue-refused
sudo systemctl start dw_monitor
```

**Hangs.** If the program makes no progress for 15 minutes, systemd restarts it.

**Tests.** `python3 -m unittest discover tests` needs no hardware or network.

# Network reliability

Our devices keep sampling and logging even when they are offline — unsent
payloads are buffered on the SD card and uploaded once the link returns. The
upside is that we never lose data during a network blip. The downside is that a
*wedged* wifi link is invisible to the device itself: it will happily run for
days, generating data, while nobody receives its uploads.

Three pieces keep the link healthy, and a fourth recovers it when it isn't.
None of this lives in `dw_startup.sh` anymore — each is persistent config so it
survives reboots and driver reloads:

| Job | Where it lives |
| --- | --- |
| Join the wifi network | `/etc/wpa_supplicant/wpa_supplicant.conf` (written by the Raspberry Pi Imager when you flash the card) |
| Keep the USB adapter awake (no power-save) | `/etc/modprobe.d/8821cu.conf` — see `tools/8821cu.conf` |
| Use the external USB antenna only (disable the onboard radio) | `/boot/config.txt`: `dtoverlay=disable-wifi` |
| Detect an offline device and recover it | `dw_netwatch.timer` → `dw_netwatch.sh` |

### AIC8800 "AX300" USB adapters

Cheap WiFi 6 nano adapters (e.g. the AX5L) use the AIC8800DC chip, which has no
in-kernel driver on our images. `tools/install.sh` detects one on USB and builds
the [aic8800dc DKMS driver](https://github.com/Kiborgik/aic8800dc-linux-patched)
(pinned commit; ~15 min on a Zero 2 W). Force it with `INSTALL_AIC8800=1`, or
skip it with `INSTALL_AIC8800=0`. These adapters first show up as a fake driver
CD-ROM (`lsusb`: `a69c:5721`); the driver's udev rule ejects it so the wifi
device appears.

### Keeping the onboard radio as a fallback

`sudo KEEP_ONBOARD_WIFI=1 bash tools/install.sh` leaves the onboard radio on
instead of disabling it. With two radios the kernel's `wlan0`/`wlan1` order
changes from boot to boot, so the external adapter is pinned to the name
`wlanext` (`tools/10-wlanext.link`) and given dhcpcd route metric 200 so it is
preferred. To see which radio traffic is using:

```
ip route get 1.1.1.1
```

`dev wlanext` means the external antenna; `wlan0`/`wlan1` means the onboard
radio.

A Meshtastic device keeps the onboard radio on by default: the modem takes the
Pi Zero's only USB port, so the onboard radio is its only wifi. install.sh turns
it back on (comments out `dtoverlay=disable-wifi`) when `waterMonitor.ini` has
`modem = meshtastic` or `INSTALL_MESHTASTIC=1` is set. `KEEP_ONBOARD_WIFI=0`
overrides this.

> **Why not power-save via `iw`?** The old startup script ran
> `iw dev wlan0 set power_save off`, which needs the `iw` package (not installed
> on our image) and only lasts until the next driver reload. The modprobe option
> in `tools/8821cu.conf` is the durable replacement.

## Connectivity watchdog (`dw_netwatch`)

`dw_netwatch.sh` runs every 5 minutes. It pings the public internet (1.1.1.1 /
8.8.8.8 — deliberately **not** our own API, so a server-side outage can never
reboot a field device). While the internet is reachable it does nothing. Once
the device has been offline for a sustained stretch it escalates:

- **~10 min offline:** restart whatever networking services are actually running
  (`try-restart` is a no-op for inactive units, so this works whether the device
  uses `wpa_supplicant`/`dhcpcd` or NetworkManager).
- **~60 min offline:** reboot, as a last resort.

Reboots are rate-limited by system uptime (`REBOOT_MIN_UPTIME`, default 1 hour),
so the watchdog can never fall into a reboot loop. Because it only ever acts
when the device is *already* offline, it cannot make a healthy device worse.

### Install

Copy the tools into the device working dir and the config files into place:

```
sudo cp tools/8821cu.conf /etc/modprobe.d/8821cu.conf
cp tools/dw_netwatch.sh /home/rpi/dw/dw_netwatch.sh
chmod +x /home/rpi/dw/dw_netwatch.sh
sudo cp tools/dw_netwatch.service tools/dw_netwatch.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now dw_netwatch.timer
```

Confirm it is scheduled and watch it run:

```
systemctl list-timers dw_netwatch.timer
journalctl -u dw_netwatch.service -f
```

To tune the thresholds on a device without editing the script, create
`/etc/default/dw_netwatch` and override any of the values at the top of
`dw_netwatch.sh` (e.g. `FAIL_BEFORE_REBOOT=6`).

# Prototyping SPI-based sensor interface boards 


### Hardware Setup
(See https://github.com/Digital-Waters/WaterMonitorDevice/wiki/MCP3208%E2%80%90Based-Analog-Sensor-Interface)
1. You will need the sensor board version 0.0.1 - 0.0.X and at least one sensor probe or probe emulator.
2. Wiring:

| MCP 3208 | RPi Pin Name | RPi Header Pin|
|:--------:|:------------:|:--------------:|
| SPI_GND  |  GND         | 39,34,30,25,20 |
| SPI_SCLK | SPI0_SCLK    | 23             |
| SPI_MISO | SPI0_MISO    | 21             |
| SPI_MOSI | SPI0_MOSI    | 19             |
|  SPI_CS  | SPI0_CE0     | 24             |


### Software Setup
1. Enable the SPI Interface:
   - Open the Raspberry Pi configuration tool:
     ```
     sudo raspi-config
     ```
   - Navigate to `Interfacing Options` > `SPI` and select `Enable`.
   - Reboot the Raspberry Pi to apply the changes:
     ```
     sudo reboot
     ```

2. Install Required Packages:
   - Ensure you have the necessary packages installed:
     ```
     sudo apt update
     sudo apt install python3 python3-pip
     sudo apt install python3-spidev
     ```

3. Verify SPI Kernel Modules:
   - Check that the SPI drivers are loaded using:
     ```
     lsmod | grep spi 
     ```
   - You should see at least **spidev** listed

### Running the Script
1. Create the Script File:
   - Download the Python script file (`spi_test.py`).

2. Run the Script:
   - Run the code in an IDE such as Thonny, Geany, Pycharm, etc.
   
   OR

   - Run the script using Python 3:
     ```
     python3 spi_test.py
     ```

The script will display the raw and corrected values for Channel 1 at one second intervals.
If using pH or ORP probes, you can test the values by alternating between calibration solutions or homemade solutions 
(e.g. vinegar, water, and baking soda for pH; distilled water, dilute hydrogen peroxide, and dilute bleach solutions for 
ORP).
You can also simulate probe inputs by attaching an appropriate adjustable voltage supply to the probe input. 

**CAUTION**: Do not exceed the voltage limits for the probe input you are simulating!

# Meshtastic Comms
A device can send its readings over [Meshtastic](https://meshtastic.org), a LoRa
mesh network, where there is no wifi or LTE. Photos are far too large for the
mesh: it carries the probe readings and the RGBA value, and photos go over
wifi/LTE only.

```
 SHORE BOX                                        GATEWAY (home, office, ...)
 Pi (meshLink.py) --USB-- mesh node  ~~ LoRa ~~  mesh node --USB-- meshGateway.py -- HTTPS --> API
        ^                          (relay nodes)                         |
        +---------------- "saved, delete your copy" --------------------+
```

The device keeps each reading until a gateway confirms it is saved to the
gateway's disk. The gateway keeps it until the API accepts it. Either side can
lose power, radio or internet without losing readings.

## On the device
1. Flash the node (e.g. Heltec V4) with the latest **stable** firmware, set its
   region and plug it into the Pi's OTG port. Use the same LoRa preset as the
   gateway and any relays.
2. Add this to `waterMonitor.ini`:

   ```
   [COMMS]
   modem = meshtastic
   dest = !1a2b3c4d
   mode = only
   ```
   With `mode = only` the device needs no API key; leave `[SECRETS]` as it is.
3. Run `sudo bash tools/install.sh`, which installs the Meshtastic library when
   it sees that setting and keeps the onboard wifi radio on, since the modem
   takes the USB port an external antenna would use. Reboot afterwards.

| Setting | Default | Meaning |
|---|---|---|
| `dest` | required | Gateway node ID. List two, comma-separated, for redundancy; the second is tried when the first does not answer. |
| `mode` | `fallback` | `fallback`: wifi/LTE first, mesh when that fails. `always`: both. `only`: mesh only. |
| `port` | find it | Serial port, e.g. `/dev/ttyACM0`. |
| `ack_timeout` | `60` | Seconds to wait for each gateway. |
| `max_per_cycle` | `6` | Most readings sent per cycle, to limit airtime. |
| `require_pki` | `yes` | Only trust encrypted direct messages. Must match the gateway. |
| `ch` | `0` | Channel index, used only with `require_pki = no`. |

Set `sleepinterval` to 900 (15 minutes) or more on mesh devices. Airtime is
shared with everyone in range, and each relay repeats every message.

With `mode = only` the device never uploads photos. They stay in `images/` on the
SD card until it reaches `imagecleanupstartpercent`, then the oldest are deleted.
Collect them before that if you want them. In the other modes a photo is uploaded
when wifi/LTE returns, and the server adds it to the reading the mesh delivered.

## The gateway
Any always-on Linux machine with internet and its own Meshtastic node, such as a
spare Pi. It must not be the monitoring device itself.

```
sudo useradd --system --create-home --groups dialout meshgw
sudo git clone https://github.com/Digital-Waters/WaterMonitorDevice.git /opt/WaterMonitorDevice
cd /opt/WaterMonitorDevice/gateway
sudo python3 -m venv venv
sudo venv/bin/pip install "meshtastic>=2.7.11,<3" requests
sudo cp gateway.example.ini gateway.ini        # set api_key; check the radio port
sudo cp devices.example.csv devices.csv        # one line per device
sudo chown -R meshgw: . && sudo chmod 600 gateway.ini
sudo cp mesh_gateway.service /etc/systemd/system/
sudo systemctl enable --now mesh_gateway
```

`gateway.ini` holds the gateway's own API key, which it uses for every device it
serves. Create one key per gateway in the admin site. Restart the service after
changing it.

`devices.csv` links each device's **node ID** to its serial number. Edits are
picked up without a restart. Every device must exist in the admin site.

```
journalctl -u mesh_gateway -f                                  # watch it work
sudo -u meshgw venv/bin/python meshGateway.py --status         # waiting / sent / rejected
sudo -u meshgw venv/bin/python meshGateway.py --retry          # after fixing the cause
```

The gateway's clock must be right (NTP), because mesh-only devices set their time
from it.

## If nothing arrives
- The device and gateway nodes must have seen each other (each listed in the
  other's node list) before encrypted direct messages work.
- `not in devices.csv` in the gateway log: the node ID is missing or wrong.
- `Was the modem moved?`: the node is listed against a different box's serial.
- `not PKI encrypted`: update the node firmware, or see `require_pki`.

## Tests
`python3 -m unittest discover tests` runs the device and gateway against each
other over a simulated radio. No hardware or network is needed, but
`meshtastic` must be installed.
