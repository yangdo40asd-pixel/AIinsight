# 📋 Python · NiceGUI · FastAPI 전환 이행 계획서 (Architecture Transition Plan)

> **프로젝트명:** AI 테마주 인사이트 리포트 (과목: 데이터베이스구축실습)  
> **팀명:** AI인사이트 (김웅건, 조윤기) | **담당 교수:** 노준  
> **계획 기간:** 2026-10-06 ~ 2026-12-08 (9주 1일 / 64일)  
> **최종 산출물:** NiceGUI · FastAPI · Groq · MariaDB 기반 대화형 금융 분석, 캔버스·Excel 및 검증 보고서  
> **문서 상태:** WBS(20261103) 및 시스템 아키텍처·사용자 흐름도 기반 표준 전환 명세서  

---

## 1. 전환 개요 및 범위 경계 (Scope Boundary)

본 문서는 현재 TypeScript/React 기반의 참조 프로토타입을 **Python 단일 생태계(NiceGUI + FastAPI + Groq LPU)** 기반의 프로덕션 아키텍처로 전면 개편하기 위한 종합 실행 계획서입니다.

```
┌────────────────────────────────────────────────────────────────────────┐
│                        우리 작업 범위 (Core Scope)                      │
│                                                                        │
│  [프론트엔드 UI]                                                        │
│  • NiceGUI (Python) 반응형 웹 UI                                       │
│  • 대화형 챗봇, 테마 탐색, 기업 비교 화면                                │
│  • 우측 상세 분석 캔버스(주가 차트, 4개년 재무 표, 뉴스 타임라인)         │
│  • 출처 상세 패널 (근거 수치, 계산 공식 투명 공개)                        │
│                                                                        │
│  [백엔드 서비스 & 외부 연동]                                             │
│  • FastAPI (Python 비동기 비즈니스 로직)                                │
│  • 대화 관리, 질문 의도 분석 및 오케스트레이션                           │
│  • 금융 데이터 수집/정규화 (OpenDART, KRX 정보, 증권 뉴스)               │
│  • 금융 지표 계산 엔진 (YoY, QoQ, PER, PBR, ROE, 부채비율)              │
│  • Groq LPU API 초고속 추론 (openai/gpt-oss-20b, llama-3.3-70b)        │
│  • Excel 보고서 출력 엔진 (피벗 분석 테이블 포함)                         │
└───────────────────────────────────┬────────────────────────────────────┘
                                    │ SQLAlchemy 2.x 인터페이스 연동
┌───────────────────────────────────▼────────────────────────────────────┐
│                    외부 파트 작업 범위 (조윤기 담당 / 외부 DB)           │
│                                                                        │
│  [데이터베이스 인프라]                                                   │
│  • MariaDB 11.4 LTS 서버 인스턴스 구축 및 네트워크 환경 설정             │
│  • 실제 물리 테이블 DDL 생성 및 Alembic 마이그레이션 관리                │
│  • DB 백업 및 인프라 유지보수                                           │
│  ※ 우리 파트는 SQLAlchemy 기반 Model 규격 및 Repository 인터페이스만 정의!│
└────────────────────────────────────────────────────────────────────────┘
```

> ⚠️ **핵심 원칙:** MariaDB 서버 구축 및 물리 DDL 관리는 조윤기 담당 파트의 작업이므로, 우리 작업은 **추상화된 Repository / ORM 인터페이스를 제공**하여 DB 인프라가 준비되기 전에도 로컬 인메모리/Mock으로 격리 테스트가 가능하도록 설계합니다.

---

## 2. 전체 시스템 아키텍처 다이어그램 (Target Architecture)

첨부해주신 시스템 아키텍처 다이어그램(`___AI_____________c1d9d56b.png`)을 충실히 반영한 구조입니다.

