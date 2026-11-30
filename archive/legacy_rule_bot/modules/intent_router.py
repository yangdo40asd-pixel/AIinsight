"""Resolve otherwise ambiguous chat turns before loading financial evidence."""
from __future__ import annotations

import re
import time
from typing import Any

from backend.core.execution_trace import record_trace_step
from backend.llm.generation import generate_response
from backend.llm.turn_output import (
    INTENT_ROUTE_MAX_CHARS, clean_intent_topic, intent_anchor_in_question, read_json, validate_intent_route,
)
from backend.services.chat.context_resolver import resolve_catalog_theme_explore
from backend.services.chat.industry_context import INDUSTRY_FOCUS
from backend.services.chat.question_scope import (
    business_topic, has_financial_subject, has_region_constraint, inferred_discovery_request,
)
from backend.services.chat.routing_policy import RoutingDecision, should_invoke_intent_router
from backend.services.chat.term_glossary import resolve_concept_entry
from backend.services.chat.topic_expander import clean_search_terms

_RETRYABLE_ROUTING_FAILURES = {"timeout", "rate_limited", "provider_error", "validation_rejected", "invalid_route"}
# Routing reasons whose rule-based topic is a descriptive clause rather than a searchable business.
_INTERPRETATION_REQUIRED = {"descriptive_discovery_topic", "situational_discovery"}
_COMPANY_TARGET = re.compile(r"기업|회사|업체|제조사|생산자|상장|종목|주식|관련주|테마주|관련\s*사업", re.I)
_MARKET_TARGET = re.compile(r"증시|시황|(?:주식|증권)\s*시장|(?:주요\s*)?지수|뉴욕장|코스피|코스닥", re.I)
_WORLD_TARGET = re.compile(r"세계|글로벌|해외|국내외|(?:각|여러)\s*(?:국가|나라)|각국|미국.{0,20}(?:유럽|아시아|한국)|국제", re.I)
_AXIS_SEPARATOR = re.compile(r"\s*(?:·|ㆍ)\s*|\s+(?:및|또는)\s+")


def _domain_key(topic: str) -> str:
    return re.sub(r"[\s·/-]+", "", topic or "").casefold()


def _unique_seeds(seeds: list, limit: int) -> list[str]:
    unique = {"".join(seed.split()).casefold(): seed.strip() for seed in seeds if isinstance(seed, str) and seed.strip()}
    return list(unique.values())[:limit]


def _domains_overlap(existing: dict, topic: str, hints: list[str]) -> bool:
    """Two domains overlap when one name contains the other or they share most search terms."""
    first, second = _domain_key(existing["topic"]), _domain_key(topic)
    if first == second or (min(len(first), len(second)) >= 3 and (first in second or second in first)):
        return True
    first_hints = {_domain_key(hint) for hint in existing.get("searchHints", ())} - {""}
    second_hints = {_domain_key(hint) for hint in hints} - {""}
    smaller = min(len(first_hints), len(second_hints))
    return bool(smaller) and len(first_hints & second_hints) * 2 >= smaller


def _clean_domains(raw_domains: object, *, listed_only: bool) -> list[dict]:
    """Merge overlapping model domains and keep at most three distinct business domains."""
    domains: list[dict] = []
    for item in raw_domains if isinstance(raw_domains, list) else ():
        if not isinstance(item, dict):
            continue
        topic = business_topic(clean_intent_topic(str(item.get("topic") or "")))
        if not 2 <= len(topic) <= 30:
            continue
        hints = list(clean_search_terms(item.get("searchHints"), topic))[:4]
        seeds = _unique_seeds(item.get("candidateSeeds") or [], 3) if listed_only else []
        purpose = " ".join(str(item.get("purpose") or "").split())[:120]
        existing = next((domain for domain in domains if _domains_overlap(domain, topic, hints)), None)
        if existing:
            existing["searchHints"] = list(dict.fromkeys([*existing["searchHints"], *hints]))[:4]
            if seeds:
                existing["candidateSeeds"] = _unique_seeds([*existing.get("candidateSeeds", ()), *seeds], 3)
            if purpose and not existing.get("purpose"):
                existing["purpose"] = purpose
            continue
        domain = {"topic": topic, "searchHints": hints}
        if purpose:
            domain["purpose"] = purpose
        if seeds:
            domain["candidateSeeds"] = seeds
        domains.append(domain)
        if len(domains) == 3:
            break
    return domains


