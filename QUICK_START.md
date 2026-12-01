# FASA Source Code - Owner's Quick Start Guide

Welcome to the FASA source code repository! As the owner of this software, you have two different ways to interact with this project:
1. **Actual Readable Source Code Mode**: Running the raw source code to test or make changes.
2. **Encrypted Unreadable Code Mode**: Automatically generating highly encrypted unreadable "Black Box" files.

---

## 1. Prerequisites (Do this once)
Before doing anything, you must install the following software on your machine:

1. **Docker Desktop for Windows:** 
   - Download and install from [docker.com](https://www.docker.com/products/docker-desktop/).
   - Ensure it is running in your system tray before proceeding.
   - **Crucial Setup Step:** Building the AI environment requires significant memory. To prevent crashes, you must increase Docker's memory limit:
     1. Open your Windows File Explorer and go to your User folder (e.g., `C:\Users\YourName`) OR (Press Win + R on your keyboard. Type "%userprofile%" into the box. Press Enter. This instantly opens your specific User folder (C:\Users\YourName), where you can immediately paste the .wslconfig file).
     2. Copy the `.wslconfig` file provided in this FASA folder and paste it directly into your User folder.
     3. Restart your computer OR (quit docker by Right-clicking the Docker Desktop icon in your system tray and select Quit Docker Desktop. Open PowerShell or Command Prompt. Type "wsl --shutdown" and press Enter. Relaunch Docker Desktop).
2. **Ollama (for local AI models):**
   - Download and install from [ollama.com](https://ollama.com/download).
   - Open your terminal (Command Prompt) and run the following two commands to download the required AI models:
     ```powershell
     ollama pull llama3.1:8b
     ollama pull nomic-embed-text-v2-moe
     ```
3. **Install Python (3.11+):**
   - Download from [python.org](https://www.python.org/downloads/).
   - Action: Verify by running `python --version` in your terminal.
4. **Install Node.js (v18+):**
   - Download from [nodejs.org](https://nodejs.org/dist/v22.22.0/node-v22.22.0-x64.msi).
   - Action: Verify by running `node -v` and `npm -v` in your terminal.

> [!NOTE]
> Python and Node.js are **ONLY** required if you want to convert the Actual Readable Source Code into Encrypted Unreadable Code using the packaging script. You do not need them if you only want to run the readable source code.

---

## 2. Actual Readable Source Code Mode (Testing the Source Code)
If you want to test the software or make changes to the code, use the actual readable source code setup:

Starting FASA is fully automated.
1. Open this project folder.
2. Double-click the **`fasa_start.bat`** file.
3. A terminal window will open, verifying your models, setting up network routing, and booting up the Docker containers using your **raw, unencrypted source code**.
4. **Wait patiently.** The script will automatically pause and check the backend health. Once it says `[OK] Backend is healthy!`, and Network URL appears, the system is ready.

---

## 3. Accessing FASA
Once the `fasa_start.bat` script finishes, it will print two URLs in the terminal.

### From the Host PC (The machine running Docker):
Open your web browser and go to:
- **`http://localhost:3000`**

### From Other PCs or Mobile Phones (On the same WiFi/Network):
The terminal will display your exact "Network Access" IP address. It will look something like this:
- **`http://192.168.1.50:3000`** *(Your actual IP will be printed in the terminal).*

Simply type that exact URL into the browser of any phone or laptop connected to the same network.

---

## 4. Encrypted Unreadable Code Mode (Generating the Secure Delivery)
You use the automated packaging pipeline. This script will encrypt the Python backend and React frontend into unreadable formats.

**How to create the Secure Delivery:**
1. Open your terminal in this project folder.
2. Run the packaging script:
   ```powershell
   python build_secure_delivery.py
   ```
3. **What happens:** The script automatically scrambles your IP/Source Code, copies the necessary configuration files, and spits out a lightweight file named **`FASA_Secure_Delivery_Lightweight.zip`**.
4. **The Result:** When you extract that zip file and click `fasa_start.bat`, your computer will flawlessly build the system using the encrypted files. No one will never see the raw code!

---

## 5. Stopping the System
When you are done using FASA and want to free up your computer's resources:
1. Open the project folder.
2. Double-click the **`fasa_stop.bat`** file.
3. This safely powers down the system without deleting any of your data or ingested documents.

---

## 6. Viewing System Logs
If you need to see what the system is doing behind the scenes (e.g., if an ingestion is taking a long time or you want to check for errors):

1. Open a terminal (Command Prompt or PowerShell).
2. Run the following command to watch the live backend logs:
   ```powershell
   docker logs fasa_backend -f
   ```
3. Press `Ctrl + C` in the terminal when you are done viewing the logs.

---

## 7. System Teardown & Reset
If you want to completely erase the FASA Docker images, containers, and database from your computer to start fresh:
1. Double-click **`fasa_uninstall.bat`**.
2. Follow the prompt to decide if you want to keep your uploaded SOPs or delete everything.

---

## 8. Changing the Logo
FASA shows its logo in the sidebar, on the login page, on the Chat start screen and as the browser tab icon. To use your own logo:

- **Readable Source Code Mode:** replace `frontend\public\branding\logo.svg` with your SVG file (same name), **or** copy a PNG image to `frontend\public\branding\logo.png` (a `logo.png` is used instead of `logo.svg` when present).
- **Encrypted Secure Delivery package:** do the same in `frontend\dist\branding\` (the package contains only the built interface).

Any size or shape works (the image is scaled to fit without distortion; a square image looks best). Then restart FASA with **`fasa_stop.bat`** and **`fasa_start.bat`** (the start script rebuilds the interface). The browser tab icon always uses `logo.svg`.
