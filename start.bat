@echo off
cd /d "%~dp0"
title Theme Insight Local Launcher

echo ========================================================
echo   Theme Insight local launcher
echo ========================================================
echo.

where node > nul 2>&1
if errorlevel 1 goto :NO_NODE
where npm > nul 2>&1
if errorlevel 1 goto :NO_NPM

if not exist ".env" if exist ".env.example" (
    copy /y ".env.example" ".env" > nul
    echo [INFO] Created .env from .env.example. Set GROQ_API_KEY for live AI responses.
)

if exist "node_modules" goto :START_APP
echo [INFO] Installing dependencies. This may take a few minutes on the first run.
call npm install
if errorlevel 1 goto :INSTALL_FAILED

:START_APP
set "PORT=8080"
echo [INFO] Clearing the previous listener on port 8080.
for /f "tokens=5" %%P in ('netstat -ano ^| findstr ":8080 " ^| findstr "LISTENING"') do taskkill /F /PID %%P > nul 2>&1
timeout /t 1 /nobreak > nul
echo [INFO] Starting the server at http://127.0.0.1:8080/
start "Theme Insight Server" cmd /k "npm run dev"
for /l %%i in (1,1,30) do (
    curl --silent --fail "http://127.0.0.1:8080/api/health" > nul 2>&1
    if not errorlevel 1 goto :OPEN_APP
    timeout /t 1 /nobreak > nul
)
echo [ERROR] No server response on port 8080. Check the server window for errors.
echo Another application may be using port 8080.
pause
exit /b 1

:OPEN_APP
start "" "http://127.0.0.1:8080/"
exit /b 0

:NO_NODE
echo [ERROR] Node.js was not found. Install Node.js LTS and try again.
pause
exit /b 1

:NO_NPM
echo [ERROR] npm was not found. Check the Node.js installation.
pause
exit /b 1

:INSTALL_FAILED
echo [ERROR] npm install failed. Check the network and npm configuration.
pause
exit /b 1
