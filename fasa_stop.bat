@echo off
echo.
echo  ========================================================
echo   FASA - Graceful Shutdown
echo  ========================================================
echo.
echo  Stopping all FASA containers...
echo.

docker compose down

echo.
echo  ========================================================
echo   FASA has been shut down.
echo   All data (SOPs, database, audit logs) is preserved.
echo  ========================================================
echo.
echo  To restart, run: fasa_start.bat
echo.
pause
