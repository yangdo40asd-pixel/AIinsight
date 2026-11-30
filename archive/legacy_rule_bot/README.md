# 구형 규칙 기반 챗봇 모듈·템플릿·테스트 백업 목록 (`archive/legacy_rule_bot`)

> 작성일: 2026-11-30  
> 사유: 계획 18(대화형 툴-유징 금융 리서치 에이전트 `backend/services/agent/*` 전면 전환) 완료에 따라, 현재 실행 경로에서 더 이상 호출되지 않는 구형 정규식·규칙 라우터 및 고정 템플릿 오케스트레이터와 해당 구형 테스트를 한 폴더(`archive/legacy_rule_bot/`)로 안전하게 분리 보관합니다.

이 폴더는 `scripts/verification/check_dependencies.py` 스캔 대상(`backend`, `db`, `frontend`, `scripts`, `tests`) 및 `unittest discover -s tests` 범위 바깥에 위치하므로 프로덕션 런타임·의존성 검사·자동 테스트에 영향을 주지 않습니다.

---

## 1. 백업된 구형 백엔드 모듈·템플릿 (`archive/legacy_rule_bot/modules/`)

| 백업 파일 경로 | 이전 원래 경로 | 분류 | 백업(분리) 사유 | 대체된 새 모듈 |
|---|---|---|---|---|
| `archive/legacy_rule_bot/modules/orchestrator_legacy.py` | `backend/services/chat/orchestrator.py` (구 2,110줄 본문 전체) | 구형 오케스트레이터·고정 템플릿 | 정규식 분기, `synthesize_dynamic_financial_answer`, `_company_news_reply`, `build_suggestions` 등 2,000줄 규모 구형 규칙 조합 엔진을 백업. 원 위치(`backend/services/chat/orchestrator.py`)는 새 엔진 위임용 얇은 진입점만 유지 | `backend/services/agent/engine.py`, `responder.py`, `tools.py`, `guard.py` |
| `archive/legacy_rule_bot/modules/context_resolver.py` | `backend/services/chat/context_resolver.py` | 구형 정규식 문맥·의도 해석기 | 정규식/키워드 기반 문맥·종목 추론과 `scope_clarification` 강제 분기를 담당하던 구형 라우터 | `backend/services/agent/planner.py`, `memory.py` |
| `archive/legacy_rule_bot/modules/intent_router.py` | `backend/services/chat/intent_router.py` | 구형 모호 의도 추론기 | `context_resolver` 실패 시 보조 호출되던 구형 1차 Semantic Router | `backend/services/agent/planner.py` (단일 LLM 대화 플래너) |
| `archive/legacy_rule_bot/modules/routing_policy.py` | `backend/services/chat/routing_policy.py` | 구형 라우팅 조건 정책 | 구형 `intent_router` 호출 여부를 판정하던 규칙 정책 모듈 | `backend/services/agent/planner.py` (4단계 범위 정책 통합) |
| `archive/legacy_rule_bot/modules/turn_planning.py` | `backend/services/chat/turn_planning.py` | 구형 후속 턴 플래너 | `unavailable_turn_operation` 등으로 빈번히 거절되던 구형 2차 턴 플래너 | `backend/services/agent/planner.py` + `memory.py` |
| `archive/legacy_rule_bot/modules/casual_bridge.py` | `backend/services/chat/casual_bridge.py` | 구형 일상 잡담 브릿지 | 일상 대화 시 강제 테마 연결을 시도하던 구형 브릿지 모듈 | `backend/services/agent/planner.py` (`casual` / `out_of_scope` 직접 응답) |

---

## 2. 백업된 구형 규칙·라우터 전용 테스트 (`archive/legacy_rule_bot/tests/`)

구형 `context_resolver`, `intent_router`, `routing_policy`, `turn_planning`, `casual_bridge`, 구형 `orchestrator` 내부 함수(`plan_evidence`, `synthesize_dynamic_financial_answer`, `_company_news_reply`, `build_suggestions`) 및 오프라인 정규식 분기에 의존하던 구형 테스트 30건입니다.

### 2-1. 단위 테스트 (`archive/legacy_rule_bot/tests/unit/`)

