@echo off
title Video Auto Bot (CapCut & VN)
cd /d "%~dp0"

set "VENV_DIR=%~dp0venv"
set "VENV_PYTHON=%VENV_DIR%\Scripts\python.exe"

if not exist "%VENV_PYTHON%" (
    echo [ERROR] Virtual environment not found at "%VENV_DIR%".
    echo Make sure the "venv" folder was moved together with this file.
    pause
    exit /b 1
)

set "VIRTUAL_ENV=%VENV_DIR%"
set "PATH=%VENV_DIR%\Scripts;%PATH%"

echo Starting Video Auto Bot from "%~dp0"...
"%VENV_PYTHON%" "%~dp0video_auto_bot.py"

echo.
echo ==========================================
echo Done! Press any key to close this window.
pause >nul