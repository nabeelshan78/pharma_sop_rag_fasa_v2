import os
import subprocess
import shutil
import zipfile
import sys

# --- CONFIGURATION ---
OUTPUT_ZIP = "FASA_Secure_Delivery_Lightweight.zip"

def run_cmd(cmd, cwd=None):
    print(f"\n[RUNNING] {cmd}")
    result = subprocess.run(cmd, shell=True, cwd=cwd)
    if result.returncode != 0:
        print(f"\n[ERROR] Command failed: {cmd}")
        exit(1)

def main():
    root_dir = os.getcwd()
    print("========================================================")
    print("   FASA Secure Delivery Packaging Pipeline (Lightweight)")
    print("========================================================")

    # 0. Hardware Binding Configuration
    print("\n[0/4] Hardware Binding Configuration")
    print("Please enter the hardware identifiers for the target machine.")
    mac_address = input("  -> Enter MAC Address: ").strip()
    disk_serial = input("  -> Enter Disk Serial: ").strip()
    
    if not mac_address or not disk_serial:
        print("\n[CRITICAL ERROR] MAC Address and Disk Serial are absolutely required!")
        sys.exit(1)
        
    print("\n  [+] Generating hardware-locked launcher using PyArmor...")
    # In PyArmor 9, do NOT use 'mac:' or 'hdd:' prefixes, and DO NOT strip colons from MAC.
    # Pass exactly what PyArmor hdinfo natively expects.
    cmd_pyarmor = f"pyarmor gen -O dist_launcher -b \"{mac_address}\" -b \"{disk_serial}\" hardware_binding/fasa_launcher.py"
    run_cmd(cmd_pyarmor)
    
    if not os.path.exists("dist_launcher/fasa_launcher.py"):
        print("\n[CRITICAL ERROR] PyArmor failed to generate the hardware-locked launcher!")
        sys.exit(1)
        
    print("  [+] Hardware lock generated successfully.")

    # 1. Obfuscate Python Backend
    print("\n[1/4] Obfuscating Python Backend with PyArmor...")
    if os.path.exists("backend_secure"):
        shutil.rmtree("backend_secure")
    
    run_cmd("pyarmor gen -O backend_secure --platform windows.x86_64 --platform linux.x86_64 -r backend/src backend/main.py")
    
    # Copy requirements
    shutil.copy("backend/requirements.txt", "backend_secure/requirements.txt")
    
    # Dynamically inject the exact host Python version into the Secure Dockerfile 
    # to prevent PyArmor C-extension mismatches (e.g. Python 3.10 host vs 3.11 Docker)
    py_version = f"3.{sys.version_info.minor}"
    with open("backend/Dockerfile.secure", "r") as f:
        dockerfile_content = f.read()
    
    dockerfile_content = dockerfile_content.replace("FROM python:3.11-slim", f"FROM python:{py_version}-slim")
    
    with open("backend_secure/Dockerfile", "w") as f:
        f.write(dockerfile_content)
        
    print(f"      [INFO] Secure Docker image set to python:{py_version}-slim to match host PyArmor compiler.")
    print("      PyArmor obfuscation complete.")

    # 2. Build Frontend
    print("\n[2/4] Building React Frontend...")
    run_cmd("npm install", cwd="frontend")
    run_cmd("npm run build", cwd="frontend")
    
    # Create frontend_secure holding folder
    if os.path.exists("frontend_secure"):
        shutil.rmtree("frontend_secure")
    os.makedirs("frontend_secure")
    
    # Move/Copy frontend artifacts into frontend_secure
    shutil.copytree("frontend/dist", "frontend_secure/dist")
    shutil.copy("frontend/nginx.conf", "frontend_secure/nginx.conf")
    shutil.copy("frontend/Dockerfile.secure", "frontend_secure/Dockerfile")
    print("      Frontend build complete.")

    # 3. Create the Delivery ZIP
    print(f"\n[3/4] Creating final lightweight secure delivery ZIP file: {OUTPUT_ZIP}...")
    with zipfile.ZipFile(OUTPUT_ZIP, 'w', zipfile.ZIP_DEFLATED) as zipf:
        
        # Add core scripts and files
        zipf.write("docker-compose.secure.yml", arcname="docker-compose.yml")
        zipf.write("fasa_start.bat", arcname="fasa_start.bat")
        zipf.write("fasa_stop.bat", arcname="fasa_stop.bat")
        zipf.write("fasa_uninstall.bat", arcname="fasa_uninstall.bat")
        zipf.write("QUICK_START.md", arcname="QUICK_START.md")
        zipf.write(".wslconfig", arcname=".wslconfig")
        zipf.write(".dockerignore", arcname=".dockerignore")
        zipf.write(".env", arcname=".env")
        
        # Add the hardware-locked launcher AND its PyArmor runtime dependencies
        if os.path.exists("dist_launcher/fasa_launcher.py"):
            for root, _, files in os.walk("dist_launcher"):
                for file in files:
                    file_path = os.path.join(root, file)
                    arcname = os.path.relpath(file_path, "dist_launcher")
                    zipf.write(file_path, arcname=arcname)
        else:
            print("\n[CRITICAL ERROR] The encrypted fasa_launcher.py was not found!")
            print("PyArmor failed to bind the hardware. Aborting build to prevent leaking raw source code...")
            sys.exit(1)
        
        # Walk and zip the perfectly clean backend_secure folder (renamed to backend in ZIP)
        for root, _, files in os.walk("backend_secure"):
            for file in files:
                file_path = os.path.join(root, file)
                # Rename backend_secure to backend in the zip archive
                arcname = os.path.relpath(file_path, ".").replace("backend_secure", "backend", 1)
                zipf.write(file_path, arcname=arcname)
                
        # Walk and zip the perfectly clean frontend_secure folder (renamed to frontend in ZIP)
        for root, _, files in os.walk("frontend_secure"):
            for file in files:
                file_path = os.path.join(root, file)
                # Rename frontend_secure to frontend in the zip archive
                arcname = os.path.relpath(file_path, ".").replace("frontend_secure", "frontend", 1)
                zipf.write(file_path, arcname=arcname)
        


    # 4. Cleanup local temp folders
    print("\n[4/4] Cleaning up local temporary folders...")
    shutil.rmtree("backend_secure", ignore_errors=True)
    shutil.rmtree("frontend_secure", ignore_errors=True)
    shutil.rmtree("dist_launcher", ignore_errors=True)

    print("\n========================================================")
    print(f"✅ SUCCESS! Lightweight Secure Delivery Package ready: {OUTPUT_ZIP}")
    print("========================================================")

if __name__ == "__main__":
    main()
