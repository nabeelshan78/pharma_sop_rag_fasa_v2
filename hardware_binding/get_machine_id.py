import subprocess
import sys
import re

def ensure_pyarmor():
    try:
        # Check if pyarmor is installed
        subprocess.check_output([sys.executable, "-m", "pyarmor", "--version"])
    except:
        print("[*] Installing required hardware diagnostic tools... (This will only take a moment)")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "pyarmor==9.2.5", "--quiet"])
        print("[*] Tools installed successfully.\n")

def get_native_hardware_ids():
    ensure_pyarmor()
    try:
        # Run pyarmor hdinfo to get the EXACT hardware bindings it uses natively
        output = subprocess.check_output([sys.executable, "-m", "pyarmor.cli.hdinfo"]).decode()
        
        mac = re.search(r"Default Mac address:\s*'([^']+)'", output)
        disk = re.search(r"Default Harddisk Serial Number:\s*'([^']+)'", output)
        
        return {
            "mac": mac.group(1).upper() if mac else "UNKNOWN",
            "disk": disk.group(1) if disk else "UNKNOWN",
            "raw": output
        }
    except Exception as e:
        return {"error": str(e)}

def main():
    print("==================================================")
    print("        FASA Hardware ID Generator")
    print("==================================================")
    print("Analyzing your system hardware natively...\n")
    
    hw_info = get_native_hardware_ids()
    
    if "error" in hw_info:
        print(f"[CRITICAL ERROR] Failed to detect hardware: {hw_info['error']}")
        print("Please contact support.")
    else:
        print("Please copy the MAC Address and Disk Serial below and send it to your software provider.")
        print("This will mathematically lock your encrypted software to this exact PC.\n")
        
        print(f"--> MACHINE ID (MAC): {hw_info['mac']} <--")
        print(f"--> MACHINE ID (DISK): {hw_info['disk']} <--\n")
        
    print("==================================================")
    input("Press Enter to exit...")

if __name__ == "__main__":
    main()
