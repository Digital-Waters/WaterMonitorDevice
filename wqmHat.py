import time
from smbus2 import SMBus
from smbus2 import i2c_msg
import logging
import RPi.GPIO as GPIO
import struct


# TODO: I think a lot of the constants in this file should come from a
# configuration file somewhere


# Note: 
# We have a nice opportunity with the ADS1115 input mux:
# That is we can reference any of the inputs both to ground and 
# one of the designed differential inputs. This means we can acually
# read the value of our reference input directly which should improve our
# accuracy. 
 

class WqmMeasurement:
    def __init__(self, i2caddr, ch, idx):
        self.i2caddr = addr


class WqmCalibration:
    """
    Calibration structure for the various probes and sensors. This class
    encapsulates the temperature compensation, curve adjustments, and other
    probe-specific calibration adjustements. There are serialize and 
    deserialize methods for writing and reading the structure to/from a file
    """
    def __init__(self):
        pass


class AdcAds1115:
    """
    The ADS1115 is an I2C ADC with 4 channels that can be configured as single
    ended or differential. The registers are accessed indirectly using the 
    register address pointer. There are 4 registers:
    - 00: Conversion register
    - 01: Config register
    - 02: Lo_thresh register
    - 03: Hi_thresh register
    
    The config register takes the form:
       15     14:12    11:9        8      7:5      4     3     2    1:0
       OS   MUX[2:0]  PGA[2:0]   MODE  DR[2:0]            COMP
                                                 Mode   Pol   Lat   Que
                                                    
    OS: Status or Conversion start 
    
    MUX: 000b  AINp = AIN0; AINn = AIN1 *
         001b  AINp = AIN0; AINn = AIN3
         010b  AINp = AIN1; AINn = AIN3
         011b  AINp = AIN2; AINn = AIN3 *
         100b  AINP = AIN0; AINn = GND
         101b  AINP = AIN1; AINn = GND
         110b  AINP = AIN2; AINn = GND
         111b  AINP = AIN3; AINn = GND
         
    PGA: 000b  FSR = +- 6.144 
         001b  FSR = +- 4.096
         010b  FSR = +- 2.048
         011b  FSR = +- 1.024
         100b  FSR = +- 0.512
         101b  FSR = +- 0.256
         110b  FSR = +- 0.256
         111b  FSR = +- 0.256
         
    Mode: 0: Continuous conversion
          1: Single-shot or power-down

    DR: Data rate:
        000b: 8 SPS
        001b: 16 SPS
        010b: 32 SPS
        011b: 64 SPS
        100b: 128 SPS
        101b: 250 SPS
        110b: 475 SPS
        111b: 860 SPS

    COMP: controls the Alert/RDY pin. For our purposes we want it
          set to 0 0 11 (disabled / high-impedance)
                                                    
    """    
    REG_CONV = 0x00
    REG_CONF = 0x01
    REG_LO_THRESH = 0x02
    REG_HI_THRESH = 0x03
    
    
    CH_0_1 = 0x00
    CH_0_3 = 0x01
    CH_1_3 = 0x02
    CH_2_3 = 0x03
    CH_0   = 0x04
    CH_1   = 0x05
    CH_2   = 0x06
    CH_3   = 0x07
    
    
    FSR6_144 = dict(rv=0x00, val=6.144, lsb=0.0001875)
    FSR4_096 = dict(rv=0x01, val=4.096, lsb=0.000125)
    FSR2_048 = dict(rv=0x02, val=2.048, lsb=0.0000625)
    FSR1_024 = dict(rv=0x03, val=1.024, lsb=0.00003125)
    FSR0_512 = dict(rv=0x04, val=0.512, lsb=0.000015625)
    FSR0_256 = dict(rv=0x05, val=0.256, lsb=0.0000078125)
    
    RATE8   = 0x00
    RATE16  = 0x01
    RATE32  = 0x02
    RATE64  = 0x03
    RATE128 = 0x04
    RATE250 = 0x05
    RATE475 = 0x06
    RATE860 = 0x07
    
    def calibrate(self, ch, expected, settle, timeout):
        """
        Calibration routine for the given channel. Waits up to <timeout> 
        seconds for the channel <ch> to settle within <settle> RMS, then
        compares the read value against <expected> and adjusts the curve
        appropropriately 
        """
        pass
    
    def byteSwap(self, wordin):
        return ((wordin & 0xFF) << 8) | ((wordin >> 8) & 0xFF)
    
    def prepareConfig(self, mux, pga, dr):

        # default disables the alert pin and sets it to high-impedance and 
        # the convert bit set
        conf = 0x8003
        conf = conf | (mux << 12)
        conf = conf | (pga['rv'] << 9)
        conf = conf | (dr << 5)
        # And we'll set mode to single-shot for most of our usage
        conf = conf | (1 << 8)
        return self.byteSwap(conf)
    
    def setConversionRate(self, rate):
        """
        Changes the conversion rate from the default one or the one set at
        instantiation
        """
        if rate in range(AdcAds1115.RATE8, AdcAds1115.RATE860+1):
            self.rate = rate
        else:
            raise Exception("Parameter out of range")
    
    def readConfig(self):
        pass
    
    def conversionReady(self):
        """
        Read the ocnversion register and check the OS bit. If set then the 
        last conversion should be finished
        """
        try:
            with SMBus(1) as bus:
                word = self.byteSwap(bus.read_word_data(self.addr, AdcAds1115.REG_CONF))
                                
                bus.close()
                
                logger.debug(f'config_register: 0x{word:04X}')
                
                return (word & 0x8000) == 0x8000
                
        except Exception as e:
            self.log.warning(f"Exception: {e}")
            bus.close()
            return None
    
    def readConversion(self):
        """
        Returns the lasst conversion value in 0x00
        """
        try:
            with SMBus(1) as bus:

                raw = bus.read_word_data(self.addr, AdcAds1115.REG_CONV)
                (big_endian_value,) = struct.unpack('>h', struct.pack('<H', raw))

                bus.close()
                
                return big_endian_value * self.fsr['lsb']
                
                
        except Exception as e:
            self.log.warning(f"Exception: {e}")
            bus.close()
            return None
    
    def startConversion(self, ch, fsr):
        """
        Starts a conversion. If ch2 == CHG then the conversion will be single-ended.
        Otherwise it will be ch1-ch2 if a valid combination.
        FSR should be one of the FSRX constants specifying the full-scale-range
        """
        if not(ch in range(AdcAds1115.CH_0_1, AdcAds1115.CH_3+1)):
            raise Exception("Invalid parameter")
        
        # TODO: Make sure that FSR is a valid setting 

        try:
            with SMBus(1) as bus:
                self.fsr = fsr
                conf = self.prepareConfig(ch, fsr, self.rate)
                
                # Write the address followed by the configuration address 
                # pointer, followed by the configuration word MSB, LSB
                data = [(conf&0xFF), ((conf>>8) & 0xFF)]
                bus.write_i2c_block_data(self.addr, AdcAds1115.REG_CONF, data)
                                
                bus.close()
    
        except Exception as e:
            self.log.warning(f"Exception: {e}")
            bus.close()
            return None

    def __init__(self, log, i2c_addr, rate=0x00):
        self.log = logger.getChild('AdcAds1115')
        self.addr = i2c_addr
        self.setConversionRate(rate)



