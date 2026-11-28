"""LLM-backed AI-first semantic intent & theme router (`backend/services/chat/intent_router.py`).

Reasons semantically about natural Korean queries before falling back to `scope_clarification`
or raw descriptive-clause matching:
1. Maps semantically matching queries onto the 4 core catalog themes (`catalog_theme`).
2. Translates situational / descriptive queries into normalized industry themes, 1-sentence
   theme rationales, concrete KRX/DART `searchHints`, and alternative industry axes (`altAxes`).
3. Routes financial concepts, market briefs, and casual utterances cleanly while keeping all
   company/fact selection strictly inside deterministic downstream verification.
"""
from __future__ import annotations

import asyncio
import re
import time
from typing import Any

from backend.adapters.catalog import THEMES
from backend.core.execution_trace import record_trace_step
from backend.llm.generation import generate_response
from backend.llm.turn_output import read_json, validate_intent_route
from backend.services.chat.context_resolver import resolve_catalog_theme_explore
from backend.services.chat.question_scope import business_topic
from backend.services.chat.term_glossary import resolve_concept_entry


_ROUTER_TIMEOUT_SECONDS = 12.0
_FORBIDDEN_HINT = re.compile(
    r"(?:(?<!\d)\d{6}(?!\d)|추천|매수|매도|수혜주|대장주|테마주|관련주|상한가|목표가|급등)"
)
_THEMES_BY_ID = {str(theme["id"]): theme for theme in THEMES if theme.get("id")}


def _catalog_theme_summary() -> list[dict[str, str]]:
    return [
        {
            "id": str(theme["id"]),
            "name": str(theme.get("name") or ""),
            "description": str(theme.get("description") or ""),
        }
        for theme in THEMES
        if theme.get("id")
    ]


def _clean_search_hints(raw_hints: Any, topic: str) -> list[str]:
    if not isinstance(raw_hints, list):
        return []
    seen = {topic.replace(" ", "").casefold()}
    cleaned: list[str] = []
    for item in raw_hints:
        if not isinstance(item, str):
            continue
        term = business_topic(" ".join(item.split()).strip(" ,.·\"'"))
        key = term.replace(" ", "").casefold()
        if not 2 <= len(term) <= 20 or key in seen or _FORBIDDEN_HINT.search(term):
            continue
        seen.add(key)
        cleaned.append(term)
        if len(cleaned) >= 5:
            break
    return cleaned


def _clean_rationale(raw_value: Any) -> str:
    if not isinstance(raw_value, str):
        return ""
    text = " ".join(raw_value.split()).strip()
    if not text or len(text) > 240 or _FORBIDDEN_HINT.search(text):
        return ""
    return text


def _clean_alt_axes(raw_axes: Any, primary_topic: str, *, listed_only: bool) -> list[dict[str, Any]]:
    if not isinstance(raw_axes, list):
        return []
    seen_topics = {primary_topic.replace(" ", "").casefold()}
    cleaned: list[dict[str, Any]] = []
    for item in raw_axes:
        if not isinstance(item, dict):
            continue
        axis_topic = business_topic(" ".join(str(item.get("topic") or "").split()).strip(" ,.·\"'"))
        key = axis_topic.replace(" ", "").casefold()
        if not 2 <= len(axis_topic) <= 26 or key in seen_topics or _FORBIDDEN_HINT.search(axis_topic):
            continue
        hints = _clean_search_hints(item.get("searchHints"), axis_topic)
        raw_label = " ".join(str(item.get("label") or "").split()).strip()
        label = raw_label if (2 <= len(raw_label) <= 32 and not _FORBIDDEN_HINT.search(raw_label)) else f"{axis_topic} 상장사 보기"
        effective_msg = (
            f"{axis_topic} 관련 국내 상장사 알려줘" if listed_only else f"{axis_topic} 관련 기업 알려줘"
        )
        seen_topics.add(key)
        cleaned.append({
            "topic": axis_topic,
            "role": "direct",
            "listedOnly": listed_only,
            "searchHints": hints,
            "label": label,
            "effectiveMessage": effective_msg,
        })
        if len(cleaned) >= 2:
            break
    return cleaned