| 백업 파일 경로 | 이전 원래 경로 | 백업 사유 |
|---|---|---|
| `archive/legacy_rule_bot/tests/unit/test_answer_requirements.py` | `tests/unit/test_answer_requirements.py` | 구형 `context_resolver` 의존 |
| `archive/legacy_rule_bot/tests/unit/test_comparison_periods.py` | `tests/unit/test_comparison_periods.py` | 구형 `synthesize_dynamic_financial_answer` 템플릿 의존 |
| `archive/legacy_rule_bot/tests/unit/test_comparison_summary.py` | `tests/unit/test_comparison_summary.py` | 구형 `context_resolver` 의존 |
| `archive/legacy_rule_bot/tests/unit/test_plan08_term_intent.py` | `tests/unit/test_plan08_term_intent.py` | 구형 `context_resolver` 및 템플릿 의존 |
| `archive/legacy_rule_bot/tests/unit/test_plan14_discovery_units.py` | `tests/unit/test_plan14_discovery_units.py` | 구형 `context_resolver` 의존 |
| `archive/legacy_rule_bot/tests/unit/test_plan15_ai_first_routing.py` | `tests/unit/test_plan15_ai_first_routing.py` | 구형 `intent_router` / `routing_policy` 전용 테스트 |
| `archive/legacy_rule_bot/tests/unit/test_plan16_grounded_discovery.py` | `tests/unit/test_plan16_grounded_discovery.py` | 구형 `context_resolver` / `intent_router` / `routing_policy` / `turn_planning` 의존 |
| `archive/legacy_rule_bot/tests/unit/test_plan17_candidate_allocation_and_grounding.py` | `tests/unit/test_plan17_candidate_allocation_and_grounding.py` | 구형 `context_resolver` / `intent_router` / `routing_policy` 의존 |
| `archive/legacy_rule_bot/tests/unit/test_scope_guard_and_bridge.py` | `tests/unit/test_scope_guard_and_bridge.py` | 구형 `context_resolver` 의존 |

### 2-2. 통합 테스트 (`archive/legacy_rule_bot/tests/integration/`)

| 백업 파일 경로 | 이전 원래 경로 | 백업 사유 |
|---|---|---|
| `archive/legacy_rule_bot/tests/integration/test_chat_turn_planning.py` | `tests/integration/test_chat_turn_planning.py` | 구형 `turn_planning` / `_company_news_reply` / `context_resolver` 전용 테스트 |
| `archive/legacy_rule_bot/tests/integration/test_discovery_topic_and_claims.py` | `tests/integration/test_discovery_topic_and_claims.py` | 구형 `context_resolver` / `turn_planning` 의존 |
| `archive/legacy_rule_bot/tests/integration/test_grounded_narratives.py` | `tests/integration/test_grounded_narratives.py` | 구형 `context_resolver` 패치 의존 |
| `archive/legacy_rule_bot/tests/integration/test_industry_discovery.py` | `tests/integration/test_industry_discovery.py` | 구형 `context_resolver` 의존 |
| `archive/legacy_rule_bot/tests/integration/test_industry_followup.py` | `tests/integration/test_industry_followup.py` | 구형 `context_resolver` / `turn_planning` 의존 |
| `archive/legacy_rule_bot/tests/integration/test_market_brief.py` | `tests/integration/test_market_brief.py` | 구형 `context_resolver` 의존 |
| `archive/legacy_rule_bot/tests/integration/test_p01_integration.py` | `tests/integration/test_p01_integration.py` | 구형 `synthesize_dynamic_financial_answer` 의존 |
| `archive/legacy_rule_bot/tests/integration/test_partial_collection.py` | `tests/integration/test_partial_collection.py` | 구형 `synthesize_dynamic_financial_answer` 의존 |
| `archive/legacy_rule_bot/tests/integration/test_plan14_discovery_pipeline.py` | `tests/integration/test_plan14_discovery_pipeline.py` | 구형 `casual_bridge` / `intent_router` / `context_resolver` 전용 테스트 |
| `archive/legacy_rule_bot/tests/integration/test_plan15_theme_inference_e2e.py` | `tests/integration/test_plan15_theme_inference_e2e.py` | 구형 `intent_router` / `context_resolver` 전용 테스트 |
| `archive/legacy_rule_bot/tests/integration/test_plan08_attachments.py` | `tests/integration/test_plan08_attachments.py` | 구형 `orchestrator.plan_evidence` 패치 및 오프라인 규칙 분기 의존 |
| `archive/legacy_rule_bot/tests/integration/test_plan08_conversation_history.py` | `tests/integration/test_plan08_conversation_history.py` | 구형 `orchestrator` 오프라인 규칙 분기 의존 |
| `archive/legacy_rule_bot/tests/integration/test_plan08_review_fixes.py` | `tests/integration/test_plan08_review_fixes.py` | 구형 `orchestrator` 오프라인 규칙 분기 의존 |
| `archive/legacy_rule_bot/tests/integration/test_plan12_quote_scope.py` | `tests/integration/test_plan12_quote_scope.py` | 구형 `orchestrator.plan_evidence` 패치 의존 |