def _clean_alt_axes(
    raw_axes: object, primary_topic: str, *, listed_only: bool, planned_topics: tuple[str, ...] = (),
) -> list[dict]:
    """Offer at most two follow-up axes that are not already searched in this turn."""
    seen = {_domain_key(primary_topic), *(_domain_key(topic) for topic in planned_topics)}
    axes: list[dict] = []
    for axis in raw_axes if isinstance(raw_axes, list) else ():
        if not isinstance(axis, dict):
            continue
        name = business_topic(clean_intent_topic(str(axis.get("topic") or "")))
        key = _domain_key(name)
        if not key or key in seen:
            continue
        seen.add(key)
        title = "국내 상장사" if listed_only else "관련 기업"
        entry = {
            "topic": name, "role": "direct", "listedOnly": listed_only,
            "searchHints": list(clean_search_terms(axis.get("searchHints"), name)),
            "label": f"{name} {'상장사' if listed_only else '기업'} 보기",
            "effectiveMessage": f"{name} {title} 알려줘",
        }
        if listed_only and (seeds := _unique_seeds(axis.get("candidateSeeds") or [], 4)):
            entry["candidateSeeds"] = seeds
        axes.append(entry)
        if len(axes) == 2:
            break
    return axes


def _apply_route(message: str, context: dict, baseline: dict, decision: dict) -> dict | None:
    route = decision["route"]
    next_context = dict(baseline.get("nextContext", context))
    if route == "catalog_theme" and _COMPANY_TARGET.search(message):
        if (baseline.get("industryDiscovery") or {}).get("explicitRole"):
            return None
        resolution = resolve_catalog_theme_explore(decision["catalogThemeId"], message, context)
        return {**resolution, "themeRationale": decision.get("themeRationale", "").strip()}
    if route == "industry_discovery" and _COMPANY_TARGET.search(message):
        anchor = " ".join(decision.get("anchorSpan", "").split())
        topic = business_topic(clean_intent_topic(decision["topic"]))
        request = inferred_discovery_request(
            message, topic, decision.get("role", "direct"), anchored=intent_anchor_in_question(message, anchor),
        )
        if not request or request.get("unsupported"):
            return None
        request["inferredByLlm"] = True
        # The router already chose a business axis from the user's situation.
        # Keep that context out of the prior rule-based event planner.
        request.pop("background", None)
        request.pop("defaultRelation", None)
        can_offer_axes = request["role"] == "direct" and not has_region_constraint(request) and not any(
            request.get(key) for key in ("explicitRole", "limit", "onlyMatching", "buyer")
        )
        additional_axes = decision.get("altAxes", [])
        if can_offer_axes and anchor and topic.replace(" ", "").casefold() not in re.sub(r"\s+", "", message).casefold():
            # A model may present several independent products as one sector.
            # Search one concrete axis and reserve the others as explicit choices.
            parts = [business_topic(part) for part in _AXIS_SEPARATOR.split(request["topic"])]
            if len(parts) > 1 and all(len(part) >= 2 for part in parts):
                request["topic"] = parts[0]
                additional_axes = [*additional_axes, *({"topic": part} for part in parts[1:])]
        hints = clean_search_terms(decision.get("searchHints"), request["topic"])
        if hints:
            request["searchHints"] = list(hints)
        if request["listedOnly"] and can_offer_axes and decision.get("candidateSeeds"):
            request["candidateSeeds"] = _unique_seeds(decision["candidateSeeds"], 6)
        if rationale := decision.get("themeRationale", "").strip():
            request["themeRationale"] = rationale
        if can_offer_axes:
            # Several concrete domains share one search budget; open requests only.
            domains = _clean_domains(decision.get("domains"), listed_only=request["listedOnly"])
            if len(domains) > 1:
                request["domains"] = domains
            axes = _clean_alt_axes(
                additional_axes, request["topic"], listed_only=request["listedOnly"],
                planned_topics=tuple(domain["topic"] for domain in request.get("domains", ())),
            )
            if axes:
                request["altAxes"] = axes
        return {**baseline, "intent": "general", "responseMode": route, "industryDiscovery": request,
                "effectiveMessage": message}
    if baseline.get("responseMode") == "industry_discovery":
        return None
    if route == "financial_concept" and has_financial_subject(message):
        concept = resolve_concept_entry(message, context)
        next_context.update(intent="concept", conceptKey=concept.get("conceptKey"),
                            pendingAction=concept.get("pendingAction"))
        next_context[INDUSTRY_FOCUS] = None
        return {**baseline, "nextContext": next_context, "intent": "concept", "responseMode": "",
                "conceptInfo": concept, "effectiveMessage": message}
    if route in {"market_summary", "market_brief"} and _MARKET_TARGET.search(message):
        if (route == "market_brief") != bool(_WORLD_TARGET.search(message)):
            return None
        next_context.update(themeId=None, companyIds=[], intent=route, exploredCompanyIds=[],
                            previousExploredCompanyIds=[], candidateExhausted=False,
                            pendingAction={"type": "world_market_brief"} if route == "market_summary" else None)
        next_context[INDUSTRY_FOCUS] = None
        return {**baseline, "nextContext": next_context, "intent": route, "responseMode": "",
                "topicSwitched": bool(context.get("companyIds") or context.get("themeId")),
                "effectiveMessage": message}
    if route == "casual_chat" and not has_financial_subject(message):
        return {**baseline, "responseMode": "out_of_scope", "inferredCasualChat": True}
    if route == "scope_clarification":
        return baseline
    return None