async def infer_ambiguous_intent(
    message: str,
    context: dict[str, Any],
    history: list[dict[str, Any]],
    baseline: dict[str, Any],
    *,
    routing_reason: str = "scope_clarification",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Use Gemini/Groq AI-first semantic reasoning for ambiguous or descriptive queries."""
    baseline_mode = str(baseline.get("responseMode") or "")
    baseline_intent = str(baseline.get("intent") or "")
    if baseline_mode not in {"scope_clarification", "industry_discovery"} and baseline_intent != "broad_theme":
        return baseline, {}

    text_clean = (message or "").strip().strip("\"'“”‘’「」『』").strip()
    if not text_clean:
        return baseline, {}

    recent_turns = [
        {"role": item.get("role"), "content": str(item.get("content") or "")[:160]}
        for item in (history or [])[-4:]
        if item.get("role") in {"user", "assistant"} and item.get("content")
    ]
    payload = {
        "question": text_clean,
        "hasActiveCompany": bool(context.get("companyIds")),
        "catalogThemes": _catalog_theme_summary(),
        "recentTurns": recent_turns,
    }
    t0 = time.monotonic()
    try:
        result = await asyncio.wait_for(
            generate_response(text_clean, "intent_route", False, {"intentRouting": payload}),
            timeout=_ROUTER_TIMEOUT_SECONDS,
        ) or {}
    except asyncio.TimeoutError:
        record_trace_step(
            stage="intent_route",
            module="backend.services.chat.intent_router.infer_ambiguous_intent",
            title="AI 의도·테마 추론 (Semantic Router)",
            status="warning",
            summary=f"의도 추론 타임아웃 ({_ROUTER_TIMEOUT_SECONDS}초) → 기존 규칙 유지",
            error="timeout",
            detail={"routingReason": routing_reason},
            duration_ms=int((time.monotonic() - t0) * 1000),
        )
        return baseline, {"outcome": "timeout"}
    except Exception as exc:
        record_trace_step(
            stage="intent_route",
            module="backend.services.chat.intent_router.infer_ambiguous_intent",
            title="AI 의도·테마 추론 (Semantic Router)",
            status="error",
            summary=f"의도 추론 예외 ({type(exc).__name__}) → 기존 규칙 유지",
            error=type(exc).__name__,
            detail={"routingReason": routing_reason},
            duration_ms=int((time.monotonic() - t0) * 1000),
        )
        return baseline, {"outcome": "error"}

    elapsed_ms = int((time.monotonic() - t0) * 1000)
    raw_text = str(result.get("text") or "").strip()
    provider = str(result.get("provider") or result.get("mode") or "unavailable")
    if not raw_text:
        record_trace_step(
            stage="intent_route",
            module="backend.services.chat.intent_router.infer_ambiguous_intent",
            title="AI 의도·테마 추론 (Semantic Router)",
            status="skipped" if provider in {"unavailable", "missing_api_key"} else "warning",
            summary=f"LLM 응답 없음 ({provider}) → 기존 규칙 유지",
            detail={"provider": provider, "mode": result.get("mode"), "routingReason": routing_reason},
            error="" if provider in {"unavailable", "missing_api_key"} else provider,
            duration_ms=elapsed_ms,
        )
        return baseline, {"outcome": provider}

    findings = validate_intent_route(raw_text, question=text_clean)
    if findings:
        record_trace_step(
            stage="intent_route",
            module="backend.services.chat.intent_router.infer_ambiguous_intent",
            title="AI 의도·테마 추론 (Semantic Router)",
            status="warning",
            summary=f"추론 JSON 검증 실패 ({', '.join(findings)}) → 기존 규칙 유지",
            detail={"provider": provider, "findings": findings, "routingReason": routing_reason},
            error=",".join(findings),
            duration_ms=elapsed_ms,
        )
        return baseline, {"outcome": "invalid_intent_route", "findings": findings}

    decision = read_json(raw_text)
    route = str(decision["route"])
    anchor_span = " ".join(str(decision.get("anchorSpan") or "").split()).strip()
    rationale = _clean_rationale(decision.get("themeRationale"))

    if route == "catalog_theme":
        theme_id = str(decision.get("catalogThemeId") or "").strip()
        theme_obj = _THEMES_BY_ID.get(theme_id)
        if not theme_obj:
            return baseline, {"outcome": "unknown_catalog_theme"}
        explored = resolve_catalog_theme_explore(
            theme_id,
            text_clean,
            context,
            theme_rationale=rationale,
        )
        record_trace_step(
            stage="intent_route",
            module="backend.services.chat.intent_router.infer_ambiguous_intent",
            title="AI 의도·테마 추론 (Semantic Router)",
            status="ok",
            summary=f"AI 추론 → 핵심 테마 매칭 ({theme_obj['name']})",
            detail={
                "provider": provider,
                "route": route,
                "routingReason": routing_reason,
                "catalogThemeId": theme_id,
                "anchorSpan": anchor_span,
                "themeRationale": rationale,
            },
            duration_ms=elapsed_ms,
        )
        return explored, {"outcome": route, "provider": provider, "catalogThemeId": theme_id}

    if route == "industry_discovery":
        topic = business_topic(" ".join(str(decision.get("topic") or "").split()).strip(" ,.·\"'"))
        if not topic or _FORBIDDEN_HINT.search(topic):
            record_trace_step(
                stage="intent_route",
                module="backend.services.chat.intent_router.infer_ambiguous_intent",
                title="AI 의도·테마 추론 (Semantic Router)",
                status="warning",
                summary="추론된 주제가 비어 있거나 금지어 포함 → 기존 규칙 유지",
                detail={"provider": provider, "decision": decision, "routingReason": routing_reason},
                duration_ms=elapsed_ms,
            )
            return baseline, {"outcome": "rejected_topic"}

        prior_disc = baseline.get("industryDiscovery") if baseline_mode == "industry_discovery" else {}
        prior_disc = prior_disc if isinstance(prior_disc, dict) else {}

        role = str(decision.get("role") or "direct")
        if role == "direct" and prior_disc.get("explicitRole") and prior_disc.get("role") not in {None, "direct"}:
            role = str(prior_disc["role"])
        listed_only = bool(decision.get("listedOnly", prior_disc.get("listedOnly", True)))
        own_production = bool(decision.get("ownProduction", prior_disc.get("ownProduction", False))) and role == "manufacturing"
        hints = _clean_search_hints(decision.get("searchHints"), topic)
        alt_axes = _clean_alt_axes(decision.get("altAxes"), topic, listed_only=listed_only)

        discovery_req: dict[str, Any] = {
            "topic": topic,
            "role": role,
            "listedOnly": listed_only,
            "inferredByLlm": True,
        }
        if anchor_span:
            discovery_req["anchorSpan"] = anchor_span
        if rationale:
            discovery_req["themeRationale"] = rationale
        if role != "direct" or prior_disc.get("explicitRole"):
            discovery_req["explicitRole"] = True
        if own_production:
            discovery_req["ownProduction"] = True
        if prior_disc.get("region"):
            discovery_req["region"] = prior_disc["region"]
        if prior_disc.get("limit"):
            discovery_req["limit"] = prior_disc["limit"]
        if hints:
            discovery_req["searchHints"] = hints
        if alt_axes:
            discovery_req["altAxes"] = alt_axes

        record_trace_step(
            stage="intent_route",
            module="backend.services.chat.intent_router.infer_ambiguous_intent",
            title="AI 의도·테마 추론 (Semantic Router)",
            status="ok",
            summary=(
                f"AI 추론 → 기업 탐색 (주제='{topic}', role={role}, 힌트={len(hints)}건"
                + (f", 대안축={len(alt_axes)}개" if alt_axes else "")
                + ")"
            ),
            detail={
                "provider": provider,
                "route": route,
                "routingReason": routing_reason,
                "anchorSpan": anchor_span,
                "themeRationale": rationale,
                "discovery": discovery_req,
            },
            duration_ms=elapsed_ms,
        )
        return {
            **baseline,
            "intent": "general",
            "responseMode": "industry_discovery",
            "industryDiscovery": discovery_req,
            "effectiveMessage": text_clean,
        }, {"outcome": route, "provider": provider, "topic": topic}

    # Never downgrade an already-classified discovery or broad_theme query into scope_clarification.
    if (baseline_mode == "industry_discovery" or baseline_intent == "broad_theme") and route == "scope_clarification":
        record_trace_step(
            stage="intent_route",
            module="backend.services.chat.intent_router.infer_ambiguous_intent",
            title="AI 의도·테마 추론 (Semantic Router)",
            status="ok",
            summary="AI가 범위 확인을 제안했으나 기존 탐색 경로 유지",
            detail={"provider": provider, "route": route, "routingReason": routing_reason},
            duration_ms=elapsed_ms,
        )
        return baseline, {"outcome": "kept_baseline_discovery", "provider": provider}

    if route == "financial_concept":
        concept_info = resolve_concept_entry(text_clean, context)
        next_ctx = {
            **baseline.get("nextContext", context),
            "intent": "concept",
            "conceptKey": concept_info.get("conceptKey"),
            "pendingAction": concept_info.get("pendingAction"),
        }
        record_trace_step(
            stage="intent_route",
            module="backend.services.chat.intent_router.infer_ambiguous_intent",
            title="AI 의도·테마 추론 (Semantic Router)",
            status="ok",
            summary="AI 추론 → 금융 개념·원리 설명 (concept)",
            detail={"provider": provider, "route": route, "routingReason": routing_reason},
            duration_ms=elapsed_ms,
        )
        return {
            **baseline,
            "nextContext": next_ctx,
            "intent": "concept",
            "targetCompanyIds": [],
            "responseMode": "",
            "conceptInfo": concept_info,
            "effectiveMessage": text_clean,
        }, {"outcome": route, "provider": provider}

    if route in {"market_summary", "market_brief"}:
        next_ctx = {
            **baseline.get("nextContext", context),
            "themeId": None,
            "companyIds": [],
            "intent": route,
            "exploredCompanyIds": [],
            "previousExploredCompanyIds": [],
            "candidateExhausted": False,
            "pendingAction": {"type": "world_market_brief"} if route == "market_summary" else None,
        }
        record_trace_step(
            stage="intent_route",
            module="backend.services.chat.intent_router.infer_ambiguous_intent",
            title="AI 의도·테마 추론 (Semantic Router)",
            status="ok",
            summary=f"AI 추론 → 증시 시황 ({route})",
            detail={"provider": provider, "route": route, "routingReason": routing_reason},
            duration_ms=elapsed_ms,
        )
        return {
            **baseline,
            "nextContext": next_ctx,
            "intent": route,
            "targetThemeId": None,
            "targetCompanyIds": [],
            "responseMode": "",
            "effectiveMessage": text_clean,
        }, {"outcome": route, "provider": provider}

    if route == "casual_chat":
        record_trace_step(
            stage="intent_route",
            module="backend.services.chat.intent_router.infer_ambiguous_intent",
            title="AI 의도·테마 추론 (Semantic Router)",
            status="ok",
            summary="AI 추론 → 일상 대화 공감·브릿지 (casual_chat)",
            detail={"provider": provider, "route": route, "routingReason": routing_reason},
            duration_ms=elapsed_ms,
        )
        return {
            **baseline,
            "intent": "general",
            "responseMode": "out_of_scope",
            "scopeMentionedCompany": None,
            "inferredCasualChat": True,
        }, {"outcome": route, "provider": provider}

    record_trace_step(
        stage="intent_route",
        module="backend.services.chat.intent_router.infer_ambiguous_intent",
        title="AI 의도·테마 추론 (Semantic Router)",
        status="ok",
        summary="AI 추론 → 범위 확인 유지 (scope_clarification)",
        detail={"provider": provider, "route": route, "routingReason": routing_reason},
        duration_ms=elapsed_ms,
    )
    return baseline, {"outcome": "scope_clarification", "provider": provider}