### 2-3. 시나리오 테스트 (`archive/legacy_rule_bot/tests/scenarios/`)

| 백업 파일 경로 | 이전 원래 경로 | 백업 사유 |
|---|---|---|
| `archive/legacy_rule_bot/tests/scenarios/test_comparison_context_chain.py` | `tests/scenarios/test_comparison_context_chain.py` | 구형 `context_resolver` 의존 |
| `archive/legacy_rule_bot/tests/scenarios/test_conversation_review_regressions.py` | `tests/scenarios/test_conversation_review_regressions.py` | 구형 `context_resolver` / `synthesize_dynamic_financial_answer` 의존 |
| `archive/legacy_rule_bot/tests/scenarios/test_follow_up_explore.py` | `tests/scenarios/test_follow_up_explore.py` | 구형 `context_resolver` / `build_suggestions` 의존 |
| `archive/legacy_rule_bot/tests/scenarios/test_plan09_flow.py` | `tests/scenarios/test_plan09_flow.py` | 구형 `context_resolver` / `_company_news_reply` 의존 |
| `archive/legacy_rule_bot/tests/scenarios/test_plans_01_to_06.py` | `tests/scenarios/test_plans_01_to_06.py` | 구형 `context_resolver` / `build_suggestions` / `synthesize_dynamic_financial_answer` 의존 |
| `archive/legacy_rule_bot/tests/scenarios/test_python_transition.py` | `tests/scenarios/test_python_transition.py` | 구형 `context_resolver` / `synthesize_dynamic_financial_answer` 의존 |
| `archive/legacy_rule_bot/tests/scenarios/test_p08_e2e_and_resilience.py` | `tests/scenarios/test_p08_e2e_and_resilience.py` | 구형 `orchestrator.plan_evidence` 패치 의존 |

---

## 3. 참고: 현재 활성 코드에서 여전히 공용 사용 중이어서 원위치에 유지한 모듈

아래 모듈들은 새 대화형 에이전트의 도구(`discover_companies`, `get_market_brief`), LLM 공용 프롬프트/검증기, 또는 프론트엔드 UI가 실제로 import하여 사용 중이므로 이동하지 않고 원위치에 유지했습니다.

| 유지된 파일 경로 | 현재 실제 사용처 |
|---|---|
| `backend/services/chat/orchestrator.py` | `backend/api/routes.py`, `frontend/components/chat_view.py` (내부는 `run_conversational_turn` 위임용 얇은 래퍼로 경량화) |
| `backend/services/chat/conversation_history.py` | `backend/services/agent/engine.py` (대화 제목 생성) |
| `backend/services/chat/industry_discovery.py` · `industry_answer.py` · `industry_context.py` · `article_actor_extractor.py` · `discovery_diagnostics.py` · `topic_expander.py` | `backend/services/agent/tools.py` (`discover_companies` 도구), `frontend/components/chat_view.py` |
| `backend/services/chat/browser_session.py` | `frontend/pages/chat_page.py` |
| `backend/services/chat/answer_presentation.py` · `answer_requirements.py` | `frontend/components/chat_view.py` (비교표·출처 분류·뉴스 카드 레이아웃) |
| `backend/services/chat/question_scope.py` · `scope_bridge.py` · `scope_guard.py` | `industry_discovery.py`, `industry_context.py`, `chat_view.py` (`WEATHER_FORECAST_URL`) |
| `backend/services/chat/answer_policy.py` · `concept_response.py` · `response_scope.py` · `term_glossary.py` | `backend/llm/response_prompt.py`, `backend/llm/answer_validation.py` |
| `backend/services/finance/company_roles.py` | `backend/services/finance/financial_service.py` |

---

## 4. 복구 방법 (필요 시)

1. 구형 모듈을 참고하거나 복구해야 할 경우 `archive/legacy_rule_bot/modules/`에서 위 표의 **이전 원래 경로**로 복사합니다.
2. 구형 `orchestrator.py` 전체 로직이 필요하면 `archive/legacy_rule_bot/modules/orchestrator_legacy.py`를 참고하면 됩니다.
