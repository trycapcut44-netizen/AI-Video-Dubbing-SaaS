@echo off
title GlobalDub AI — Stopping Servers...
color 0c

echo =====================================================================
echo                STOPPING GLOBALDUB AI SERVERS...
echo =====================================================================
echo.

powershell -Command "Get-NetTCPConnection -LocalPort 8000, 3000 -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }"

echo [OK] Ports 8000 and 3000 processes terminated.
echo All GlobalDub AI servers have been stopped.
echo.
pause
