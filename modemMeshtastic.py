import subprocess
import os



class ModemMeshtastic:
    
    # SENDTO_CH = 'meshtastic --port {self.port} --ch-index {self.ch_idx} --sendtext "{msg}"'
    #
    # SENDTO_DEST = 'meshtastic --port {port} --dest 0x{dest} --sendtext "{msg}"'
    
    def verifyPort(self):
        return os.path.exists(self.port)
    
    def writeMessage(self):
        '''
        
        '''
        pass

    def writeMessageIdx(self, msg, idx=None):
        '''
        
        '''
        # TODO:
        # meshtastic has a limited message size. we should be okay with just 
        # temperature, but adding more probes means we quickly exceed the 
        # limit. This function needs to be smart enough to split the message
        # into several smaller packets and send them with a packet count. 
        # At some point we'll need the accumulator to respond to use as well
        # to verify that the packet was received
        
        if idx is not None:
            self.ch_idx = idx
        
        subprocess.run(['meshtastic', '--port', f'{self.port}', '--ch-index', f'{self.ch_idx}', '--sendtext',  f"{msg}"])
        pass
    
    def writeMessageDest(self, msg, dest=None):
        '''
        
        '''
        if dest is not None:
            self.dest_node = dest
        
        subprocess.run(['meshtastic', '--port', f'{self.port}', '--dest', f'{self.dest_node}', '--sendtext',  f"{msg}"])
        pass
    
    def setChannel(self, ch_idx):
        self.ch_idx = ch_idx
    
    def setDestNode(self, dest_node):
        self.dest_node = dest_node
        
    
    
    def __init__(self, port='/dev/ttyUSB0'):
        self.port = port
        self.dest_node = 0
        self.ch_idx = 0
    
    
    

if __name__ == "__main__":
    print('Running stand-alone')
    modem = ModemMeshtastic('/dev/ttyACM0')
    print(f'modem port exists:{modem.verifyPort()}')
    modem.writeMessageIdx("Hi, there", 1)
    modem.writeMessageDest("Hi, there", '0x526dce4c')
    
    