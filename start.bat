@echo off
REM Compatibility entry point. Installation is a separate, explicit step.
call "%~dp0run_nicegui.bat" %*
exit /b %errorlevel%
