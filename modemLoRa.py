import time
#from smbus2 import SMBus
#from smbus2 import i2c_msg
import logging
#import RPi.GPIO as GPIO
import struct
import serial
import ctypes



class ModemLoRa:
    """
    This module handles communications to a AT-based LoRA modem attached to
    the indicated serial port.
    The target module for this driver is the SX1278 
    """
    
    AT_MODE              = "+++\r\n"
    AT_MODE_LEN          = 5
    AT_COM_MODE_0        = "AT+MODE0\r\n"
    AT_COM_MODE_0_LEN    = 10
    AT_LEVEL_1           = "AT+LEVEL1\r\n"
    AT_LEVEL_1_LEN       = 11
    AT_LEVEL_4           = "AT+LEVEL4\r\n"
    AT_LEVEL_4_LEN       = 11
    AT_RESET             = "AT+RESET\r\n"
    AT_RESET_LEN         = 10
    AT_SLEEP             = "AT+SLEEP\r\n"
    AT_SLEEP_LEN         = 10
    AT_CHANNEL905MHZ     = "AT+CHANNEL6e\r\n"
    AT_CHANNEL905MHZ_LEN = 14
    AT_HELP              = "AT+HELP\r\n"
    AT_HELP_LEN          = 9
 
 
# static int _send_at_command(drv_comm_ctx_t* ctx, const char* cmd, size_t len) {
# static int _send_at_command_w_resp(drv_comm_ctx_t* ctx, const char* cmd, size_t len, uint8_t* buf_out, size_t *buflen_inout) {
# static int _comm_send_internal(drv_comm_ctx_t* ctx, const char* data_in, size_t* datalen_in) {
# static int _comm_receive_internal(drv_comm_ctx_t* ctx, char* data_out, size_t* datalen_inout) {
# static int _comm_send_receive_internal(drv_comm_ctx_t* ctx, char* data_inout, size_t* datalen_inout, const size_t buflen_in) {
# static void _set_at_mode(drv_comm_ctx_t* ctx) {
# static void _clear_at_mode(drv_comm_ctx_t* ctx) {
#
# static int _comm_init(drv_comm_ctx_t* ctx) {
# static drv_comm_status_t _comm_status(drv_comm_ctx_t* ctx)  {
# static int _comm_connect(drv_comm_ctx_t* ctx) {
# static int _comm_disconnect(drv_comm_ctx_t* ctx) {
# static int _comm_powerup(drv_comm_ctx_t* ctx) {
# static int _comm_powerdown(drv_comm_ctx_t* ctx) {
# static int _comm_send(drv_comm_ctx_t* ctx, uint8_t* data_in, size_t* datalen_in) {
# static int _comm_receive(drv_comm_ctx_t* ctx, uint8_t* data_out, size_t* buflen_inout) {
# static int _comm_ntp(drv_comm_ctx_t* ctx) {

    
    
    def open(self):
        self.com = serial.Serial(self.port, baudrate=9600, timeout=3.0)
        
    def atMode(self):
        self.com.write(b'+++\r\n')
        time.sleep(2)
        res = self.com.read_all()
        print(res)
        
        if res.decode('utf-8').startswith('Entry AT'):
            # We are in AT mode, so ready to go
            self.at_mode=True
            return True
        elif res.decode('utf-8').startswith('Exit AT'):
            # We were already in AT mode, and we exited
            self.at_mode=False
            return False
            
        # We tried twice, something else is wrong 
        raise Exception('No communication with modem detected')
        

    def configure(self):
        pass
    
    def ntp(self):
        self.pkt_handler()
    
    def __init__(self, port):
        # Let's try to just import the pkt_handler library
        self.port = port
        
        self.pkt_handler = ctypes.CDLL('./pkt_handler.so')
        
        
        
        self.at_mode = False
        
        


if __name__ == "__main__":
    print('Running stand-alone')
    modem = ModemLoRa('/dev/ttyUSB0')
    modem.open()
    modem.atMode()
    
        
    