class RtcMcp7940:
    """
    Implementation of a driver for the MCP7940 RTC IC.
    To keep things simple, time is passed in and out of the 
    device as a UTC timestamp.
    
    
    """
    
    REG_RTC_SEC   = 0x00
    REG_RTC_MIN   = 0x01
    REG_RTC_HOUR  = 0x02
    REG_RTC_WKDAY = 0x03
    REG_RTC_DATE  = 0x04
    REG_RTC_MNTH  = 0x05
    REG_RTC_YEAR  = 0x06
    REG_RTC_CTRL  = 0x07
    REG_RTC_OSCTR = 0x08
    
    def bcdToInt(self, bcd, upper_mask):
        """
        This RTC uses BCD to represent each time register. This converts 
        a BCD representation to an integer
        """
        return (bcd & 0x0F) + ((bcd & upper_mask) >> 4)*10
    
    def intToBcd(self, int_in, upper_mask):
        """
        This RTC uses BCD to represent each time register; this converts
        an integer into its BCD representation
        """
        pass
        
            
    def isInited(self):
        """
        Checks to see if the oscillatoor is running. If not then it's a pretty
        good indication that the RTC has not been initialized
        """
        data = self.readReg(RtcMcp7940.REG_RTC_WKDAY)
        return ((data & 0x20) == 0x20) if data is not None else False  
    
    
    def configure(self, initial_timestamp):
        """
        This device needs some configuration depending on the mode we are 
        using. Namely, we need to enable the oscillator, configure the
        output pin as an alarm signal (normally low [TBD]), make sure
        the oscillator is actually running, make sure the VBAT EN flag is set,
        and verify that the EXTOSC bit is cleared in the RTCC register.
        We also need to do some time setting like making sure we're in 24-hour
        mode, etc.
        BUT: Because they mix control bits in with regular timekeeping bits 
        we need to be careful about setting and clearing these bits.
        
        From the datasheet:
            Note
        1: Loading invalid values into the time and
           date registers will result in undefined
           operation.
        2: To avoid rollover issues when loading
           new time and date values, the oscillator/
           clock input should be disabled by clearing
           the ST bit for External Crystal mode and
           the EXTOSC bit for External Clock Input
           mode. After waiting for the OSCRUN bit
           to clear, the new values can be loaded
           and the ST or EXTOSC bit can then be
           re-enabled.
        """
        # The default configuration is to set the oscillator to crystal
        # input, 24-hour time, and set the Multi Fuction Pin to Alarm
        # output
        
        pass
    
    def readReg(self, reg):
        try :
            with SMBus(1) as bus:
                data = bus.read_byte_data(self.addr, reg)
                return data
                
        except Exception as e:
            self.log.error(f'Could not read register {reg}: {e}')
            return None
        
    
    def writeReg(self, reg, val):
        pass
    
    def readUTCTimestamp(self):
        sec:int = 0;
        
        pass
    
    def readTime(self):
        """
        This RTC suggests reading all time registers at once to prevent
        rollover issues mid-read. This function reads, translates, and 
        populates the internal timstamp value which can be read using
        readUTCTimestamp()
        """
        try :
            with SMBus(1) as bus:
                data = bus.read_i2c_block_data(self.addr, RtcMcp7940.REG_RTC_SEC, 9)
                
                # this dude has bits all over the shop. We first
                # need to check the ST bit in the seconds register
                # to see if the thing is even running
                OscEnabled = (data[0] & 0x80) == 0x80 
                
                
                # Now we need to check the OSCRUN flag in the WKDAY register
                # To see if the unit is running
                OscRunning = (data[4] & 0x20) == 0x20
                 
                # Now parse each register and build the timestamp
                if(OscRunning):
                    self.log.debug('Oscillator is running')
                    seconds = self.bcdToInt(data[0], 0x70)#(data[0] & 0x0F) + ((data[0] & 0x70) >> 4)*10
                    self.log.debug(f'seconds: {seconds}')
                    minutes = self.bcdToInt(data[1], 0x70) #(data[1] & 0x0F) + ((data[1] & 0x70) >> 4)*10
                    self.log.debug(f'minutes: {minutes}')
                    # TODO: assumes we're in 24-hour mode
                    hours   = self.bcdToInt(data[2], 0x30) #, upper_mask)(data[2] & 0x0F) + ((data[2] & 0x30) >> 4)*10
                    self.log.debug(f'hours: {hours}')
                    date    = self.bcdToInt(data[4], 0x30)
                    self.log.debug(f'date: {date}')
                    month   = self.bcdToInt(data[5], 0x10)
                    self.log.debug(f'month: {month}')
                    leapyear = (data[5] & 0x20) == 0x20 
                    year    = self.bcdToInt(data[6], 0xF0)
                    self.log.debug(f'year: {year}')
                    
                    return True

                print('Oscillator is NOT running')
                return False
            
        except Exception as e:
            self.log.error(f'Unable to read RTC: {e}')
            return False
    
    def writeUTCTimestamp(self, timestamp):
        """
        This is used to set the RTC time given a UTC timestamp.
        """
        pass

    def setTime(self, d):
        """
        This function sets the RTC time based on input from a gmtime or
        strptime function
        """
        pass
    
    def readControl(self):
        pass
    
    def writeControl(self, ctrl):
        pass
    
    def readOscTrim(self):
        pass
    
    def writeOscTrim(self, osctrim):
        pass
    
    def __init__(self, log, addr):
        self.log = logger.getChild('RtcMcp7940')
        self.addr = addr
        self.last_timestamp = 0