```mermaid
graph TD
    subgraph Frontend ["🖥️ 프론트엔드 (UI): NiceGUI (Python)"]
        ChatUI["대화 화면 (Chat Messages & Input)"]
        ThemeUI["테마 탐색 및 기업 목록 화면"]
        CompareUI["기업 비교 및 분석 결과 화면"]
        CanvasUI["상세 분석 캔버스 (차트/재무/뉴스)"]
        SourceUI["출처 상세 패널 (근거·계산식)"]
    end

    subgraph Backend ["⚙️ 백엔드 (서비스 및 외부 연동): FastAPI (Python, 비동기)"]
        ConvService["대화 관리 서비스<br/>(문맥·세션·이력 관리)"]
        Orchestrator["질문 분석 및 실행 서비스<br/>(의도 분류·실행 계획 수립)"]
        FinService["금융 분석 서비스<br/>(지표 계산·비교·평가)"]
        EvidenceService["근거(Evidence) 관리 서비스<br/>(수치·출처·계산식 연결)"]
        ExcelService["Excel 보고서 출력 모듈"]
    end

    subgraph AI_Engine ["🧠 AI 클라우드 가속기"]
        Groq["Groq Cloud LPU<br/>openai/gpt-oss-20b<br/>llama-3.3-70b-versatile"]
    end

    subgraph Data_API ["📡 금융 데이터 외부 API"]
        DART["OpenDART API<br/>(사업보고서·공시·재무제표)"]
        KRX["KRX 증권 정보<br/>(주가·시세·거래량·시총)"]
        NewsAPI["포털/증권 뉴스 API<br/>(기업·산업 이슈 및 실제 기사 URL)"]
    end

    subgraph Database ["💾 데이터베이스: MariaDB 11.4 LTS (외부 파트 연동)"]
        DBRepo["SQLAlchemy 2.x Repository<br/>(대화 세션, 금융 사실, 분석 결과 저장)"]
    end

    Frontend <-->|"HTTP (REST) / WebSocket"| Backend
    Backend --> Orchestrator
    Orchestrator --> ConvService
    Orchestrator --> FinService
    Orchestrator --> EvidenceService
    
    EvidenceService <--> DART
    EvidenceService <--> KRX
    EvidenceService <--> NewsAPI
    
    Orchestrator <--> Groq
    Backend <--> DBRepo
```

---

## 3. 5단계 사용자 흐름도 연계 명세 (User Flow)

첨부해주신 사용자 흐름도(`___AI____________7385f5b0.png`)의 5단계 인터랙션을 NiceGUI 컴포넌트로 구현합니다.

| 단계 | 사용자 행동 | NiceGUI 화면 및 컴포넌트 | 백엔드(FastAPI) 처리 흐름 |
| :---: | :--- | :--- | :--- |
| **1단계** | **서비스 접속** | • 메인 반응형 헤더 (브랜드 타이틀, 새 대화, DB/API 상태 뱃지)<br/>• 초기 랜딩 히어로 카드 및 추천 질문 태그 4선 | • 신규 세션 ID 발급 (`uuid4`)<br/>• 대표 테마 및 종목 캐시 프리로딩 |
| **2단계** | **질문 입력** | • 하단 고정형 대화 입력창 (`ui.input`, 전송 버튼)<br/>• 현재 선택된 종목/테마 컨텍스트 뱃지 표시 | • 입력 텍스트 수신 및 입력 유효성 검사 |
| **3단계** | **AI 분석 및 데이터 조회** | • 대화창 내 부드러운 스켈레톤 로딩 애니메이션 (`ui.spinner`)<br/>• "공시 자료와 시세를 분석 중입니다..." 안내 문구 | • MariaDB 문맥 조회<br/>• 질문 의도 판정 (실적/비교/테마/지표)<br/>• OpenDART / KRX / 뉴스 병렬 수집 |
| **4단계** | **분석 결과 확인** | • **채팅창:** 1문장 핵심 결론 + 2개 불릿 원인 요약 (`ui.chat_message`)<br/>• **우측 캔버스:** 주가 차트, 4개년 실적 표, 최신 뉴스 (`ui.tabs`, `ui.echart`)<br/>• **출처 패널:** 인용 수치 및 계산 공식 공개 (`ui.drawer`) | • Groq LLM 초고속 추론<br/>• 마크다운 소독 및 팩트 무결성 검증<br/>• 결과 및 근거 DTO 번들링 반환 |
| **5단계** | **대화 지속 (루프)** | • 후속 추천 질문 칩 클릭 (`ui.button` 칩)<br/>• 동일 종목 심층 질의 또는 신규 테마 전환 루프 | • 직전 대화 문맥 유지 및 엔티티 전환 처리<br/>• 이전 턴과의 비교 분석 데이터 갱신 |

