@echo off
chcp 65001 > nul
cd /d "%~dp0"
title 테마주 인사이트 - NiceGUI + FastAPI + Groq
echo ======================================================================
echo   테마주 인사이트 [Theme Insight] - Python / NiceGUI / FastAPI 실행기
echo ======================================================================
echo.

REM 1. Python 설치 확인
python --version > nul 2>&1
if errorlevel 1 goto :NO_PYTHON

REM 2. 가상환경[.venv] 생성 및 활성화
if exist ".venv\Scripts\python.exe" goto :ACTIVATE_VENV
echo [1/3] Python 가상환경[.venv]을 생성하고 있습니다...
python -m venv .venv
if errorlevel 1 goto :VENV_FAIL

:ACTIVATE_VENV
call ".venv\Scripts\activate.bat"

REM 3. 필수 패키지 확인 및 설치
echo [2/3] 필수 패키지[NiceGUI, FastAPI, Groq, OpenPyXL 등]를 확인 중입니다...
python -m pip install -q -r requirements.txt
if errorlevel 1 goto :PIP_FAIL

REM 4. .env 파일 확인
if not exist ".env" if exist ".env.example" copy /y ".env.example" ".env" > nul

REM 5. 기존 8080 포트 중복 실행 프로세스 정리
for /f "tokens=5" %%a in ('netstat -aon ^| findstr ":8080 " ^| findstr "LISTENING"') do (
    echo [안내] 기존 8080 포트에서 실행 중인 서버[PID: %%a]를 종료하고 새로 시작합니다...
    taskkill /F /PID %%a > nul 2>&1
)

REM 6. NiceGUI + FastAPI 통합 서버 실행
echo.
echo [3/3] 테마주 인사이트 서버를 시작합니다 [http://localhost:8080]...
echo 종료하려면 이 창에서 Ctrl + C 를 누르세요.
echo.
python main.py
pause
exit /b 0

:NO_PYTHON
echo [오류] Python이 설치되어 있지 않거나 PATH에 등록되지 않았습니다.
echo Python 3.10 이상을 설치한 후 다시 실행해 주세요.
pause
exit /b 1

:VENV_FAIL
echo [오류] 가상환경[.venv] 생성에 실패했습니다.
pause
exit /b 1

:PIP_FAIL
echo [오류] 필수 패키지 설치 중 문제가 발생했습니다.
pause
exit /b 1
