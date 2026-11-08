# AGENTS.md — Finance Conversational UX Reference App

## Goal
이 프로젝트는 한국어 대화형 금융 UX의 참조 구현이다.
완성 목표는 자유로운 질문 → 핵심 답변 → 탐색·분석·평가 순환 →
선택적 상세 캔버스 → 주제 전환/새 채팅이다.

## Runtime & Stack Boundaries
- **기본 제품 실행 경로 (Primary Python Stack):** Python + NiceGUI 프론트엔드 + FastAPI 백엔드 (`main.py`, 기본 포트 `8080`, 실행 스크립트 `run_nicegui.bat`)
  - 필수 자동 검증: `python3 -m unittest discover -s tests -p "*.py" -v` (전체 346개 단위·계약·통합·시나리오 회귀 테스트)
- **보조/참조 실행 경로 (Node.js · React Reference Stack):** React + TypeScript (Vite) 프론트엔드 + Node.js Express 서버 (`server.ts`, 포트 `3000`, 실행 스크립트 `start.bat`)
  - AI Studio 웹 프리뷰 및 참조 UI 호환용으로 보존하며 임의 삭제하지 않는다 (`npm run lint`, `npm run build`로 별도 점검하며 Python 합격과 혼동하지 않는다).
- **데이터 수집 경계:** 시세·연간/분기 재무·뉴스 수집은 **네이버 증권 조회 경로**를 기본으로 하며, 연간 확정 실적의 연결/별도(`CFS/OFS`) 기준 확인에만 선택적 **OpenDART 주요계정 원금액 대조**(`dart_basis.py`)를 사용한다. 거래소(KRX) 직접 실시간 체결 스트리밍이나 DART 수치 교체를 보장한다고 허위 표기하지 않는다.
- **Runtime LLM:** Groq API only (`GROQ_API_KEY`, `GROQ_MODEL`)
- Do not add local inference or silent Gemini fallback.
- Secret keys are server-side only.

## Work Order
0. **현재 작업 계획 확인:** 작업 착수 전 [docs/계획/README.md](docs/계획/README.md) 및 docs/계획/현재/ 하위 우선순위별 계획서([계획01(1순위)](docs/계획/현재/계획01_의도분류_뉴스수집_및_답변생성엔진_정상화.md) ~ [계획06(6순위)](docs/계획/현재/계획06_후속추가탐색_비상장사차단_및_3줄요약_문맥정비.md))를 먼저 읽는다.
1. 관련 PRD·현재 코드·테스트를 먼저 읽는다.
2. 한 단계의 요구사항과 변경 대상을 제시한다.
3. 필요한 코드만 작게 수정한다.
4. 타입검사·단위·계약·E2E 순으로 검증한다.
5. 실제 테스트 결과를 기록한 뒤 다음 단계로 넘어간다.

## Invariants
- 사용자의 질문에 직접 답한다.
- 종합 평가 질문에 데이터 두 숫자만 반환하지 않는다.
- 앞선 대화의 기업·테마·기간을 잘못 바꾸지 않는다.
- 답변 근거가 없는 숫자·기사·URL을 지어내지 않는다.
- 뉴스 검색 결과의 snippet을 원문 전체로 취급하지 않는다.
- 실제 API 오류를 Mock 성공으로 숨기지 않는다.
- resultId의 근거가 다른 기업 데이터로 바뀌지 않는다.
- 내부 프롬프트·placeholder·검증 메시지를 UI에 출력하지 않는다.
- 같은 사용자 턴에 중복 답변을 생성/렌더링하지 않는다.
- 캔버스가 닫혀 있어도 채팅 답변은 의미상 완결되어야 한다.

## Scope & Git Branch Policy
- 요구하지 않은 기능·복잡한 라이브러리를 임의 추가하지 않는다.
- 기존 컴포넌트를 가능한 한 재사용한다.
- 모델 호출 횟수 증가는 비용·지연 측정과 함께 정당화한다.
- **Git 브랜치 규칙:** 모든 작업과 푸시는 `main`이 아닌 **내 브랜치(`develop`)에만** 올린다 (`git push origin develop`). `main` 브랜치에 직접 푸시하지 않는다.
- **DB 경계:** MariaDB 물리 구축 및 관리는 외부 파트(`dbsrl` 브랜치) 작업이므로, 우리 작업은 인메모리 폴백 및 추상 인터페이스 연동을 유지한다.

