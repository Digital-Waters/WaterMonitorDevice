import os
import csv
import re
import json
from json.decoder import JSONDecodeError
import requests
# This module will listen on a fifo for filtered meshtastic packets
# When one arrives it will be parsed and the authkeys.csv file will
# be cheked to see if there's a api token matching the device id
# of the incoming message.
# If there is it will be sent up to the DW backend
# If not then I'll just quietly drop it.

#TODO: This needs to come from config somewhere
server_url = 'https://data.digitalwaters.org/api/v1/captures'
timeout_sec = 15


def doPost(url, api_key, data):
    session = requests.Session()
    headers = {'Content-Type': 'application/json', 'x-api-key': api_key}
    response = session.post(
        url, data=json.dumps(data), headers=headers, timeout=timeout_sec
    )
    if response.status_code in (200, 201):
        print(f"Successfully uploaded capture to API ({response.status_code})")
        return True

    print(f"Upload failed: {response.status_code} - {response.reason}")
    print(f"Response Text: {response.text}")
    print(f"Response Headers: {response.headers}")
    return False
    
    
if __name__ == '__main__':
    print ('Running stand-alone')
    
    path='tmp_fifo'
    # open the pipe
    try:
        #fifo = os.open(path, os.O_RDONLY | os.O_)
        
        with open(path, 'rt') as fifo:
            print('fifo opened')
            for data in fifo:
                # listen in on the pipe for new messages
                #data = fifo.read(1024)
                print(f'Reader received: {data}')
            
                # grab the payload section of the partially parsed message:
                m = re.search(r'\'payload\': b[\'"]([^\']*)[\'"]', data)
                
                if m is None:
                    continue
                
                print(m[1])
                
                try:
                    # we should have a json object
                    data_pkt = json.loads(m[1])
                    
                    # Now get the device ID:
                    device_id = data_pkt['deviceCode'] if 'deviceCode' in data else None
                    
                    auth_found = False;
                    # now see if there's a matching device id in the database:
                    with open('authkeys.csv', newline='') as csvfile:
                        keysreader = csv.DictReader(csvfile)
                        for row in keysreader:
                            if row['deviceid'] == device_id:
                                api_key = row['apitoken']
                                print(f'Found api token: {api_key}')
                                
                                # Now we can send the data up to the server:
                                resp = doPost(server_url, api_key, data_pkt)
                                auth_found = True
                                break
                    
                    
                    if auth_found == False:
                        print(f'No API key available for {device_id}')
                    
                        
                except JSONDecodeError as jde:
                    print(f'Non JSON packet received: {m}')
                    print(jde)
                    
        
    except Exception as e:
        print(e)