---

## 4. 백엔드 서비스 레이어 세부 설계 (FastAPI Architecture)

FastAPI의 비동기(`async/await`) 기능을 활용하여 수집과 추론의 병목을 완벽히 제거합니다.

### 4.1. 서비스 모듈 구성
1. **대화 관리 서비스 (`services/conversation_service.py`):**
   * 대화 세션 생성, 메시지 히스토리 적재, 이전 문맥(현재 관심 종목, 비교 종목군) 유지.
2. **질문 분석 및 실행 오케스트레이터 (`services/orchestrator_service.py`):**
   * 사용자 발화의 의도를 분류(`financial_reason`, `valuation`, `comparison`, `theme_exploration`).
   * 필요 데이터 수집 계획(Evidence Plan) 수립 후 외부 API 병렬 호출.
3. **금융 분석 서비스 (`services/financial_service.py`):**
   * 전년 대비(YoY), 전분기 대비(QoQ) 증감률 정밀 계산.
   * PER, PBR, ROE, 부채비율 정규화 및 단위 변환(원 ➔ 억 원 / 조 원).
4. **근거(Evidence) 관리 서비스 (`services/evidence_service.py`):**
   * 답변에 인용된 모든 숫자의 출처 문서명, 조회 시점, 산출 공식 추적 및 바인딩.
5. **Excel 보고서 출력 모듈 (`services/export_service.py`):**
   * `openpyxl`을 사용하여 피벗 테이블, 밸류에이션 요약, 기간별 시계열, 뉴스 원문 URL이 포함된 공식 분석 리포트(.xlsx) 생성.

### 4.2. Groq LPU 추론 엔진 (`llm/groq_engine.py`)
* **사용 모델:** `openai/gpt-oss-20b` (WBS 및 아키텍처 기준 1순위), `llama-3.3-70b-versatile` (폴백)
* **프롬프트 하네스:** 마크다운 기호(`**`, `###`) 사용 금지, 첫 줄 직답 + 2개 불릿 이유 요약 강제.
* **결정론적 안전망:** API 지연(>3.5초) 또는 오류 시 자체 파이썬 규칙 엔진으로 자동 전환하여 100ms 내 문장 완성.

---

## 5. 데이터베이스(MariaDB) 연동 인터페이스 설계

> **참고:** MariaDB 인스턴스 설치, DDL 배포는 **조윤기 담당 파트**에서 진행하므로, 본 계획에서는 **SQLAlchemy 2.x Declarative Base 모델 규격과 Repository 추상 클래스**만 준비합니다.

### 5.1. 10대 핵심 테이블 규격 (논리 모델 매핑)
| 테이블명 | 역할 및 주요 컬럼 |
| :--- | :--- |
| `conversations` | 대화 세션 관리 (`id`, `title`, `created_at`, `updated_at`) |
| `messages` | 개별 대화 메시지 (`id`, `conversation_id`, `role`, `content`, `created_at`) |
| `conversation_context` | 대화 문맥 상태 (`conversation_id`, `theme_id`, `company_id`, `compare_ids`) |
| `companies` | 기업 마스터 정보 (`ticker`, `name`, `sector`, `market_cap`) |
| `financial_facts` | 공시/재무 지표 사실 (`company_id`, `metric`, `value`, `period`, `period_type`, `source`) |
| `news_events` | 뉴스 및 공시 기사 (`company_id`, `title`, `snippet`, `source`, `article_url`, `published_at`) |
| `sources` | 출처 메타데이터 (`id`, `title`, `category`, `source_as_of`, `accounting_std`) |
| `analysis_results` | 캔버스용 분석 결과 스냅샷 (`id`, `conversation_id`, `headline`, `raw_payload`) |
| `evidence_links` | 분석 수치와 출처 문서 매핑 (`result_id`, `fact_id`, `source_id`, `formula`) |
| `canvas_views` | 캔버스 뷰 설정 (`result_id`, `active_tab`, `chart_options`) |

