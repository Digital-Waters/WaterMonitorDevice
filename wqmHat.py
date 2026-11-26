import time
from smbus2 import SMBus
from smbus2 import i2c_msg
import logging
import RPi.GPIO as GPIO
# from builtins import None
# from pip._vendor.distlib.util import OR
# from samba.tests.dcerpc import integer
# from meld.filters import try_compile
# from gi import importer

# import SMbus(1) as bus from smbus2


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
    REG_CONV=0x00
    REG_CONF=0x01
    REG_LO_THRESH=0x02
    REG_HI_THRESH=0x03
    
    
    CH_0_1 = 0x00
    CH_0_3 = 0x01
    CH_1_3 = 0x02
    CH_2_3 = 0x03
    CH_0 = 0x04
    CH_1 = 0x05
    CH_2 = 0x06
    CH_3 = 0x07
    
    
    
    
    FSR6_144 = dict(rv=0x00, val=6.144)
    FSR4_096 = dict(rv=0x01, val=4.096)
    FSR2_048 = dict(rv=0x02, val=2.048)
    FSR1_024 = dict(rv=0x03, val=1.024)
    FSR0_512 = dict(rv=0x04, val=0.512)
    FSR0_256 = dict(rv=0x05, val=0.256)
    
    RATE8   = 0x00
    RATE16  = 0x01
    RATE32  = 0x02
    RATE64  = 0x03
    RATE128 = 0x04
    RATE250 = 0x05
    RATE475 = 0x06
    RATE860 = 0x07
    
    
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
                
                print(f'config_register: 0x{word:04X}')
                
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

                word = bus.read_word_data(self.addr, AdcAds1115.REG_CONV)
                bus.close()
                
                return self.byteSwap(word)
                
                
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
                conf = self.prepareConfig(ch, fsr, self.rate)
                
                # Write the address followed by the configuration address 
                # pointer, followed by the configuration word MSB, LSB
                data = [(conf&0xFF), ((conf>>8) & 0xFF)]
                bus.write_i2c_block_data(self.addr, AdcAds1115.REG_CONF, data)
                
                
                # write = i2c_msg.write(self.addr, [ord('R')])
                # bus.i2c_rdwr(write)
                # time.sleep(0.6)  # EZO-EC needs ~600ms for a reading

                # read = i2c_msg.read(WqmHat.I2C_EC_ADDR, 31)
                # bus.i2c_rdwr(read)
                # response = list(read)

                # response_code = response[0]
                # if response_code != 1:
                #     # self.log.warning(f"Atlas Scientific EZO-EC response code {response_code} — probe not ready or error.")
                #     raise Exception(f"Atlas Scientific EZO-EC response code {response_code} — probe not ready or error.")
                
                bus.close()
    
            # Response format: EC,TDS,SAL,SG — return EC value in uS/cm
            # data_string = ''.join(chr(b) for b in response[1:] if b != 0).strip()
            # ec = float(data_string.split(',')[0])
            # self.log.info(f"Conductivity (EZO-EC): {ec} uS/cm")
            # return ec
            #

        # except ImportError:
        #     self.log.warning("smbus2 not available; cannot read Atlas Scientific EZO-EC probe.")
        #     return None
        except Exception as e:
            self.log.warning(f"Exception: {e}")
            bus.close()
            return None

        
    
    
    
    def __init__(self, log, i2c_addr, rate=0x00):
        self.log = log
        self.addr = i2c_addr
        self.setConversionRate(rate)
    
    


class WqmHat:
    # EZO-EC default I2C address
    I2C_EC_ADDR = 0x64
    
    # ADC 1
    I2C_ADC1_ADDR = 0x48
    
    # ADC 2
    I2C_ADC2_ADDR = 0x49
    
    # Analog Enable pin
    ANALOG_ENABLE_PIN = 4 
    
    # TODO: This will depend on the board itself
    VERSION_STR = '0.1'
    
    def getVersion(self):
        return VERSION_STR
    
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
        except ImportError:
            self.log.warning("smbus2 not available; cannot read Atlas Scientific EZO-EC probe.")
            return None
        except Exception as e:
            self.log.warning(f"Atlas Scientific EZO-EC read failed: {e}")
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
    
        # except ImportError:
        #     self.log.warning("smbus2 not available; cannot read Atlas Scientific EZO-EC probe.")
        #     return None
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
            self.adc2.startConversion(AdcAds1115.CH_0_1, AdcAds1115.FSR2_048)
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
        self.enabled = False
        self.log = log
        self.adc1 = AdcAds1115(log, WqmHat.I2C_ADC1_ADDR)
        self.adc2 = AdcAds1115(log, WqmHat.I2C_ADC2_ADDR)
        GPIO.setmode(GPIO.BOARD)
        GPIO.setup(7, GPIO.OUT)
        
        
        # try:
        #     self.bus = SMBus(1)
        # except ImportError:
        #     log.warning("smbus2 not available; cannot read Atlas Scientific EZO-EC probe.")
        #     return None
        # except Exception as e:
        #     log.warning(f"Atlas Scientific EZO-EC read failed: {e}")
        #     return None
            


if __name__ == "__main__":
    print("Running stand-alone")
    log = logging.getLogger('DWLogger')
    log.setLevel(logging.DEBUG)
    try:
        hat = WqmHat(log)
        hat.enable() 
        
        val = hat.readADC(0, AdcAds1115.CH_0_1)
        print(f'Adc value: {val}')

        val = hat.readADC(0, AdcAds1115.CH_0_3)
        print(f'Adc value: {val}')

        val = hat.readADC(0, AdcAds1115.CH_1_3)
        print(f'Adc value: {val}')

        val = hat.readADC(0, AdcAds1115.CH_2_3)
        print(f'Adc value: {val}')

        val = hat.readADC(0, AdcAds1115.CH_0)
        print(f'Adc value: {val}')

        val = hat.readADC(0, AdcAds1115.CH_1)
        print(f'Adc value: {val}')
        
        val = hat.readADC(0, AdcAds1115.CH_2)
        print(f'Adc value: {val}')

        val = hat.readADC(0, AdcAds1115.CH_3)
        print(f'Adc value: {val}')
        
        hat.disable()
        
    except Exception as e:
        log.warning(f"Exception: {e}")
            
    
    
    # adc = AdcAds1115(WqmHat.I2C_ADC1_ADDR)
    #
    # adc.startConversion(adc.CH_0_1, adc.FSR2_048)
    # hat.captureConductivity(0.0)
    # log = initlog()
    # getConfig()
    # main()