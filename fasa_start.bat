@echo off
setlocal enabledelayedexpansion

echo.
echo  ========================================================
echo       FASA - Fast AI SOP Assistant
echo       Deployment Engine v1.0
echo  ========================================================
echo.

REM ================================================================
REM  PRE-FLIGHT CHECKS
REM ================================================================

echo  [1/3] Checking Docker...
docker info >nul 2>&1
if %errorlevel% neq 0 (
    echo.
    echo    [FAIL] Docker Desktop is not running.
    echo    Please start Docker Desktop and try again.
    echo.
    pause
    goto :EOF
)
echo    [OK] Docker is running.

echo  [2/3] Checking Ollama...
curl -sf http://localhost:11434/api/tags >nul 2>&1
if %errorlevel% neq 0 (
    echo    [WARN] Ollama is not responding on port 11434.
    echo    The AI engine will not be available until Ollama is started.
    echo.
    set /p CONTINUE_OL="    Continue anyway? (Y/N): "
    if /i "!CONTINUE_OL!" neq "Y" (
        echo    Aborted.
        goto :EOF
    )
) else (
    echo    [OK] Ollama is running.

    REM Check for OLLAMA_HOST binding
    if not defined OLLAMA_HOST (
        echo    [WARN] OLLAMA_HOST is not set. Docker containers may not reach Ollama.
        echo           To fix, run:  setx OLLAMA_HOST "0.0.0.0"
        echo           Then restart Ollama.
    ) else (
        if "!OLLAMA_HOST!" neq "0.0.0.0" (
            echo    [WARN] OLLAMA_HOST is set to "!OLLAMA_HOST!" instead of "0.0.0.0".
            echo           Docker containers may not reach Ollama.
        )
    )

    REM Check for required models
    ollama list 2>nul | findstr /i "llama3.1:8b" >nul 2>&1
    if !errorlevel! neq 0 (
        echo    [INFO] Default chat model 'llama3.1:8b' not found.
        echo           If you changed the active model in System Config, ignore this.
        echo           Otherwise run:  ollama pull llama3.1:8b
        echo           The UI will show 'Neural Engine OFFLINE' if no valid model is available.
    )
    ollama list 2>nul | findstr /i "nomic-embed-text" >nul 2>&1
    if !errorlevel! neq 0 (
        echo    [WARN] Model 'nomic-embed-text-v2-moe' not found.
        echo           Run:  ollama pull nomic-embed-text-v2-moe
    )
)

REM ── Detect LAN IP (Bypassed to prevent Antivirus freezes) ──
echo  [3/3] Detecting network (Bypassed)...
set "HOST_IP=YOUR_LAN_IP"
echo    [OK] Host IP skipped.

REM ── Ensure data directory exists ──
if not exist "data" mkdir data
if not exist "data\raw_sops" mkdir data\raw_sops

echo.
echo  ========================================================
echo   Starting FASA Services...
echo  ========================================================
echo.

echo  [4/4] Starting Hardware DRM Security Layer...
if exist "fasa_launcher.py" (
    start /B python fasa_launcher.py >nul 2>&1
) else (
    echo    [INFO] fasa_launcher.py not found. Assuming Developer Mode - No DRM.
)

docker compose up --build -d

if %errorlevel% neq 0 (
    echo.
    echo    [FAIL] Docker Compose failed to start.
    echo    Check the output above for errors.
    echo.
    pause
    goto :EOF
)

echo.
echo  Waiting for backend to initialize...
echo  (First boot may take several minutes while models are downloaded)
echo  [TIP]: If it takes suspiciously long (e.g., stuck on downloading),
echo         close this, run fasa_stop.bat, and start again to resume the download!
echo.

set RETRIES=0

:HEALTHLOOP
timeout /t 20 /nobreak >nul

REM Check if the container is still running (avoid waiting forever on a crash)
docker inspect -f "{{.State.Running}}" fasa_backend 2>nul | findstr /i "true" >nul 2>&1
if %errorlevel% neq 0 (
    echo.
    echo    [FAIL] Backend container has stopped unexpectedly.
    echo    Check logs with:  docker logs fasa_backend
    echo.
    pause
    goto :EOF
)

curl -s http://localhost:3000/api/health > health.tmp 2>nul
if %errorlevel% neq 0 (
    set /a RETRIES+=1
    set /a ELAPSED=RETRIES*20
    echo    Waiting... !ELAPSED!s elapsed
    goto :HEALTHLOOP
)

findstr /C:"502 Bad Gateway" health.tmp >nul
if %errorlevel% equ 0 (
    set /a RETRIES+=1
    set /a ELAPSED=RETRIES*20
    echo    Waiting... !ELAPSED!s elapsed
    goto :HEALTHLOOP
)
del health.tmp 2>nul

echo    [OK] Backend has finished starting!

REM ── Super Admin emergency key: created once, at the first start of this installation ──
if exist "data\FASA_EMERGENCY_KEY.txt" (
    echo.
    echo  ========================================================
    echo   [IMPORTANT] Super Admin emergency key
    echo  ========================================================
    echo   This installation has its own emergency key for a locked
    echo   Super Admin account. It is shown only in this file:
    echo       !CD!\data\FASA_EMERGENCY_KEY.txt
    echo   Store the key in a safe place, then DELETE the file.
    echo  ========================================================
)

:SHOWURLS
echo.
echo  ========================================================
echo   FASA has started successfully!
echo  ========================================================
echo.
echo   Local Access:    http://localhost:3000
echo   Network Access:  http://%HOST_IP%:3000
echo.
echo   To access FASA from another PC on your WiFi:
echo       1. Open Command Prompt and type 'ipconfig'
echo       2. Look for your 'IPv4 Address' (e.g. 192.168.x.x)
echo       3. Go to http://YOUR_IPv4_ADDRESS:3000 on the other PC.
echo.
echo   Useful Commands:
echo     View logs:     docker logs fasa_backend -f
echo     Stop FASA:     fasa_stop.bat
echo     Uninstall:     fasa_uninstall.bat
echo.
echo   [INFO] To shut down the system cleanly and prevent background 
echo   processes from running, always use fasa_stop.bat.
echo.
echo  ========================================================
echo.
echo  Press any key to STOP FASA and close this window...
pause >nul

echo.
echo  Shutting down FASA...
docker compose down
echo  FASA has been shut down. All data has been preserved.
echo.