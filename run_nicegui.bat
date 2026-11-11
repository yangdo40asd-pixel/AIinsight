@echo off
chcp 65001 > nul
title 테마주 인사이트 (NiceGUI + FastAPI + Groq)
echo ======================================================================
echo   📊 테마주 인사이트 (Theme Insight) — Python · NiceGUI · FastAPI 실행기
echo ======================================================================
echo.

REM 1. Python 설치 확인
python --version > nul 2>&1
if %errorlevel% neq 0 (
    echo [오류] Python이 설치되어 있지 않거나 PATH에 등록되지 않았습니다.
    echo Python 3.10 이상을 설치한 후 다시 실행해 주세요.
    pause
    exit /b 1
)

REM 2. 가상환경(.venv) 생성 및 활성화
if not exist ".venv" (
    echo [1/3] Python 가상환경(.venv)을 생성하고 있습니다...
    python -m venv .venv
)

call .venv\Scripts\activate.bat

REM 3. 필수 패키지 설치
echo [2/3] 필수 패키지(NiceGUI, FastAPI, Groq, OpenPyXL 등)를 확인 중입니다...
pip install --upgrade pip > nul 2>&1
pip install -r requirements.txt

REM 4. .env 파일 확인
if not exist ".env" (
    if exist ".env.example" (
        copy .env.example .env > nul
        echo [안내] .env.example 파일을 복사하여 기본 .env 파일을 생성했습니다.
    )
)

REM 5. NiceGUI + FastAPI 통합 서버 실행
echo.
echo [3/3] 테마주 인사이트 서버를 시작합니다 (http://localhost:8080)...
echo 종료하려면 이 창에서 Ctrl + C 를 누르세요.
echo.
python main.py
pause
