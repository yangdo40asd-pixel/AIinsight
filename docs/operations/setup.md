# 설치와 실행

기준: 2026-11-17. Python 3.11에서 자동 검사를 수행했고, 기존 프로젝트 가상환경은 Python 3.13입니다. 깨끗한 환경의 설치 검증과 실제 DB 연결은 별도 확인 대상입니다.

## Windows

1. Python을 설치하고 프로젝트 폴더에서 `scripts\setup_env.bat`을 한 번 실행합니다.
2. 생성된 `.env`에 필요한 설정을 입력합니다. 기존 `.env`는 덮어쓰지 않습니다.
3. `run_nicegui.bat` 또는 `start.bat`을 실행합니다. 실행할 때 패키지를 다시 설치하지 않습니다.
4. 기본 주소는 http://localhost:8080 입니다. 서버 창에서 Ctrl+C로 종료합니다.

## 터미널

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env  # 기존 .env가 없을 때만 수행
.venv\Scripts\python.exe main.py
```

Linux/macOS에서는 `.venv/bin/python`을 사용합니다. `.env`는 현재 터미널 위치와 상관없이 프로젝트 루트에서 읽고, 이미 설정한 프로세스 환경 변수를 덮어쓰지 않습니다.

## 설정과 오류 대응

| 설정 | 역할 |
|---|---|
| NICEGUI_PORT / PORT | 기본 8080, NICEGUI_PORT 우선. 1~65535 정수 |
| NICEGUI_HOST | 기본 0.0.0.0. 내 PC에서만 접속하려면 127.0.0.1 |
| NICEGUI_SHOW | true/false. false이면 브라우저를 자동 실행하지 않음 |
| NICEGUI_STORAGE_SECRET | 재시작 후에도 동일하게 유지할 비공개 세션 키 |
| GROQ_API_KEY / GROQ_MODEL | 근거를 바탕으로 생성하는 답변. 기본 모델 openai/gpt-oss-20b |
| DART_API_KEY | 선택 사항. 연간 확정 실적의 CFS/OFS 원금액 대조 |
| DB_HOST 등 DB_* | 선택적 MariaDB. 빈 DB_HOST는 메모리 모드 |

키가 없으면 기본 용어 등 규칙 답변은 가능하지만 생성 답변을 보장하지 않습니다. 금융 자료 수집은 기존 네이버 증권 조회 경로이며, 조회 실패를 가짜 성공으로 대체하지 않습니다. DATA_MODE, APP_URL, NAVER_CLIENT_ID/SECRET은 현재 Python 제품 설정이 아니므로 예시에서 제거했습니다.

포트가 사용 중이면 안내 후 실행을 중단합니다. 다른 프로세스를 강제로 종료하지 않습니다. 포트를 바꾸려면 `.env`의 NICEGUI_PORT를 수정하거나 실행 터미널의 환경 변수를 설정합니다.

MariaDB는 담당자가 구성한 스키마가 필요합니다. 메모리 모드의 대화·분석 결과는 서버 종료 시 소실됩니다. Git에서 제거한 예전 SQLite 파일은 로컬 보관 자료이며 현재 앱이 자동 사용하는 저장소가 아닙니다. 키·실제 DB·대화 원문을 저장소에 올리지 않습니다.

[문서 목차](../README.md)
