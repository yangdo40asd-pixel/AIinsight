"""Keep explicit requests on their existing paths and route descriptive subjects semantically."""
from __future__ import annotations

import re
from dataclasses import dataclass

from backend.services.chat.question_scope import scoped_request

PENDING_AXIS_CHOICES = "pendingAxisChoices"
_DESCRIPTIVE_CLAUSE = re.compile(
    r"(?:^|\s)[가-힣]{1,10}(?:는|된|필요한|부족한|줄인|힘든)\s+[가-힣A-Za-z0-9]"
)
_SITUATIONAL_THEME_CLAUSE = re.compile(
    r"(?:[가-힣]+(?:을\s*때|면|는데|니까)|[가-힣]{2,}\s+때|때문에|영향으로)"
    r"(?=\s|[,，.!?？！])"
)
_PROTECTED_DISCOVERY_FIELDS = (
    "action", "acceptedAxis", "inferredByLlm", "searchHints", "ownProduction",
    "onlyMatching", "buyer", "unsupported", "region", "limit",
)


@dataclass(frozen=True)
class RoutingDecision:
    use_ai_router: bool
    reason: str


def is_descriptive_discovery_topic(topic: str) -> bool:
    cleaned = " ".join(topic.split())
    return bool(_DESCRIPTIVE_CLAUSE.search(cleaned)) or (len(cleaned.split()) >= 4 and len(cleaned) >= 14)


def should_invoke_intent_router(message: str, resolution: dict) -> RoutingDecision:
    mode = resolution.get("responseMode")
    situational_theme = resolution.get("intent") == "broad_theme" and not mode and _SITUATIONAL_THEME_CLAUSE.search(message)
    if mode not in {"scope_clarification", "industry_discovery"} and not situational_theme:
        return RoutingDecision(False, "fast_path")
    effective, notice = scoped_request(message)
    if (not message.strip() or notice or effective != message
            or resolution.get("scopeMentionedCompany") or resolution.get("unverifiedCompanyNames")):
        return RoutingDecision(False, "existing_scope_decision")
    if situational_theme:
        return RoutingDecision(True, "situational_broad_theme")
    if mode == "scope_clarification":
        return RoutingDecision(True, "scope_clarification")
    request = resolution.get("industryDiscovery") or {}
    if any(request.get(key) for key in _PROTECTED_DISCOVERY_FIELDS):
        return RoutingDecision(False, "protected_discovery")
    if is_descriptive_discovery_topic(str(request.get("topic") or "")):
        return RoutingDecision(True, "descriptive_discovery_topic")
    return RoutingDecision(False, "explicit_discovery")
