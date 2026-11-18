# 현재 기술 스택과 실행 구조

기준일: 2026-11-16. 대상: `D:/AIinsight` 로컬 작업본. GitHub `main=750c488`에 계획09의 미커밋 변경이 더해진 상태다. 현재 상태와 과거 설계를 구분해서 읽는다.

## 1. 실제 사용하는 기술

| 구분 | 기술·패키지 | 프로그램에서 맡는 일 | 확인할 점 |
|---|---|---|---|
| 언어·실행 | Python, `main.py` | 화면·질문 처리·자료 조회·저장 연결 | React/Node 서버를 함께 실행하지 않음 |
| 웹 화면 | NiceGUI `>=3.19.0,<4` | 대화, 기록 서랍, 첨부, 차트 캔버스, 출처 | 선언적 Python 화면. 브라우저 동작용 JavaScript는 일부 필요 |
| 웹 API | FastAPI, Uvicorn, Pydantic | 요청 검증, 결과 조회, 파일 내려받기 | NiceGUI 앱에 기존 FastAPI의 `/api/` 경로를 등록 |
| 외부 통신 | httpx, urllib | 네이버 증권·Groq·선택적 OpenDART 요청 | 전체 서비스가 완전 오프라인이라는 의미가 아님 |
| 설정 | python-dotenv | 서버 측 환경 설정 불러오기 | 비밀값은 문서나 Git에 포함하지 않음 |
| AI | Groq Chat Completions API | 질문에 맞는 금융·용어 설명 생성 | 기본 모델은 코드상 `openai/gpt-oss-20b`, 실제 환경 설정이 우선 |
| 차트 | NiceGUI ECharts | 주가·거래량·재무 시각화 | 삭제한 Recharts 컴포넌트와 별개 |
| 파일 내보내기 | openpyxl, Python csv | 선택 결과의 XLSX·CSV 구성 | 세션/결과/선택 기업 범위를 확인 |
| DB 연결 | SQLAlchemy + PyMySQL | 설정된 MariaDB에 대화·문맥·결과 저장 | main은 연결 실패 시 메모리 방식. SQLite 담당 브랜치와 구분 |
| DB 관련 선언 | aiomysql, Alembic | 의존성 목록에 포함 | 패키지 존재만으로 비동기 DB·마이그레이션이 운용된다고 판정하지 않음 |
| 자동 검사 | unittest, pytest 관련 패키지 | 단위·계약·회귀 검증 | 최근 수행 결과는 날짜별 검수 기록 참조 |

버전 표기는 [requirements.txt](../../requirements.txt)의 설치 조건이다. 이번 문서 작업에서 설치하거나 최신 버전을 조사하지 않았다.

## 2. 자료가 들어오는 경로

- **네이버 증권:** 종목 검색, 시세·투자 지표, 요약 재무, 주가 이력, 사업개요, 종목 뉴스.
- **OpenDART:** 설정 시 연간 확정 실적의 연결/별도 회계 기준을 원금액과 대조하는 보조 경로. 모든 네이버 수치를 DART로 교체하지 않는다.
- **Groq:** 필요한 근거와 질문을 받아 답변을 생성한다. 단순 용어 정의·일부 계산·안내는 검증된 규칙 자료를 재사용할 수 있다.
- **사용자 첨부:** txt/md 원문은 보낸 질문에서만 사용한다. 실제 공시·기업 수치의 근거와 분리한다.

거래소 직접 체결 스트리밍이나 별도의 유료 시세 계약이 구현됐다는 뜻으로 “실시간”을 확대해서 쓰지 않는다.

## 3. 실행과 저장의 경계

공식 실행은 `python main.py`, Windows 실행기는 `start.bat`와 `run_nicegui.bat`이다. 기본 포트는 8080이며 `NICEGUI_PORT` 또는 `PORT`로 바꿀 수 있다. 지난 화면 검수는 8081에서 수행했다.

2026-11-17 미사용 루트 `app.py`를 제거하고 `main.py`로 통일했다. Windows 최초 준비는 `scripts/setup_env.bat`, 실행은 `run_nicegui.bat` 또는 위임용 `start.bat`이다. 로컬 SQLite 파일은 `_local/data/ai_insight.legacy.db`에 보존했고 현재 앱의 기본 저장소가 아니다. [현재 DB와 담당 브랜치 대조](현재_DB구조_및_GitHub대조_2026-11-16.md)를 따른다.

## 4. 문서 적용 순서

1. [현재 작업 현황](../history/changes/2026-11-16_현재작업_및_GitHub반영상태.md)
2. [현재 시스템 구조](system-architecture.md)
3. [계획09](../plans/active/계획09_질문맞춤답변_UIUX_및_8개연속시나리오_검수.md)
4. [구 코드 삭제 기록](../history/changes/2026-11-16_구코드_삭제_및_Python전환_기록.md)

이 경로에 있던 React/TypeScript 기술 문서는 [원문 이력](../history/react-node/기술스택_아키텍처_원문_2026-11-03.md)에 보존했다.
