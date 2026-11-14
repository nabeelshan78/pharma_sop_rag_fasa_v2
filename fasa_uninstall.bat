@echo off
setlocal enabledelayedexpansion

REM Ensure we are in the correct directory even if run as Administrator
cd /d "%~dp0"

echo.
echo  ========================================================
echo       FASA UNINSTALLER
echo  ========================================================
echo.
echo  This will remove FASA from your system.
echo.

REM ── Data Retention Prompt ──
set "KEEP_DATA=N"
echo  Would you like to KEEP your data?
echo    (SOPs, database, user accounts, audit logs)
echo.
set /p KEEP_DATA="  Keep data? (Y/N): "
echo.

echo  You are about to:
echo    - Stop and remove all FASA Docker containers
echo    - Remove the Qdrant vector database volume
echo    - Remove Docker images built for FASA
if /i "!KEEP_DATA!" neq "Y" (
    echo    - DELETE the SQLite database (users, config, audit logs)
    echo    - DELETE all uploaded SOP files
    echo    - DELETE all processed and debug data
)
echo    - Remove build artifacts (node_modules, venv, __pycache__)
echo.

set /p CONFIRM="  Type UNINSTALL to confirm: "
if /i "%CONFIRM%" neq "UNINSTALL" (
    echo.
    echo  Aborted. No changes were made.
    echo.
    pause
    goto :EOF
)

echo.
echo  Starting uninstallation...
echo.

REM ── Step 1: Stop Containers + Remove Volumes + Remove Images ──
echo  [1/6] Stopping containers, removing volumes, and deleting images...
docker compose down -v --rmi all
docker system prune -f >nul 2>&1
echo    Done.

REM ── Step 2: Skip (Handled above) ──
echo  [2/6] Docker cleanup complete.
echo    Done.
timeout /t 3 /nobreak >nul

REM ── Step 3: Application Data ──
if /i "%KEEP_DATA%" neq "Y" (
    echo  [3/6] Removing application data...
    if exist "data" (
        attrib -r -h -s "data\*.*" /s /d >nul 2>&1
        rmdir /s /q "data"
        if exist "data" (
            echo    WARNING: "data" could not be fully removed.
            echo    It's likely locked by Docker, an open DB viewer,
            echo    OneDrive/antivirus, or needs Admin rights.
            echo    Close those and delete it manually, or re-run this script.
        ) else (
            echo    Done.
        )
    ) else (
        echo    Done. ^(no data folder found^)
    )
) else (
    echo  [3/6] Skipping data removal ^(keeping SOPs, database, and audit logs^).
)

REM ── Step 4: Frontend Build Artifacts ──
echo  [4/6] Removing frontend build artifacts...
if exist "frontend\node_modules" rmdir /s /q "frontend\node_modules"
echo    Done.

REM ── Step 5: Backend Build Artifacts ──
echo  [5/6] Removing backend build artifacts...
if exist "backend\venv" rmdir /s /q "backend\venv"
for /d /r "backend" %%d in (__pycache__) do (
    if exist "%%d" rmdir /s /q "%%d"
)
echo    Done.

REM ── Step 6: OCR Artifacts ──
echo  [6/6] Cleaning OCR artifacts...
if exist "backend\OCR\extracted_texts" rmdir /s /q "backend\OCR\extracted_texts"
if exist "backend\OCR\extracted_images" rmdir /s /q "backend\OCR\extracted_images"
if exist "backend\OCR\cropped_pages" rmdir /s /q "backend\OCR\cropped_pages"
echo    Done.

echo.
echo  ========================================================
echo   FASA has been uninstalled.
echo  ========================================================
echo.
if /i "!KEEP_DATA!" == "Y" (
    echo  Your data was preserved in the data\ folder.
    echo  To reinstall, run: fasa_start.bat
    echo.
)
echo  NOTE: Ollama AI models were NOT removed.
echo  To remove them manually, run:
echo    ollama rm llama3.1:8b
echo    ollama rm nomic-embed-text-v2-moe
echo.
pause