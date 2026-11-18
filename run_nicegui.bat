@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo [Setup required] Run scripts\setup_env.bat first.
    exit /b 1
)
REM main.py validates the configured port without stopping another process.
".venv\Scripts\python.exe" main.py
exit /b %errorlevel%
