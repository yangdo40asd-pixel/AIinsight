# 🏛️ 시스템 아키텍처 상세 명세 (System Architecture Specification)

## 1. 시스템 계층 구조 (Layered Architecture)

테마주 인사이트(Theme Insight)는 **3-Tier 클라이언트-서버-추론 엔진 아키텍처**로 구성되어 있습니다.

```
┌─────────────────────────────────────────────────────────────┐
│                       Client Layer                          │
│  React 19 SPA + Vite + Tailwind CSS v4 + Recharts SVG       │
│  [ChatMessageItem]  [CanvasPanel]  [SourceDrawer] [Docs]    │
└──────────────────────────────▲──────────────────────────────┘
                               │ JSON REST API
┌──────────────────────────────▼──────────────────────────────┐
│                    Application / Server Layer               │
│  Node.js Express + TSX Runtime (Port 3000)                  │
│  ├─ Context & Intent Resolution (contextResolver.ts)        │
│  ├─ Evidence Planning & Aggregation (evidencePlanner.ts)   │
│  ├─ In-Memory Fact & Quote Cache (5-minute TTL)             │
│  ├─ Dual-Tier Financial Synthesis (chatOrchestrator.ts)     │
│  └─ Excel / CSV Pivot Export Engine (/api/export/:id)       │
└──────────────────────────────▲──────────────────────────────┘
                               │ HTTPS API
┌──────────────────────────────▼──────────────────────────────┐
│                 External Services & Data Sources            │
│  ├─ Groq Cloud LPU (Llama-3.3-70B / Llama-3.1-8B-Instant)   │
│  ├─ Naver Mobile Stock API (Current Quote, Charts)          │
│  ├─ FnGuide Financial Database (4-Year Annual, 6-Quarter)   │
│  └─ Stock News & Disclosures API (Real Article URLs)        │
└─────────────────────────────────────────────────────────────┘
```

---

## 2. 대화 및 데이터 처리 시퀀스 (Interaction Sequence)

1. **질문 접수 (User Input):**
   - 사용자가 `"삼성SDI 영업이익 왜 줄었어?"` 또는 `"요즘 어떤 테마가 주목받고 있어?"` 입력.
   - 클라이언트에서 대화 이력(`history`)과 현재 활성 엔티티(`currentThemeId`, `currentCompanyId`)를 포함하여 `POST /api/chat` 호출.

2. **문맥 및 의도 판정 (Intent & Entity Resolution):**
   - `contextResolver.ts`에서 직전 턴의 대화 맥락과 현재 질문을 매칭.
   - 키워드 분석 및 정규식 규칙을 통해 엔티티(테마/기업)와 질의 유형(실적 원인, 밸류에이션, 비교, 테마 전망) 판정.

3. **팩트 수집 및 캐싱 (Evidence Planning & Fetching):**
   - `evidencePlanner.ts`가 종목 코드(예: 삼성SDI `006400`)에 대해 네이버 증권 시세, FnGuide 4개년 연간 실적, 6개 분기 실적, 최신 공시/뉴스를 병렬 호출.
   - 5분 TTL 인메모리 캐시를 통해 중복 네트워크 부하 방지 및 응답 속도 밀리초(ms) 단위 단축.

4. **하네스 기반 답변 합성 (Dual-Path Orchestration):**
   - **Path A (Groq LPU LLM):** 엄격한 시스템 프롬프트(마크다운 금지, 1문장 핵심 결론 + 2개 불릿 원인 요약)로 실시간 추론.
   - **Path B (결정론적 금융 규칙 안전망):** LLM 타임아웃, 토큰 초과 또는 API 오류 발생 시 실제 수치 팩트로부터 자동 조립.
   - 결과 텍스트 후처리: `**`, `*`, `###` 등 잔여 마크다운 잡음 강제 제거 및 정돈된 단락/불릿화.

5. **캔버스 상태 동기화 (Canvas Synchronization):**
   - 백엔드는 채팅 답변 메시지와 함께 고유 `resultId` 및 캔버스 데이터(차트 시계열, 연간/분기 실적 표, 원문 기사 링크, 밸류에이션 지표)를 번들링하여 반환.
   - 사용자가 "상세 캔버스 열기"를 누르면 해당 스냅샷이 우측 패널에 즉시 렌더링.

---

## 3. 핵심 엔드포인트 계약 (API Contract)

| 엔드포인트 | 메서드 | 설명 | 주요 파라미터 / 응답 |
| :--- | :--- | :--- | :--- |
| `/api/health` | `GET` | 서버 및 Groq LPU 연결 상태 진단 | `status`, `dataMode: 'live'\|'mock'`, `groqModel` |
| `/api/chat` | `POST` | 사용자 질의 처리 및 금융 팩트 합성 | `message`, `currentCompanyId`, `history` -> `AnswerPayload` |
| `/api/results/:resultId` | `GET` | 특정 분석 결과의 캔버스 데이터 조회 | `AnalysisResult` (시세, 차트, 연간/분기 실적, 뉴스) |
| `/api/export/:resultId` | `POST` | UTF-8 BOM 인코딩 엑셀/CSV 보고서 다운로드 | 정밀 피벗 테이블 및 전년 대비(YoY) 분석 포함 CSV |
| `/api/themes` | `GET` | 기본 테마 및 검증용 종목 카탈로그 | 전체 테마 목록 및 대표 종목 메타데이터 |