class WqmHat:
    # EZO-EC default I2C address
    I2C_EC_ADDR = 0x64
    
    # ADC 1
    I2C_ADC1_ADDR = 0x48
    
    # ADC 2
    I2C_ADC2_ADDR = 0x49
    
    # RTC I2C Addr
    I2C_RTC_ADDR = 0x6F
    
    # Analog Enable pin
    ANALOG_ENABLE_PIN = 4 
    
    # TODO: This will depend on the board itself
    VERSION_STR = '0.1'
    
    def getVersion(self):
        return VERSION_STR
    
    def rtcInited(self):
        """
        Checks the RTC to see if the date is past 2025 as a poor-man's
        sanity check. We can also check the oscillator stopped flag.
        """
        return self.rtc.isInited()
    
    def rtcGetTime(self):
        """
        Returns the time from the RTC in TBD format
        """
        
        pass
    
    def rtcSetTime(self):
        """
        Sets the RTC time given the system time
        """ 
        pass
    
    def rtcWriteData(self):
        """
        Writes <data> 64-bytes to the RTC SRAM
        """
        pass
    
    def rtcReadData(self):
        """
        Reads 64-bytes <data> from the RTC SRAM
        """
        pass
    
    def rtcGetOffTimeStamp(self):
        """
        Gets the timestamp of the last time the RTC detected a power
        down event
        """
        pass
    
    def rtcGetOnTimeStamp(self):
        """
        Gets the timestamp of the last time the RTC detected a power
        up event
        """
        pass
    

    def capture(self, measurement, temp):
        
        pass
    
    def captureDO(self, temp:float):
        pass
    
    def capturePH(self, temp:float):
        pass
    
    def captureORP(self, temp:float):
        pass

    def captureTurb(self, temp:float):
        pass

    def captureTemp(self):
        try:
            print("Nothing")
        except Exception as e:
            self.log.error(f"Temperature read failed: {e}")
            return None

    def captureConductivity(self, temp):
        try:
            with SMBus(1) as bus:
                # write the current temperature
                # TODO
                
                # read back the EC 
                write = i2c_msg.write(WqmHat.I2C_EC_ADDR, [ord('R')])
                bus.i2c_rdwr(write)
                time.sleep(0.6)  # EZO-EC needs ~600ms for a reading

                read = i2c_msg.read(WqmHat.I2C_EC_ADDR, 31)
                bus.i2c_rdwr(read)
                response = list(read)

                response_code = response[0]
                if response_code != 1:
                    # self.log.warning(f"Atlas Scientific EZO-EC response code {response_code} — probe not ready or error.")
                    raise Exception(f"Atlas Scientific EZO-EC response code {response_code} — probe not ready or error.")
                
                bus.close()
    
            # Response format: EC,TDS,SAL,SG — return EC value in uS/cm
            data_string = ''.join(chr(b) for b in response[1:] if b != 0).strip()
            ec = float(data_string.split(',')[0])
            self.log.info(f"Conductivity (EZO-EC): {ec} uS/cm")
            return ec
    
        except Exception as e:
            self.log.warning(f"Exception: {e}")
            bus.close()
            return None

    def readADC(self, idx:int, ch:int):
        adc_val = None
        if self.enabled == False:
            raise Exception("Hat not enabled")
        
        if idx == 0:
            self.adc1.startConversion(ch, AdcAds1115.FSR2_048)
            while not self.adc1.conversionReady():
                # TODO: We need a breakout here 
                time.sleep(0.1)
            
            adc_val = self.adc1.readConversion()
                        
        elif idx == 1:
            self.adc2.startConversion(ch, AdcAds1115.FSR2_048)
            while not self.adc2.conversionReady():
                # TODO: We need a breakout here 
                time.sleep(0.1)
            
            adc_val = self.adc2.readConversion()
        else:
            raise Exception("Invalid ADC index")
        
        return adc_val

    def enable(self):
        GPIO.output(7, GPIO.HIGH)
        time.sleep(1)
        self.enabled = True
		
    def disable(self):
        GPIO.output(7, GPIO.LOW)
        self.enabled = False

    def __init__(self, log, calibration=0):
        self.log = logger.getChild('WqmHat')
        self.enabled = False
        self.adc1 = AdcAds1115(log, WqmHat.I2C_ADC1_ADDR)
        self.adc2 = AdcAds1115(log, WqmHat.I2C_ADC2_ADDR)
        self.rtc = RtcMcp7940(log, WqmHat.I2C_RTC_ADDR)
        GPIO.setmode(GPIO.BOARD)
        GPIO.setup(7, GPIO.OUT)
        self.log.info("WqmHat initialized")
        
        
