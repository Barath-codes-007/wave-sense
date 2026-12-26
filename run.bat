@echo off
setlocal enabledelayedexpansion
title WAVE SENSE Launcher
cd /d "%~dp0"

echo ==================================================
echo   WAVE SENSE — Wi-Fi Movement Sensing System
echo ==================================================

REM 1. Activate local virtual environment if present
if exist ".venv\Scripts\activate.bat" (
    echo [INFO] Activating .venv...
    call ".venv\Scripts\activate.bat"
) else if exist "venv\Scripts\activate.bat" (
    echo [INFO] Activating venv...
    call "venv\Scripts\activate.bat"
)

REM 2. Locate Python
where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python was not found in PATH.
    echo Install Python 3.10+ from https://www.python.org/ and check "Add Python to PATH".
    pause
    exit /b 1
)

REM 3. Check lightweight runtime dependency (psutil)
python -c "import psutil, tkinter, winsound, sqlite3" >nul 2>nul
if errorlevel 1 (
    echo [INFO] Installing lightweight dependencies from requirements.txt...
    python -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [WARN] Dependency installation failed. Attempting launch with stdlib fallback...
    )
)

REM 4. Launch WAVE SENSE dashboard
echo [INFO] Launching WAVE SENSE dashboard...
python "%~dp0main.py"
set "EXIT_CODE=%ERRORLEVEL%"

if not "%EXIT_CODE%"=="0" (
    echo.
    echo [ERROR] WAVE SENSE exited with code %EXIT_CODE%.
    pause
)
exit /b %EXIT_CODE%