### 5.2. Repository 추상화 패턴
```python
# db/repositories/base.py
from abc import ABC, abstractmethod
from typing import Optional, List
from models.schemas import ConversationDTO, AnalysisResultDTO

class IConversationRepository(ABC):
    @abstractmethod
    async def get_context(self, conversation_id: str) -> Optional[dict]: ...
    @abstractmethod
    async def save_message(self, conversation_id: str, role: str, content: str) -> None: ...
    @abstractmethod
    async def save_result(self, result: AnalysisResultDTO) -> None: ...

# MariaDB 미연결 시에도 자동 구동되는 인메모리 폴백 구현체 탑재
class InMemoryConversationRepository(IConversationRepository):
    ...
```

---

## 6. WBS 연계 9주간 마일스톤 및 단계별 이행 일정

첨부해주신 WBS 일정(`2026-10-06 ~ 2026-12-08`)을 기준으로 한 세부 이행 로드맵입니다.

```
[Phase 1: 기획 및 아키텍처 설계 (Week 1 ~ Week 3: 10/06 ~ 10/23)]
  ✅ 요구사항 및 기능 범위 정의 (10/06 ~ 10/12)
  ✅ 사용자 흐름도 및 8개 화면 설계 (10/10 ~ 10/19)
  ✅ NiceGUI·FastAPI·Groq·MariaDB 시스템 아키텍처 설계 (10/15 ~ 10/21)
  ✅ 데이터베이스 ERD 10대 테이블 논리 설계 (10/17 ~ 10/23)

[Phase 2: 핵심 서비스 및 UI 구현 (Week 3 ~ Week 6: 10/21 ~ 11/19)]
  🚀 [프론트엔드 - NiceGUI]
     • 메인 채팅 화면 구현 (10/21 ~ 10/28)
     • 테마 탐색 및 종목 화면 구현 (10/24 ~ 11/02)
     • 기업 분석·비교 결과 화면 구현 (10/29 ~ 11/09)
     • 상세 분석 캔버스(차트/재무/뉴스) 구현 (11/05 ~ 11/17)
     • 출처 상세 패널(계산식/근거) 구현 (11/10 ~ 11/19)
  🚀 [백엔드 & AI - FastAPI + Groq]
     • Groq API 연동 및 openai/gpt-oss-20b 답변 생성 모듈 (10/24 ~ 11/07)
     • 질문 의도 분석 및 대화 문맥 엔진 (10/28 ~ 11/12)
     • DART·KRX 시세 데이터 및 뉴스 수집 연동 모듈 (10/28 ~ 11/12)
     • 금융 지표 계산(YoY/QoQ/밸류에이션) 및 근거 관리 모듈 (11/05 ~ 11/19)
     • Excel 보고서 출력 엔진 구현 (11/14 ~ 11/22)

[Phase 3: DB 인터페이스 연동 및 시스템 통합 (Week 7 ~ Week 8: 11/18 ~ 12/03)]
     • 프런트엔드·백엔드·MariaDB 연동 인터페이스 체결 (11/18 ~ 11/26)
     • 56개 골든 멀티턴 대화 시나리오 수용 테스트 (11/23 ~ 12/01)
     • 데이터 무결성 및 API 장애 대응 테스트 (11/25 ~ 12/03)
     • 성능 최적화 (응답 지연 < 2초, UI 반응성 개선) (11/28 ~ 12/05)

[Phase 4: 결과물 보고서 및 최종 시연 (Week 9: 12/01 ~ 12/08)]
     • 최종 보고서 및 발표 자료 작성 (12/01 ~ 12/07)
     • 시스템 시연 및 최종 검수 완료 (12/05 ~ 12/08)
```

---

## 7. 최종 Python 프로젝트 디렉토리 구조 (Target Repository Tree)

전환이 완료된 후의 단일 Python 프로젝트 표준 구조입니다:

