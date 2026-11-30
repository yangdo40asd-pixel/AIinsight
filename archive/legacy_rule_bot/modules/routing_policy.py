"""Keep explicit requests on their existing paths and route descriptive subjects semantically."""
from __future__ import annotations

import re
from dataclasses import dataclass

from backend.services.chat.question_scope import has_region_constraint, scoped_request

PENDING_AXIS_CHOICES = "pendingAxisChoices"
_DESCRIPTIVE_CLAUSE = re.compile(
    r"(?:^|\s)[가-힣]{1,10}(?:는|된|운|은|필요한|부족한|줄인|힘든)\s+[가-힣A-Za-z0-9]"
    # A topic that ends in a benefit verb ("…을 돕는", "…을 줄여주는") names a purpose, not a product.
    r"|(?:^|\s)(?:돕는|해\s*주는|주는|막는|줄이는|높이는|개선하는|지원하는|해결하는|예방하는|진단하는|찾아주는|줄여주는|막아주는)$"
    # Particle + adnominal endings ("겨울철에 맞는", "불황에 강한") describe a condition, not a registry item.
    r"|[가-힣]{1,8}(?:을|를|에|에서|으로|로|과|와|이|가)\s+[가-힣]{1,6}(?:는|은|운|한|된)$"
)
_SITUATIONAL_THEME_CLAUSE = re.compile(
    r"(?:[가-힣]+(?:을\s*때|면|는데|니까)|[가-힣]{2,}\s+때|때문에|영향으로)"
    r"(?=\s|[,，.!?？！])"
)
_PROTECTED_DISCOVERY_FIELDS = (
    "action", "acceptedAxis", "inferredByLlm", "searchHints", "ownProduction",
    "onlyMatching", "buyer", "unsupported", "limit",
)


def _protected(request: dict) -> bool:
    return any(request.get(key) for key in _PROTECTED_DISCOVERY_FIELDS) or has_region_constraint(request)


@dataclass(frozen=True)
class RoutingDecision:
    use_ai_router: bool
    reason: str


def is_descriptive_discovery_topic(topic: str) -> bool:
    cleaned = " ".join(topic.split())
    return bool(_DESCRIPTIVE_CLAUSE.search(cleaned)) or (len(cleaned.split()) >= 4 and len(cleaned) >= 14)


def uses_listed_discovery_gate(request: dict) -> bool:
    return bool(
        request.get("listedOnly") and request.get("role") == "direct"
        and not request.get("explicitRole") and request.get("relation") != "event"
        and not _protected(request)
    )


def should_invoke_intent_router(
    message: str, resolution: dict, *, krx_direct_hits: int | None = None, krx_unavailable: bool = False,
) -> RoutingDecision:
    """Decide whether this turn needs the AI-first semantic router.

    ``krx_unavailable`` marks a turn whose listed-company directory failed to load, so a short
    open theme cannot be checked against registry products and is interpreted semantically instead.
    """
    mode = resolution.get("responseMode")
    situational_theme = resolution.get("intent") == "broad_theme" and not mode and _SITUATIONAL_THEME_CLAUSE.search(message)
    if mode not in {"scope_clarification", "industry_discovery"} and not situational_theme:
        return RoutingDecision(False, "fast_path")
    # A dropped small-talk lead-in ("요즘 날씨가 쌀쌀하네,") leaves one financial request, which is
    # routed like any other; a scope notice or a named company keeps the existing decision.
    _, notice = scoped_request(message)
    if (not message.strip() or notice
            or resolution.get("scopeMentionedCompany") or resolution.get("unverifiedCompanyNames")):
        return RoutingDecision(False, "existing_scope_decision")
    if situational_theme:
        return RoutingDecision(True, "situational_broad_theme")
    if mode == "scope_clarification":
        return RoutingDecision(True, "scope_clarification")
    request = resolution.get("industryDiscovery") or {}
    if request.get("relation") == "event" or _protected(request):
        return RoutingDecision(False, "protected_discovery")
    if is_descriptive_discovery_topic(str(request.get("topic") or "")):
        return RoutingDecision(True, "descriptive_discovery_topic")
    if uses_listed_discovery_gate(request):
        if request.get("background") and request.get("defaultRelation") != "business":
            return RoutingDecision(True, "situational_discovery")
        if krx_unavailable and request.get("defaultRelation") != "business":
            return RoutingDecision(True, "krx_unavailable_fallback")
        if krx_direct_hits == 0 and request.get("defaultRelation") != "business":
            return RoutingDecision(True, "krx_zero_direct_match")
    return RoutingDecision(False, "explicit_discovery")
