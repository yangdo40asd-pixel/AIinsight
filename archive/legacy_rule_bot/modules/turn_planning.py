"""Use a model to choose a supported follow-up for verified conversation targets."""
from __future__ import annotations

import re

from backend.adapters.catalog import COMPANIES
from backend.llm.generation import generate_response
from backend.llm.turn_output import read_json, validate_topic_plan, validate_turn_plan
from backend.services.chat.industry_context import INDUSTRY_FOCUS
from backend.services.finance.financial_periods import requested_periods


_SINGULAR_REFERENCE = re.compile(
    r"^(?:(?:그럼|그러면|근데|그런데)[,，]?\s+)?(?:그|이)\s*(?:회사|기업|종목)(?!\s*들)|^거기(?=는|가|도|의|\s)"
)


def pending_company_request(message: str, context: dict) -> str:
    selected = re.sub(r"[\s.?？!！]+", "", message).removesuffix("요").casefold()
    actions = context.get("pendingCompanyActions") or {}
    if not isinstance(actions, dict):
        return ""
    for company_id in context.get("companyIds") or []:
        company = COMPANIES.get(company_id) or {}
        action = actions.get(company_id)
        if isinstance(action, str) and (
            message == action or selected in {company.get("name", "").replace(" ", "").casefold(), company.get("ticker")}
        ):
            return action
    return ""


