# 🎛️ 프롬프트 및 오케스트레이션 하네스 (Prompt & Orchestration Harness)

> **참고 설계 안내 · 2026-11-16:** 아래는 이전 생성·안전망 설계의 원문입니다. **“1문장 결론 + 2개 불릿” 고정 조립 규칙을 현재 모든 답변에 강제하지 않습니다.** 현재 목표는 질문의 난이도·분량·목적에 맞춘 설명이며, 예시·비유·카드도 필요할 때만 사용합니다.
> Groq 호출 성공, 검증 통과, 규칙 기반 대체 답변, 실제 사용자 품질 합격은 별개입니다. 예전 모델명·TS 구성·호출 흐름을 현재 코드의 완료 사실로 사용하지 않습니다.
> 현재 구현은 [기술 스택](../../design/tech-stack-and-architecture.md)·[시스템 아키텍처](../../design/system-architecture.md)·[DB 대조 보고서](../../design/현재_DB구조_및_GitHub대조_2026-11-16.md)를, 재개 순서와 답변 기준은 [계획09](../../plans/active/계획09_질문맞춤답변_UIUX_및_8개연속시나리오_검수.md)를 따릅니다.

---

## 1. 프롬프트 엔지니어링 vs 하네스 오케스트레이션

일반적인 프롬프트 엔지니어링이 "모델에게 말을 잘 거는 방법"이라면, **하네스 오케스트레이션(Harness Orchestration)**은 다음과 같은 시스템적 제어를 의미합니다:
1. 모델의 컨텍스트 윈도우에 주입되는 금융 팩트의 엄격한 선별 (Evidence Pruning).
2. 구조화된 출력 계약(Structured JSON Contract) 준수 강제.
3. 모델 추론 실패 시 즉각 가동되는 결정론적 2차 안전망(Deterministic Fallback).
4. 추론 결과물에 대한 결정론적 후처리(Sanitization & Formatting).

---

## 2. 2단계 하이브리드 합성 엔진 구조 (Two-Tier Hybrid Architecture)

```mermaid
flowchart TD
    Req[클라이언트 대화 요청] --> Plan[증거 수집 및 팩트 추출]
    Plan --> Check{Groq API Key 유효 & 네트워크 정상?}
    
    Check -->|Yes| LLMCall[Groq LPU LLM 호출\nllama-3.3-70b-versatile]
    Check -->|No| RuleGen[자체 금융 규칙 합성 엔진\nDeterministic Rule Engine]
    
    LLMCall --> Success{추론 성공 & 유효한 응답?}
    Success -->|Yes| Sanitizer[마크다운 잡음 제거 & 포맷팅 필터]
    Success -->|No (Timeout, Error)| RuleGen
    
    RuleGen --> Assemble[1문장 핵심 결론 + 2개 불릿 원인 요약 조립]
    Sanitizer --> Out[AnswerPayload 반환]
    Assemble --> Out
```

---

## 3. 프롬프트 하네스 설계 원칙 (Prompt Design Rules)

### 3.1. 시스템 프롬프트(System Instructions) 필수 제약 조건
* **마크다운 기호 사용 엄격 금지:** `**굵은글씨**`, `### 헤더`, `_기울임_`을 사용하지 말 것을 명시.
* **단락 구조 제어:**
  1. **첫 번째 단락 (결론):** 사용자의 핵심 질문에 직답하는 1~2문장의 명확한 요약.
  2. **두 번째 단락 (근거 불릿):** `• ` 기호로 시작하는 2~3개의 간결한 이유 및 수치 팩트.
* **사실 기반(Fact-Grounded):** 시스템 프롬프트와 함께 전달된 주가, 실적 수치, 뉴스 헤드라인 이외의 정보를 절대 상상하여 적지 않음.

### 3.2. 후처리 살균 하네스 (Post-Processing Sanitizer)
모델이 만에 하나 마크다운 기호를 출력하더라도 최종 사용자 UI에 노출되지 않도록 서버사이드에서 다음 정규식 필터링을 수행합니다:

```typescript
function cleanMarkdown(text: string): string {
  return text
    .replace(/\*\*(.*?)\*\*/g, '$1') // 볼드 제거
    .replace(/\*(.*?)\*/g, '$1')     // 이탤릭 제거
    .replace(/#{1,6}\s+/g, '')       // 마크다운 헤더 기호 제거
    .replace(/`{1,3}(.*?)`{1,3}/g, '$1') // 인라인 코드블록 제거
    .trim();
}
```

---

## 4. 결정론적 규칙 엔진 (Deterministic Rule Engine) 세부 로직

네트워크 장애나 외부 AI API의 일시적 장애 발생 시에도 서비스가 멈추거나 가짜 응답을 내놓지 않고, 수집된 재무 데이터(매출액, 영업이익률, 증감률)를 바탕으로 신뢰도 높은 금융 분석 문장을 즉시 합성합니다:

1. **실적 변동 분석:**
   - 최근 분기 영업이익률 급락/급등 시: `매출 변동폭(YoY/QoQ)` 및 `영업손익 적자전환/흑자전환` 여부를 자동 판별.
2. **원인 매핑:**
   - 수집된 최근 뉴스 공시의 핵심 키워드(예: "전기차 캐즘", "북미 팹 슬로우다운", "ESS 전환")를 결합하여 불릿 포인트로 조립.
3. **완결성 보장:**
   - 캔버스 패널을 열지 않더라도 대화창만으로 핵심 수치와 경영 원인을 명확히 파악할 수 있도록 문장을 완결하여 반환합니다.
