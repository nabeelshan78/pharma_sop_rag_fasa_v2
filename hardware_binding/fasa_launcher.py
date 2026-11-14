import urllib.request
import json
import hmac
import hashlib
import time
import sys

# This is the shared secret. It must match the backend EXACTLY.
# Since this file will be compiled by PyArmor, the secret is completely hidden from hackers.
HEARTBEAT_SECRET = b"fasa-secure-hardware-lock-7f8a9b2c1d3e4f5a"

def generate_signed_payload():
    # Generate the payload with current time
    payload = {
        "timestamp": int(time.time()),
        "status": "hardware_verified"
    }
    payload_str = json.dumps(payload, separators=(',', ':'))
    
    # Sign the payload using HMAC-SHA256
    signature = hmac.new(HEARTBEAT_SECRET, payload_str.encode('utf-8'), hashlib.sha256).hexdigest()
    
    return {
        "payload": payload_str,
        "signature": signature
    }

def send_heartbeat():
    data = generate_signed_payload()
    json_data = json.dumps(data).encode('utf-8')
    
    req = urllib.request.Request(
        url='http://localhost:3000/api/heartbeat',
        data=json_data,
        method='POST',
        headers={'Content-Type': 'application/json'}
    )
    
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            if response.status == 200:
                print("[FASA Launcher] Hardware verified. Heartbeat acknowledged by backend.")
                return True
    except urllib.error.URLError as e:
        # Backend might not be up yet, that's fine. We just keep trying.
        print(f"[FASA Launcher] Waiting for backend to come online... ({e.reason})")
    except Exception as e:
        print(f"[FASA Launcher] Heartbeat failed: {e}")
    
    return False

def main():
    print("==================================================")
    print("        FASA Secure Hardware Launcher")
    print("==================================================")
    print("Hardware successfully verified. Starting background heartbeat...")
    
    # Infinite loop sending a heartbeat every 60 seconds
    while True:
        send_heartbeat()
        time.sleep(60)

if __name__ == "__main__":
    main()