if __name__ == "__main__":
    print("Running stand-alone")
    logging.basicConfig(level=logging.NOTSET)
    logger = logging.getLogger('DWLogger')
    
    
    logger.warning("Testing")
    try:
        hat = WqmHat(logger)
        
        if hat.rtcInited():
            logger.info("RTC has been initialized, maybe")
        else:
            logger.error("RTC has NOT been initialized")
            # So initialize it:
            utc = time.gmtime(time.time())
            
        
        hat.enable() 
        time.sleep(2)
        
        val = hat.readADC(0, AdcAds1115.CH_0_1)
        print(f'Adc[0,0:1] value: {val}')

        val = hat.readADC(0, AdcAds1115.CH_0_3)
        print(f'Adc[0,0:3] value: {val}')

        val = hat.readADC(0, AdcAds1115.CH_1_3)
        print(f'Adc[0,1:3] value: {val}')

        val = hat.readADC(0, AdcAds1115.CH_2_3)
        print(f'Adc[0,2:3] value: {val}')

        val = hat.readADC(0, AdcAds1115.CH_0)
        print(f'Adc[0,0:GND] value: {val}')

        val = hat.readADC(0, AdcAds1115.CH_1)
        print(f'Adc[0,1:GND] value: {val}')
        
        val = hat.readADC(0, AdcAds1115.CH_2)
        print(f'Adc[0,2:GND] value: {val}')

        val = hat.readADC(0, AdcAds1115.CH_3)
        print(f'Adc[0,3:GND] value: {val}')
        
        val = hat.readADC(1, AdcAds1115.CH_0_1)
        print(f'Adc[1,0:1] value: {val}')

        val = hat.readADC(1, AdcAds1115.CH_0_3)
        print(f'Adc[1,0:3] value: {val}')

        val = hat.readADC(1, AdcAds1115.CH_1_3)
        print(f'Adc[1,1:3] value: {val}')

        val = hat.readADC(1, AdcAds1115.CH_2_3)
        print(f'Adc[1,2:3] value: {val}')

        val = hat.readADC(1, AdcAds1115.CH_0)
        print(f'Adc[1,0:GND] value: {val}')

        val = hat.readADC(1, AdcAds1115.CH_1)
        print(f'Adc[1,1:GND] value: {val}')
        
        val = hat.readADC(1, AdcAds1115.CH_2)
        print(f'Adc[1,2:GND] value: {val}')

        val = hat.readADC(1, AdcAds1115.CH_3)
        print(f'Adc[1,3:GND] value: {val}')
        
        hat.disable()
        
    except Exception as e:
        logger.warning(f"Exception: {e}")
            