async def infer_ambiguous_intent(
    message: str, context: dict, baseline: dict, *, routing: RoutingDecision | None = None,
) -> tuple[dict, dict[str, Any]]:
    routing = routing or should_invoke_intent_router(message, baseline)
    if not routing.use_ai_router:
        return baseline, {}
    began = time.monotonic()
    provider = ""
    error = ""
    resolution = baseline
    status = "warning"
    try:
        result = await generate_response(message, "intent_route", False, {"intentRouting": True}) or {}
    except TimeoutError:
        outcome = "timeout"
        error = "TimeoutError"
    except Exception as exc:
        outcome = "provider_error"
        error = type(exc).__name__
    else:
        provider = str(result.get("provider") or "")
        raw = result.get("text") or ""
        if not raw:
            outcome = str(result.get("mode") or "unavailable")
            if not result:
                status = "skipped"
        elif validate_intent_route(raw, question=message):
            outcome = "invalid_route"
        else:
            decision = read_json(raw, max_length=INTENT_ROUTE_MAX_CHARS)
            candidate = _apply_route(message, context, baseline, decision)
            if candidate is None:
                outcome = "unbound_route"
            else:
                outcome = decision["route"]
                resolution = candidate
                status = "ok"

    metadata = {"outcome": outcome, "provider": provider}
    summary = "의도 추론 적용" if status == "ok" else "기존 질문 해석 유지"
    if outcome in _RETRYABLE_ROUTING_FAILURES:
        metadata["routingFailed"] = True
        if baseline.get("responseMode") == "scope_clarification":
            resolution = {**baseline, "responseMode": "intent_unavailable"}
            summary = "유효한 의도 추론 결과가 없어 재시도 안내"
        elif (routing.reason in _INTERPRETATION_REQUIRED and baseline.get("responseMode") == "industry_discovery"
              and isinstance(baseline.get("industryDiscovery"), dict)):
            # The literal clause is not a business topic; searching it would return unrelated companies.
            resolution = {**baseline, "industryDiscovery": {**baseline["industryDiscovery"], "routingFailed": True}}
            summary = "질문 해석 실패로 기업 조회 중단"
    if domains := (resolution.get("industryDiscovery") or {}).get("domains"):
        metadata["domains"] = [domain["topic"] for domain in domains]
    route_detail = dict(metadata)
    if seeds := (resolution.get("industryDiscovery") or {}).get("candidateSeeds"):
        route_detail["candidateSeeds"] = seeds
    record_trace_step(
        stage="intent_route", module=__name__ + ".infer_ambiguous_intent", title="AI 질문 의도 추론",
        status=status, summary=summary,
        detail=route_detail, error=(error or outcome) if status == "warning" else "",
        duration_ms=int((time.monotonic() - began) * 1000),
    )
    return resolution, metadata
