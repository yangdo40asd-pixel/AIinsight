# 📊 테마주 인사이트 (Theme Insight)

> **한국어 대화형 금융 UX 참조 구현 & 하네스 엔지니어링 표준 프레임워크**  
> 자유로운 질문 ➔ 1문장 핵심 답변 ➔ 탐색·분석·평가 순환 ➔ 선택적 상세 캔버스 ➔ 주제 전환/새 대화

[![TypeScript](https://img.shields.io/badge/TypeScript-5.x%2F7.0-blue.svg)](https://www.typescriptlang.org/)
[![React](https://img.shields.io/badge/React-19.0-61dafb.svg)](https://react.dev/)
[![TailwindCSS](https://img.shields.io/badge/Tailwind-v4.3-38bdf8.svg)](https://tailwindcss.com/)
[![Vite](https://img.shields.io/badge/Vite-8.3-646cff.svg)](https://vitejs.dev/)
[![Groq LPU](https://img.shields.io/badge/AI%20Engine-Groq%20LPU-f55036.svg)](https://groq.com/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

---

## 🏛️ 시스템 아키텍처 개요

테마주 인사이트는 외부 API 오류나 LLM 할루시네이션(환각)을 차단하고, 초고속 추론(초당 300~500 토큰)과 정밀한 수치 계산을 보장하는 **3-Tier 하이브리드 금융 오케스트레이션 엔진**을 기반으로 동작합니다.

```mermaid
graph TD
    subgraph Browser ["🖥️ 사용자 웹 브라우저 (React 19 + Tailwind v4)"]
        ChatUI["대화형 채팅 영역<br/>(ChatMessageItem, ChatInput)"]
        CanvasUI["상세 분석 캔버스<br/>(FinancialCharts, FinancialsTable)"]
        DrawerUI["출처 검증 드로어<br/>(SourceDrawer)"]
        DocsUI["인앱 기술 문서 허브<br/>(DocsModal)"]
    end

    subgraph Backend ["⚙️ Node.js Express 백엔드 (Port 3000)"]
        Server["Express REST API (/api/chat, /api/docs)"]
        Context["문맥 & 인텐트 해석기<br/>(contextResolver.ts)"]
        Evidence["증거 수집 플래너<br/>(evidencePlanner.ts)"]
        Cache["5분 인메모리 캐시<br/>(cache.get/set)"]
        RuleEngine["동적 금융 합성 엔진<br/>(chatOrchestrator.ts)"]
    end

    subgraph AI_Engine ["🧠 AI 클라우드 가속기"]
        Groq["Groq Cloud LPU<br/>Llama-3.3-70B / GPT-OSS-20B"]
    end

    subgraph Data_Source ["📡 외부 실시간 금융 데이터"]
        NaverStock["네이버 증권 API<br/>(현재가, FnGuide 실적, 차트)"]
        NaverNews["네이버 증권/오픈 뉴스 API<br/>(실제 기사 URL)"]
        MockData["가상 픽스처 카탈로그<br/>(시나리오 검증용)"]
    end

    ChatUI <-->|"JSON 통신"| Server
    CanvasUI <-->|"JSON 통신"| Server
    Server --> Context
    Context --> Evidence
    Evidence <--> Cache
    Evidence -->|"실시간 종목"| NaverStock
    Evidence -->|"뉴스 수집"| NaverNews
    Evidence -->|"가상/오프라인"| MockData
    
    Evidence --> RuleEngine
    RuleEngine <-->|"HTTPS 초고속 질의"| Groq
    RuleEngine -->|"2중 안전망 문장 합성"| Server
```

---

## 📚 전체 기술 문서 라이브러리 (Documentation Index)

프로젝트의 모든 기획서, UX/UI 통합 명세, 멀티턴 수용테스트, 하네스 엔지니어링 실천 규격이 [`/docs`](./docs) 디렉토리에 체계적으로 정리되어 있습니다.

### 📑 00. 종합 설계서 및 원본 기획 명세 ([docs/00-prd-and-specs](./docs/00-prd-and-specs))
* [**01. 종합 설계서 PRD**](./docs/00-prd-and-specs/01-종합_설계서_PRD.md): 제품 요구사항(PRD), 패키지/API 명세, 하네스 실행 규칙 및 37개 금융 질의 대응 체계.
* [**02. 통합 구현 명세서 v2**](./docs/00-prd-and-specs/02-통합_구현명세서_v2.md): 8개 레퍼런스 화면 기준 UX/UI, 대화 루프, 캔버스 연동 및 프론트엔드 상세 명세.
* [**03. 멀티턴 대화 수용 테스트집**](./docs/00-prd-and-specs/03-멀티턴_대화_수용테스트집.md): 복합 질의, 비교 평가, 문맥 전환 검증을 위한 56개 골든 테스트 시나리오.
* [**04. 사용자 흐름 설계서**](./docs/00-prd-and-specs/04-사용자_흐름_설계서.md): 자유 진입 ➔ 질문 우선 ➔ 이해 중심 ➔ 완결성 ➔ 자유 순환 사용자 여정 정의.
* [**05. 기술스택 및 아키텍처 요약서**](./docs/00-prd-and-specs/05-기술스택_아키텍처_요약서.md): 언어, 프레임워크, LPU 가속기 및 의존성 총람.

### 🏛️ 01. 시스템 아키텍처 ([docs/01-architecture](./docs/01-architecture))
* [**기술 스택 & 아키텍처 요약서**](./docs/01-architecture/tech-stack-and-architecture.md): 전체 패키지 버전, 라이브러리 선정 이유 및 실행기 명세.
* [**시스템 아키텍처 명세서**](./docs/01-architecture/system-architecture.md): 3-Tier 계층 구조, 시퀀스 다이어그램 및 REST API 엔드포인트 계약.

### 🛡️ 02. 하네스 엔지니어링 ([docs/02-harness-engineering](./docs/02-harness-engineering))
* [**01. 5대 핵심 불변 규칙**](./docs/02-harness-engineering/01-core-invariants.md): 질문 직접 해결, 마크다운 잡음 제거, 채팅 우선, 수치 무결성, 로컬 독립 구동.
* [**02. 프롬프트 & 오케스트레이션 하네스**](./docs/02-harness-engineering/02-prompt-and-orchestration-harness.md): Groq LPU 프롬프트 설계, 마크다운 소독 정규식, 결정론적 2차 안전망.
* [**03. 평가 & 벤치마킹 하네스**](./docs/02-harness-engineering/03-eval-and-benchmark-harness.md): 타입 ➔ 단위 ➔ 계약 ➔ E2E 4단계 검증 및 핵심 평가 지표.
* [**04. 에러 예산 & 복원력 하네스**](./docs/02-harness-engineering/04-error-budgets-and-resilience.md): 3,500ms 타임아웃, 서킷 브레이커, 우아한 성능 저하 및 침묵 실패 방지.

### 📡 03. 증권 데이터 파이프라인 ([docs/03-data-pipeline](./docs/03-data-pipeline))
* [**네이버 증권 데이터 파이프라인**](./docs/03-data-pipeline/naver-finance-pipeline.md): 실시간 호가, FnGuide 4개년 연간/6분기 실적, 뉴스 기사 URL 추출 및 5분 인메모리 캐시.
* [**금융 팩트 스키마 및 용어 사전**](./docs/03-data-pipeline/financial-fact-schemas.md): FinancialFact 정규화 인터페이스 및 PER, PBR, ROE 공식과 투자 해석 기준.

### 🎨 04. 대화형 금융 UI/UX 가이드라인 ([docs/04-ui-ux-guidelines](./docs/04-ui-ux-guidelines))
* [**대화형 금융 UX 설계 지침**](./docs/04-ui-ux-guidelines/conversational-ux-principles.md): 질문 직답, 컨텍스트 뱃지, 무결점 타이포그래피, 출처 검증 드로어.
* [**캔버스 및 차트 시각화 가이드**](./docs/04-ui-ux-guidelines/canvas-and-visualizations.md): 라이트 고대비 툴팁, 수치 라벨 직접 표시, 영점 기준선, UTF-8 BOM 엑셀 피벗 내보내기.

### 📋 05. 차세대 아키텍처 전환 이행 계획 ([docs/05-nicegui-fastapi-transition-plan.md](./docs/05-nicegui-fastapi-transition-plan.md))
* [**★ Python · NiceGUI · FastAPI 전면 전환 이행 계획서**](./docs/05-nicegui-fastapi-transition-plan.md): WBS 및 사용자 흐름도/아키텍처 기반 파이썬 단일 스택 이행 명세서 (MariaDB 인터페이스 격리 연동 포함).

---

## ⚖️ 하네스 엔지니어링 5대 불변 규칙 (Core Invariants)

1. **질문 직접 해결 (Direct Conclusion First):**
   * 데이터 표나 상투적인 서두 대신, 첫 문장에서 질문에 직답하는 요약을 제시합니다.
2. **AI 마크다운 잡음 제거 (No Markdown Noise):**
   * `**`, `#` 등 지저분한 인라인 마크다운 기호를 서버 오케스트레이터에서 100% 소독 후 깔끔한 불릿(`•`) 포맷을 적용합니다.
3. **채팅 우선, 캔버스 선택 (Chat First, Canvas Optional):**
   * 우측 캔버스를 열지 않아도 대화창 답변만으로 핵심 결론과 이유가 완결됩니다.
4. **정직한 출처와 수치 무결성 (Strict Fact Verification):**
   * 공인 실적 데이터만 인용하며, 실제 클릭 가능한 기사 URL(`articleUrl`)을 제공합니다. 가짜 숫자나 허위 URL을 지어내지 않습니다.
5. **독립적 로컬 구동 (100% Local Independence):**
   * 외부 클라우드 IDE 의존 없이 로컬 PC에서 `start.bat` 하나만으로 독립 구동됩니다.

---

## 🚀 빠른 시작 가이드 (Quick Start)

### 1. 환경 설정
`.env.example`을 복사하여 `.env`를 생성하고 Groq API 키를 설정합니다:
```bash
cp .env.example .env
# .env 파일 내 GROQ_API_KEY 입력
```

### 2. 실행 방법 및 경로별 역할 (D01 기준)

#### A. 기본 제품 실행 경로: Python · NiceGUI · FastAPI 단일 스택 (`main.py`, Port 8080)
* **역할 및 범위:** 본 프로젝트의 주력 대화형 금융 분석·비교·모바일/데스크톱 반응형 캔버스·선택 기업 엑셀/CSV 내보내기 및 하네스 검증 엔진입니다.
* **데이터 수집 경계:** 시세·재무(FnGuide 요약)·뉴스는 **네이버 증권 조회 경로**로 수집하며, 연간 확정 재무 행의 회계 기준(`CFS/OFS`) 확인에만 선택적 **OpenDART 주요계정 원금액 대조**를 수행합니다 (KRX 직접 체결 스트리밍이 아니며, 부분 수집 시 조회 시각과 미확인 영역을 정직하게 분리 표시합니다).
* **Windows 원클릭 실행:** 작업 폴더의 `run_nicegui.bat`을 더블 클릭합니다. (`.venv` 생성, `requirements.txt` 설치, `python main.py` 실행 및 `http://localhost:8080` 오픈)
* **터미널 직접 실행:**
```bash
pip install -r requirements.txt
python main.py
```
* **전체 단위·계약·시나리오 회귀 테스트 검증 (필수):**
```bash
python3 -m unittest discover -s tests -p "*.py" -v
```

#### B. 참조/프리뷰 호환 경로: Node.js · React · Vite 환경 (`server.ts`, Port 3000)
* **역할 및 범위:** AI Studio 프리뷰 및 초기 React 참조 구현(`src/`, `server/`, `server.ts`)을 보존한 경로입니다. MariaDB/Drizzle 스키마(`server/db/`)는 외부 DB 파트(`dbsrl` 브랜치) 경계를 존중하여 유지합니다.
* **Windows 원클릭 실행:** 작업 폴더의 `start.bat`을 더블 클릭합니다 (`http://localhost:3000`).
* **터미널 직접 실행 및 별도 타입/빌드 점검:**
```bash
npm install
npm run lint
npm run build
npm run dev
```
*(주의: Node 경로의 `npm run lint`는 `node_modules` 내 `drizzle-orm`, `mysql2`, `drizzle-kit` 설치가 선행되어야 통과하며, Python 기본 스택 테스트 합격과 별도로 관리합니다.)*

헤더 우측의 **[기술 문서]** 버튼을 클릭하면 앱 내에서도 전체 기술 문서를 즉시 열람할 수 있습니다.

---

## 🌿 Git 브랜치 협업 규칙 (Branch Policy)

* **내 작업 브랜치 (`develop`):** 모든 신규 개발, UI/UX 수정, 문서 업데이트, NiceGUI·FastAPI 전환 작업은 **`main`이 아닌 `develop` 브랜치에만 업로드**합니다 (`git push origin develop`).
* **`main` 브랜치 직접 푸시 금지:** `main` 브랜치는 최종 통합 및 발표용 안정화 브랜치이므로 직접 푸시하지 않습니다.
* **DB 파트 브랜치 (`dbsrl`):** MariaDB 인프라 및 물리 스키마 작업은 상대 파트 브랜치(`dbsrl`)에서 별도 진행됩니다.

