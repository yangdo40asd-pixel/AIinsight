@echo off
setlocal
cd /d "%~dp0.."
python --version >nul 2>&1
if errorlevel 1 (
    echo Python 3.11 or later is required.
    exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv
    if errorlevel 1 exit /b 1
)
".venv\Scripts\python.exe" -X utf8 -m pip install -r requirements.txt
if errorlevel 1 exit /b 1
if not exist ".env" if exist ".env.example" copy ".env.example" ".env" >nul
echo Setup complete. Edit .env and run run_nicegui.bat.
exit /b 0