```
AIinsight-python/
├── main.py                     # NiceGUI 웹 앱 구동 엔트리포인트 (FastAPI 통합)
├── requirements.txt            # 파이썬 의존성 (nicegui, fastapi, groq, openpyxl, sqlalchemy)
├── .env.example                # 환경 변수 예시 (GROQ_API_KEY, DART_API_KEY, MARIADB_URL)
├── run.bat                     # Windows 원클릭 가상환경 구동 스크립트
│
├── frontend/                   # [프론트엔드: NiceGUI 컴포넌트]
│   ├── components/
│   │   ├── header.py           # 상단 브랜드 바 및 상태 뱃지
│   │   ├── chat_view.py        # 대화창 메시지 렌더러 및 입력창
│   │   ├── canvas_panel.py     # 우측 슬라이드 캔버스 (차트/재무/뉴스 탭)
│   │   ├── source_drawer.py    # 출처 및 계산식 상세 패널
│   │   └── theme_catalog.py    # 테마별 추천 종목 카드
│   └── styles/
│       └── theme.css           # 고대비 폰트 및 모던 카드 스타일
│
├── backend/                    # [백엔드: FastAPI 비동기 서비스]
│   ├── app.py                  # FastAPI 라우터 및 미들웨어
│   ├── services/
│   │   ├── orchestrator.py     # 질문 의도 판정 및 실행 플래너
│   │   ├── conversation.py     # 대화 이력 및 세션 관리
│   │   ├── financial_eval.py   # 재무제표 YoY/QoQ 계산 및 지표 분석
│   │   ├── evidence_manager.py # 팩트-출처 연결 관리
│   │   └── excel_exporter.py   # Excel 피벗 분석 보고서 생성기
│   ├── adapters/
│   │   ├── dart_client.py      # OpenDART 공시/재무제표 수집기
│   │   ├── krx_client.py       # KRX 시세 및 일별 차트 수집기
│   │   └── news_scraper.py     # 증시 뉴스 및 실제 기사 URL 수집기
│   └── llm/
│       ├── groq_client.py      # Groq LPU 초고속 비동기 호출기
│       └── rule_synthesizer.py # 2단계 결정론적 금융 규칙 안전망
│
├── db/                         # [데이터베이스 인터페이스: 외부 MariaDB 연동]
│   ├── session.py              # SQLAlchemy 비동기 엔진 및 세션 팩토리
│   ├── models.py               # 10대 핵심 논리 테이블 ORM 매핑 규격
│   └── repositories/           # 추상 Repository 및 인메모리/DB 구현체
│
└── tests/                      # [검증 하네스: 수용 테스트 스위트]
    ├── test_orchestrator.py    # 질문 의도 분류 및 하네스 테스트
    ├── test_financial_calc.py  # 수치 계산식 무결성 테스트
    └── test_golden_qa.py       # 56개 복합 대화 시나리오 자동 평가
```

---

## 8. Git 브랜치 운영 규칙 및 향후 진행 방침 (Git Branch Policy & Next Action)

### 8.1. Git 브랜치 절대 준수 규칙 (Branch Governance)
* **내 작업 전용 브랜치 (`develop`):** 앞으로의 모든 코드 수정, 문서 업데이트, 아키텍처 전환 작업은 **`main`이 아닌 내 브랜치(`develop`)에만 커밋 및 푸시**합니다 (`git push origin develop`).
* **`main` 브랜치 직접 푸시 금지:** 팀원 간의 충돌 방지 및 안정적인 통합을 위해 `main` 브랜치에는 직접 푸시하지 않으며, 최종 검증 및 합의 후 PR(Pull Request) 또는 병합 절차를 통해서만 반영합니다.
* **역할 및 브랜치 분리:**
  * `develop`: 김웅건 담당 (AI · 프론트엔드(NiceGUI) · 백엔드 오케스트레이션 · 기획/문서)
  * `dbsrl`: 조윤기 담당 (MariaDB 구축 · 물리 스키마 · DB 연동)

### 8.2. 향후 진행 방침
1. 본 계획서를 프로젝트의 공식 기술 문서 라이브러리(`/docs`)에 등재하고 내 전용 브랜치(`develop`)를 통해 관리합니다.
2. 이후 단계별 개발 시, 위 구조와 인터페이스 정의에 맞추어 **파이썬 백엔드(FastAPI + Groq) 및 NiceGUI 컴포넌트를 모듈별로 순차 구현**합니다.
3. MariaDB는 상대 파트(조윤기)에서 환경이 준비되는 대로 연결 설정만 주입하여 즉시 붙을 수 있도록 **완전한 계층 분리(Decoupling)**를 유지합니다.

