# AGENTS.md — Finance Conversational UX Reference App

## Goal
이 프로젝트는 한국어 대화형 금융 UX의 참조 구현이다.
완성 목표는 자유로운 질문 → 핵심 답변 → 탐색·분석·평가 순환 →
선택적 상세 캔버스 → 주제 전환/새 채팅이다.

## Runtime
- Frontend: React + TypeScript (Vite)
- Backend: Node.js Express server (`server.ts`)
- Runtime LLM: Groq API only (`GROQ_API_KEY`, `GROQ_MODEL`)
- Do not add local inference or silent Gemini fallback.
- Secret keys are server-side only.

## Work Order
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

