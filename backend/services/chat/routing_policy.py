"""Routing policy separating zero-LLM fast-paths from AI-first semantic intent routing.

Single responsibility: decide whether a user turn can safely complete on deterministic
fast-paths (explicit ticker/company lookup, exact 4-theme catalog query, greeting/meta,
accepted pending action, clear out-of-scope guard) or must invoke `intent_router` first
so free-form Korean situations and descriptive clauses are reasoned about semantically.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


# Korean predicate/adnominal modifier clauses inside an extracted discovery topic
# (e.g. '불 끄는 장비', '자영업자를 돕는 서비스', '탄소를 줄이는 기술') that rarely appear
# verbatim in KRX product registries and benefit from AI semantic normalization first.
_DESCRIPTIVE_CLAUSE_TOPIC = re.compile(
    r"(?:^|\s)[가-힣]{1,6}(?:는|하는|되는|필요한|부족한|어려운|힘든|줄이는|높이는|만드는)\s+[가-힣]"
)

# Conditional / situational clauses before generic theme/stock words
# (e.g. '날씨가 추워졌을때 살만한 테마주', '폭염이 심하면 볼만한 테마주')
_SITUATIONAL_THEME_CLAUSE = re.compile(
    r"(?:(?:었|았|였|하|되|내리|오르|심하|많|적|부족|춥|추워|덥|더워)[가-힣]{0,3}(?:을\s*때|을때|면|는데|니까|서)|때문에|영향으로)"
)


@dataclass(frozen=True)
class RoutingDecision:
    use_ai_router: bool
    reason: str


def is_descriptive_discovery_topic(topic: str) -> bool:
    """Return True when a regex-extracted topic is a descriptive verb/situation clause."""
    cleaned = " ".join((topic or "").split()).strip()
    if not cleaned:
        return False
    if _DESCRIPTIVE_CLAUSE_TOPIC.search(cleaned):
        return True
    # Very long multi-word raw clauses (4+ words) are usually natural-language descriptions
    return len(cleaned.split()) >= 4 and len(cleaned) >= 14


def should_invoke_intent_router(
    message: str,
    resolution: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> RoutingDecision:
    """Decide whether to route this turn through the AI-first semantic intent router."""
    text_clean = (message or "").strip()
    if not text_clean:
        return RoutingDecision(False, "empty_message")

    mode = str(resolution.get("responseMode") or "")
    if mode == "scope_clarification":
        return RoutingDecision(True, "scope_clarification")

    intent = str(resolution.get("intent") or "")
    if intent == "broad_theme" and not mode and _SITUATIONAL_THEME_CLAUSE.search(text_clean):
        return RoutingDecision(True, "situational_broad_theme")

    if mode == "industry_discovery":
        discovery = resolution.get("industryDiscovery") or {}
        if not isinstance(discovery, dict):
            return RoutingDecision(False, "fast_path")
        # Never intercept follow-up actions, already-hinted/inferred requests, or strict constraints.
        if (
            discovery.get("action")
            or discovery.get("inferredByLlm")
            or discovery.get("searchHints")
            or discovery.get("ownProduction")
            or discovery.get("onlyMatching")
            or discovery.get("buyer")
            or discovery.get("background")
            or discovery.get("unsupported")
        ):
            return RoutingDecision(False, "fast_path_discovery_constrained")
        topic = str(discovery.get("topic") or "")
        if is_descriptive_discovery_topic(topic):
            return RoutingDecision(True, "descriptive_discovery_topic")

    return RoutingDecision(False, "fast_path")
