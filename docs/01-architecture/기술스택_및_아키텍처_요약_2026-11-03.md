# 📊 테마주 인사이트 (Theme Insight) — 기술 스택 & 아키텍처 요약서

> **문서 목적:** 본 프로젝트([D:\aiagnet\ai-2026-11-3-12-14-42](file:///D:/aiagnet/ai-2026-11-3-12-14-42))에서 사용 중인 프로그래밍 언어, 프론트엔드/백엔드 프레임워크, AI 추론 엔진, 증권 데이터 파이프라인, 하네스 엔지니어링 원칙을 누구나 쉽게 이해할 수 있도록 총정리한 표준 기술 명세서입니다.

---

## 1. 한눈에 보는 핵심 기술 요약 (Overview)

| 분류 | 기술 이름 | 버전 | 핵심 역할 |
| :--- | :--- | :--- | :--- |
| **언어 (Language)** | **TypeScript** | `v7.0` / `v5.x` | 정적 타입 검사로 런타임 버그를 차단하는 전 세계 웹 개발 1위 표준 언어 |
| **프론트엔드 (UI)** | **React** | `19.0.1` | 새로고침 없는 부드러운 대화형 사용자 인터페이스(SPA) |
| **빌드 도구 (Build)** | **Vite** | `8.3.0` | 초고속 모던 웹 개발 번들러 (0.5초 로컬 서빙) |
| **스타일링 (Design)** | **Tailwind CSS** | `4.3.3` | 다크모드, 반응형 레이아웃, 모던 카드 UI 스타일링 |
| **차트 시각화 (Chart)**| **Recharts** | `3.10.1` | 주가 변동 및 연간/분기 실적 추이를 그리는 인터랙티브 SVG 차트 |
| **애니메이션 (Motion)**| **Motion** (Framer) | `12.23.24` | 캔버스 패널 슬라이드 및 카드 전환 애니메이션 |
| **아이콘 (Icon)** | **Lucide React** | `0.546.0` | 직관적인 고해상도 벡터 아이콘 팩 |
| **백엔드 서버 (Server)**| **Node.js Express** | `4.21.2` | `/api/chat` 등 질문/답변 및 데이터를 중계하는 경량 고속 서버 |
| **타입 실행기 (TS Runner)**| **tsx** | `4.21.0` | 컴파일 대기 없이 TypeScript 코드를 메모리에서 즉시 실행 |
| **AI 두뇌 (Cloud LLM)** | **Groq LPU Cloud** | `groq-sdk 1.6` | `llama-3.3-70b-versatile` 초고속 추론 (초당 300~500 토큰) |
| **AI 안전망 (Rule Engine)**| **자체 금융 합성 엔진** | 내장 | LLM 오류/지연 시 발동하는 1줄 결론 + 2개 불릿 자동 조립 엔진 |
| **증권 데이터 (Market)**| **네이버 모바일 증권 API** | REST | 실시간 시세, FnGuide 4개년 연간 실적, 6분기 실적, 증시 뉴스 |
| **실행기 (Runner)** | **start.bat** | CP949 배치 | 클릭 한 번으로 환경 검사, 서버 구동, 브라우저 오픈 자동화 |

---

## 2. 전체 시스템 아키텍처 다이어그램

```mermaid
graph TD
    subgraph Browser ["🖥️ 사용자 웹 브라우저 (http://localhost:3000)"]
        ChatUI["대화형 채팅 영역<br/>(ChatMessageItem, ChatInput)"]
        CanvasUI["상세 분석 캔버스<br/>(FinancialCharts, FinancialsTable)"]
        DrawerUI["출처 검증 드로어<br/>(SourceDrawer)"]
    end

    subgraph Backend ["⚙️ Node.js Express 백엔드 (Port 3000)"]
        Server["Express REST API (/api/chat)"]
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
        NaverNews["네이버 증권/오픈 뉴스 API<br/>(최신 공시 및 뉴스 기사)"]
        MockData["가상 픽스처 카탈로그<br/>(한빛반도체 등 4대 테마)"]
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

## 3. 계층별 상세 기술 명세

### 3.1. 프로그래밍 언어 (Languages)
* **TypeScript (`.ts`, `.tsx`)**:
  * 마이크로소프트(MS)가 개발한 자바스크립트의 상위 집합.
  * 프론트엔드와 백엔드를 모두 TypeScript로 통일하여 작성함.
  * 데이터 타입(`interface FinancialFact`, `interface AnswerPayload`)을 완벽히 동기화하여 수치 왜곡과 런타임 오류를 원천 차단.
* **HTML5 & CSS3**:
  * 웹 표준 마크업 및 현대적 스타일링.
* **Windows Command Script (`.bat`)**:
  * 윈도우 한글 인코딩(CP949/ANSI)으로 최적화된 원클릭 실행 스크립트.

### 3.2. 프론트엔드 스택 (Frontend & UI)
* **React 19.0.1**:
  * 컴포넌트 기반 UI 라이브러리로, 질문 전송 시 화면 전체가 깜빡이지 않고 필요한 영역만 매끄럽게 교체.
* **Vite 8.3.0**:
  * 롤업(Rollup)과 esbuild 기반의 초고속 번들러로, 수정 사항을 0.1초 만에 핫 리로드(HMR) 반영.
* **Tailwind CSS 4.3.3**:
  * 유틸리티 퍼스트 CSS. 라이트모드와 다크모드(`dark:bg-slate-900`, `dark:text-white`)를 완벽 분리하여 글자색 반전 오류를 원천 박멸.
* **Recharts 3.10.1 & react-is 19.3.1**:
  * SVG 기반 반응형 금융 차트. 마우스 오버 시 정확한 금액과 날짜를 보여주는 인터랙티브 툴팁 제공.
* **Motion 12.23.24 (구 Framer Motion)**:
  * 우측 캔버스 패널 및 출처 드로어의 부드러운 슬라이딩/페이드인 애니메이션 구현.
* **Lucide React 0.546.0**:
  * 가볍고 현대적인 500여 개의 벡터 아이콘 모음.

### 3.3. 백엔드 스택 (Backend & Server)
* **Node.js (v24.19.0)**:
  * 비동기 논블로킹 I/O 기반의 고성능 자바스크립트 서버 런타임.
* **Express 4.21.2**:
  * `/api/chat` (대화 처리), `/api/canvas/:resultId` (차트/재무 데이터 조회) 엔드포인트를 제공하는 경량 웹 프레임워크.
* **tsx 4.21.0**:
  * 빌드 단계 없이 TypeScript 파일을 로컬 메모리에서 즉각 실행해 주는 개발용 런타임 도구.
* **dotenv 17.2.3**:
  * `.env` 파일에 보관된 API 키 및 비밀 설정을 서버 내부 메모리로 안전하게 주입.
* **zod 4.6.7**:
  * 클라이언트로부터 전달받은 사용자 입력값과 데이터 형태를 엄격하게 검증하는 스키마 유효성 검사기.

### 3.4. AI 모델 및 오케스트레이션 (AI Engine)
* **Groq LPU Cloud SDK (`groq-sdk 1.6.0`)**:
  * **1순위 호출:** `openai/gpt-oss-20b` 또는 `llama-3.3-70b-versatile` (700억 파라미터 거대 모델).
  * **2순위 폴백:** `llama-3.1-8b-instant` (초고속 경량 모델).
  * **속도:** 초당 300~500 토큰의 초고속 출력으로 1~2초 이내 완전한 답변 완성.
* **자체 동적 금융 합성 엔진 (`chatOrchestrator.ts`)**:
  * AI가 쓸데없는 마크다운(`**`, `#`)을 출력하지 못하도록 막고, **첫 줄 1문장 핵심 결론 + 2개 불릿 이유 요약** 형식을 강제.
  * API 호출 실패나 타임아웃 발생 시, 준비된 금융 팩트를 바탕으로 문장을 자동 조립하는 2중 안전망 탑재.

### 3.5. 데이터 수집 파이프라인 (Data Pipeline)
* **네이버 모바일 증권 API (`m.stock.naver.com`)**:
  * `.../basic`: 현재가, 전일비, 등락률, 시가총액.
  * `.../finance/annual`: 공인된 4개년 연간 실적 (매출, 영업익, 이익률, 부채비율, PER/PBR).
  * `.../finance/quarter`: 최근 6개 분기 실적 추이.
  * `.../news/stock`: 종목 관련 최신 공시 및 언론사 기사.
  * `.../chart/domestic/item/...`: 2022년~현재 일별 종가 및 거래량 차트 원본.
* **네이버 검색 오픈 API (`openapi.naver.com`)**:
  * 포털 검색 기반의 보완 뉴스 수집.
* **5분 인메모리 캐싱**:
  * 동일 종목 연속 조회 시 5분 동안 재호출 없이 밀리초(ms) 단위 즉시 반환.

---

## 4. `package.json` 의존성 총람

```json
{
  "dependencies": {
    "@google/genai": "^2.4.0",          // Google 공식 Gemini SDK (백업용)
    "@tailwindcss/vite": "^4.3.3",       // Vite 전용 초고속 Tailwind v4 플러그인
    "@vitejs/plugin-react": "^6.1.1",    // Vite용 React Fast Refresh 플러그인
    "dotenv": "^17.2.3",                 // 환경변수 로더
    "express": "^4.21.2",                // 경량 Node.js 웹 서버
    "groq-sdk": "^1.6.0",                // Groq LPU 클라우드 AI SDK
    "lucide-react": "^0.546.0",          // 모던 벡터 아이콘 팩
    "motion": "^12.23.24",               // 고성능 UI 애니메이션 라이브러리
    "react": "^19.0.1",                  // 프론트엔드 핵심 라이브러리
    "react-dom": "^19.0.1",              // 웹 브라우저 DOM 렌더러
    "react-is": "^19.3.1",               // React 19 호환용 컴포넌트 타입 검사기
    "recharts": "^3.10.1",               // 반응형 인터랙티브 차트 라이브러리
    "vite": "^8.3.0",                    // 차세대 웹 프론트엔드 빌드 툴
    "zod": "^4.6.7"                      // 스키마 선언 및 타입 검증기
  },
  "devDependencies": {
    "@types/express": "^4.17.21",        // Express 타입 정의
    "@types/node": "^22.14.0",           // Node.js 전역 타입 정의
    "@types/react": "^19.3.0",           // React 컴포넌트 타입 정의
    "@types/react-dom": "^19.3.0",       // ReactDOM 타입 정의
    "autoprefixer": "^10.4.21",          // 브라우저 벤더 프리픽스 자동화
    "esbuild": "^0.25.0",                // 초고속 자바스크립트/타입스크립트 번들러
    "tailwindcss": "^4.3.3",             // Tailwind CSS 엔진
    "tsx": "^4.21.0",                    // TypeScript 직접 실행기
    "typescript": "^7.0.2"               // TypeScript 컴파일러
  }
}
```

---

## 5. 하네스 엔지니어링 (Harness Engineering) 5대 불변 규칙

1. **질문 직접 해결 (Direct Conclusion First):**
   * 모호한 서두나 데이터 표 나열 대신, 첫 문장에서 질문에 대한 핵심 결론을 명쾌하게 제시합니다.
2. **AI 마크다운 잡음 제거 (No Markdown Noise):**
   * `**`, `*`, `#` 등 AI 특유의 지저분한 특수문자 출력을 원천 금지하고, 깔끔한 줄바꿈과 불릿(`•`)으로 가독성을 극대화합니다.
3. **채팅 우선, 캔버스 선택 (Chat First, Canvas Optional):**
   * 대화창만으로도 핵심 이유를 완벽히 이해할 수 있어야 하며, 상세 차트와 표는 필요할 때만 우측 캔버스로 열어봅니다.
4. **정직한 출처와 수치 무결성 (Strict Fact Verification):**
   * 없는 숫자나 가짜 뉴스 URL을 절대 지어내지 않으며, 공인된 실적 데이터만을 바탕으로 설명합니다.
5. **독립적 로컬 구동 (100% Local Independence):**
   * 구글 스튜디오나 외부 에디터를 켜둘 필요 없이, 로컬 PC에서 `start.bat` 하나만으로 독립 가동됩니다.
