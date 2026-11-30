@echo off
title GlobalDub AI — Starting Servers...
color 0b

echo =====================================================================
echo                GLOBALDUB AI — MULTILINGUAL DUBBING
echo =====================================================================
echo.
echo [1/4] Checking environment dependencies...

where python >nul 2>&1
if %ERRORLEVEL% neq 0 (
    echo [ERROR] Python is not installed or not in PATH!
    echo Please install Python 3.10+ from python.org and add to PATH.
    pause
    exit /b 1
)

where npm >nul 2>&1
if %ERRORLEVEL% neq 0 (
    echo [ERROR] Node.js / npm is not installed or not in PATH!
    echo Please install Node.js 18+ from nodejs.org and add to PATH.
    pause
    exit /b 1
)

echo [OK] Python and Node.js detected.
echo.

echo Freeing ports 8000 and 3000 from any conflicting processes...
powershell -Command "Get-NetTCPConnection -LocalPort 8000, 3000 -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }"
timeout /t 1 /nobreak >nul
echo [OK] Ports 8000 and 3000 are clean.
echo.

echo [2/4] Starting FastAPI Backend on http://127.0.0.1:8000 ...
start "GlobalDub AI - Backend (Port 8000)" cmd /c "python -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000"

:: Wait 3 seconds for backend to initialize
timeout /t 3 /nobreak >nul

echo [3/4] Starting Next.js Frontend on http://localhost:3000 ...
start "GlobalDub AI - Frontend (Port 3000)" cmd /c "npm --prefix frontend run dev"

:: Wait 4 seconds for frontend to start
timeout /t 4 /nobreak >nul

echo [4/4] Opening browser at http://localhost:3000 ...
start http://localhost:3000

echo.
echo =====================================================================
echo              GLOBALDUB AI IS NOW RUNNING SUCCESSFULLY!
echo =====================================================================
echo  - Frontend Web App : http://localhost:3000
echo  - Backend API Docs : http://127.0.0.1:8000/docs
echo.
echo  Keep the server windows open while using the app.
echo  To shut down, close the server windows or run stop.bat.
echo =====================================================================
echo.
pause