async def plan_contextual_turn(message: str, context: dict, history: list[dict], baseline: dict) -> tuple[dict, dict]:
    mode = baseline.get("responseMode", "")
    intent = baseline["intent"]
    discovery = baseline.get("industryDiscovery") or {}
    if discovery.get("background") and not discovery.get("relation") and discovery.get("action") not in {"filter", "reference"}:
        planning = {"topic": discovery["topic"], "background": discovery["background"]}
        result = await generate_response(message, "turn_plan", False, {"topicPlanning": planning}) or {}
        text = result.get("text", "")
        if text and not validate_topic_plan(text):
            decision = read_json(text)
            return {**baseline, "industryDiscovery": {**discovery, **decision}}, {"outcome": decision["relation"]}
        if discovery.get("defaultRelation") == "business":
            return {**baseline, "industryDiscovery": {**discovery, "relation": "business"}}, {
                "outcome": "explicit_sector", "providerMode": result.get("mode", "unavailable"),
            }
        return baseline, {"outcome": result.get("mode", "unavailable")}
    focus = context.get(INDUSTRY_FOCUS) or {}
    if (focus.get("request") and not discovery and mode in {"", "scope_clarification"}
            and intent in {"general", "clarify"} and not baseline.get("targetCompanyIds")
            and not baseline.get("unverifiedCompanyNames") and not requested_periods(message)
            and re.match(r"^(?:거기|그게|그건|그쪽|그럼|그러면|그중|그 중|이 중|방금|다른|또|추가|어디|뭐가|뭐뭐)", message.strip())):
        request = {"options": {"keep": ["unchanged"], "repeat_companies": ["current"], "more_companies": ["current"]},
                   "topic": focus["request"]["topic"]}
        result = await generate_response(message, "turn_plan", False, {"turnPlanning": request}) or {}
        text = result.get("text", "")
        if text and not validate_turn_plan(text, request):
            operation = read_json(text)["operation"]
            if operation != "keep":
                action = "more" if operation == "more_companies" else "filter" if focus.get("companies") else "search"
                return {**baseline, "intent": "general", "responseMode": "industry_discovery",
                        "industryDiscovery": {**focus["request"], "action": action}}, {"outcome": operation}
        return baseline, {"outcome": "keep"}
    # Exact commands and protected flows already have all the information needed.
    if (baseline.get("topicSwitched") or baseline.get("shortAck") or baseline.get("isCanvasExplicit")
            or baseline.get("effectiveMessage") or baseline.get("unverifiedCompanyNames")
            or requested_periods(message) or re.search(r"올해|작년|지난해|(?:이번|지난|직전|전)\s*분기|[1-4]\s*분기|반기|연간|누적", message)
            or intent not in {"general", "analyze", "compare", "clarify"}
            or mode not in {"", "scope_clarification", "company_news", "news_refresh"}):
        return baseline, {}

    active = [key for key in context.get("companyIds", ()) if key in COMPANIES and not COMPANIES[key].get("isVirtual")]
    previous = next((item for item in reversed(history) if item.get("role") == "assistant"), {})
    known_ids = [company.get("id") for company in previous.get("companies", [])]
    if len(active) not in (1, 2) or known_ids != active:
        return baseline, {}
    # Routing to a different named company or to a selected member of a pair
    # is already handled by entity resolution. A model cannot silently switch it.
    if baseline.get("targetCompanyIds") not in (None, [], active):
        return baseline, {}
    singular = len(active) == 2 and bool(_SINGULAR_REFERENCE.match(message))
    target = "selected" if singular else "both" if len(active) == 2 else "current"
    options = {"keep": ["unchanged"], "news": [target]}
    if context.get("companyNewsFocus") and previous.get("responseMode") in {"company_news", "news_refresh", "news_direct", "news_facts"}:
        options["refresh_news"] = [target]
    if mode in {"", "scope_clarification"} and len(active) == 1 and previous.get("resultId") and previous.get("financials"):
        options["explain_performance"] = [target]
    if mode in {"", "scope_clarification"} and target == "both" and context.get("intent") in {"compare", "summary"}:
        options["compare_profitability"] = [target]

    request = {
        "options": options,
        "companies": [COMPANIES[key]["name"] for key in active],
        "priorQuestion": str(previous.get("question") or "")[:420],
        "priorAnswer": "" if previous.get("attachments") else str(previous.get("content") or "")[:650],
        "previousTask": previous.get("responseMode") or previous.get("intent"),
        "existingTask": mode or intent,
        "needsClarification": bool(baseline.get("clarificationNeeded")),
    }
    decision_result = await generate_response(message, "turn_plan", False, {"turnPlanning": request})
    decision_result = decision_result or {}
    text = decision_result.get("text", "")
    operation = "keep"
    if text and not validate_turn_plan(text, request):
        operation = read_json(text)["operation"]
        metadata = {"outcome": operation, "provider": decision_result.get("provider", decision_result.get("mode"))}
    else:
        metadata = {"outcome": "invalid_turn_plan" if text else decision_result.get("mode", "unavailable")}

    if singular:
        actions = {}
        for key in active:
            name = COMPANIES[key]["name"]
            if operation in {"news", "refresh_news"}:
                actions[key] = f"{name} 최근 주요 소식 알려줘"
            else:
                actions[key] = _SINGULAR_REFERENCE.sub(name, message, count=1)
        return {
            **baseline, "intent": "clarify", "responseMode": "", "targetCompanyIds": [],
            "candidateCompanyIds": active, "clarificationNeeded": True, "companyActions": actions,
            "nextContext": {**context, "pendingAction": None, "pendingCompanyActions": actions},
        }, metadata
    if operation == "keep":
        return baseline, metadata
    if operation in {"news", "refresh_news"} and mode == "news_refresh":
        operation = "refresh_news"
        metadata["outcome"] = operation
    modes = {"news": "company_news", "refresh_news": "news_refresh",
             "explain_performance": "financial_change", "compare_profitability": "profitability"}
    decided_mode = modes[operation]
    decided_intent = "compare" if target == "both" else "analyze"
    theme_id = context.get("themeId") or COMPANIES[active[0]].get("themeId")
    return {
        **baseline,
        "intent": decided_intent,
        "responseMode": decided_mode,
        "targetThemeId": theme_id,
        "targetCompanyIds": active,
        "effectiveMessage": message,
        "preferredCanvasTab": "news" if operation in {"news", "refresh_news"} else "financials",
        "nextContext": {
            **baseline["nextContext"], "intent": decided_intent, "themeId": theme_id, "companyIds": active,
            "companyNewsFocus": decided_mode in {"company_news", "news_refresh"},
            "financialChangeFocus": decided_mode == "financial_change",
            "comparisonFocus": "profitability" if decided_mode == "profitability" else context.get("comparisonFocus"),
        },
    }, metadata
