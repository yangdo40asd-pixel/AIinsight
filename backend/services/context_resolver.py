"""
Multi-turn Conversation Context Resolver & Intent Classifier.
Ports `server/conversation/contextResolver.ts` to Python.
"""
from __future__ import annotations
from typing import Any, Dict, List, Optional
from backend.adapters.catalog import THEMES, COMPANIES_LIST as COMPANIES

THEME_SYNONYMS: Dict[str, List[str]] = {
    "semiconductor": ["반도체", "ai 반도체", "ai반도체", "hbm", "칩", "파운드리", "메모리"],
    "robotics": ["로봇", "휴머노이드", "자동화", "스마트팩토리", "협동로봇", "감속기"],
    "secondary-battery": ["2차전지", "이차전지", "배터리", "양극재", "전고체", "전기차", "ess"],
    "power-infra": ["전력", "전력설비", "변압기", "전력망", "송배전", "차단기", "그리드"],
}

COMPANY_SYNONYMS: Dict[str, List[str]] = {
    "samsung-elec": ["삼성전자", "삼전", "005930"],
    "sk-hynix": ["sk하이닉스", "하이닉스", "000660"],
    "hanmi-semi": ["한미반도체", "042700"],
    "hanbit-semi": ["한빛반도체", "네오세미텍"],
    "saerom-equip": ["새롬장비"],
    "doosan-robotics": ["두산로보틱스", "454910"],
    "rainbow-robotics": ["레인보우로보틱스", "277810"],
    "lg-energy-solution": ["lg에너지솔루션", "lg엔솔", "엘지엔솔", "373220"],
    "ecopro-bm": ["에코프로비엠", "247540"],
    "hd-hyundai-electric": ["hd현대일렉트릭", "현대일렉트릭", "267260"],
    "ls-electric": ["ls일렉트릭", "ls electric", "010120"],
}


def resolve_context(message: str, current_context: Dict[str, Any]) -> Dict[str, Any]:
    msg = (message or "").strip()
    msg_lower = msg.lower()

    has_price_keyword = any(
        w in msg_lower
        for w in ["주가", "시세", "현재가", "얼마", "시가총액", "시총", "per", "pbr", "벨류", "밸류", "차트", "등락", "오르", "내리"]
    )
    has_fin_keyword = any(
        w in msg_lower
        for w in ["실적", "재무", "매출", "영업이익", "순이익", "마진", "이익률", "성장", "추이", "어닝", "적자", "흑자"]
    )
    has_news_keyword = any(
        w in msg_lower for w in ["뉴스", "기사", "이슈", "공시", "수주", "소식", "최근", "모멘텀", "호재", "악재"]
    )

    preferred_canvas_tab: str = "financials"
    if has_price_keyword and not has_fin_keyword:
        preferred_canvas_tab = "price"
    elif has_news_keyword and not has_fin_keyword and not has_price_keyword:
        preferred_canvas_tab = "news"
    elif has_fin_keyword:
        preferred_canvas_tab = "financials"
    elif has_price_keyword:
        preferred_canvas_tab = "price"

    matched_theme = None
    for t in THEMES:
        tid = t["id"]
        synonyms = THEME_SYNONYMS.get(tid, [])
        if (
            t["name"].lower() in msg_lower
            or tid.lower() in msg_lower
            or any(k in msg_lower for k in synonyms)
            or any(len(w) >= 2 and w in msg_lower for w in t["name"].lower().split(" "))
        ):
            matched_theme = t
            break

    matched_companies: List[Dict[str, Any]] = []
    for c in COMPANIES:
        cid = c["id"]
        synonyms = COMPANY_SYNONYMS.get(cid, [])
        if (
            c["name"].lower() in msg_lower
            or cid.lower() in msg_lower
            or any(s in msg_lower for s in synonyms)
        ):
            matched_companies.append(c)

    matched_company = matched_companies[0] if matched_companies else None

    is_compare_keyword = any(
        w in msg_lower for w in ["비교", "어느", "누가", "vs", "차이", "경쟁", "대비", "양사", "두 기업", "둘 중"]
    )
    is_evaluate_keyword = any(
        w in msg_lower
        for w in ["평가", "어때", "괜찮", "전망", "투자", "매력", "결론", "의견", "생각", "판단", "살까", "사도", "좋을까", "어떨까", "요약", "정리"]
    )
    is_analyze_keyword = any(
        w in msg_lower
        for w in [
            "실적", "재무", "매출", "영업이익", "수익성", "성장", "뉴스", "추이", "이유", "원인", "왜",
            "분석", "주가", "시세", "현재가", "얼마", "시총", "시가총액", "per", "pbr", "roe", "부채",
            "배당", "모멘텀", "리스크",
        ]
    )
    is_theme_keyword = any(
        w in msg_lower
        for w in ["테마", "관련주", "종목", "목록", "추천", "어떤 기업", "대표주", "대장주", "섹터", "산업"]
    )

    next_context = dict(current_context)
    topic_switched = False

    if len(matched_companies) >= 2:
        c1, c2 = matched_companies[0], matched_companies[1]
        next_context["themeId"] = c1["themeId"]
        next_context["companyIds"] = [c1["id"], c2["id"]]
        next_context["intent"] = "compare"
        return {
            "nextContext": next_context,
            "intent": "compare",
            "targetThemeId": c1["themeId"],
            "targetCompanyIds": [c1["id"], c2["id"]],
            "topicSwitched": True,
            "preferredCanvasTab": preferred_canvas_tab,
        }

    if matched_company:
        if current_context.get("themeId") and current_context.get("themeId") != matched_company["themeId"]:
            topic_switched = True
        next_context["themeId"] = matched_company["themeId"]

        if is_compare_keyword:
            prev_ids = [cid for cid in (current_context.get("companyIds") or []) if cid != matched_company["id"]]
            if prev_ids:
                peer_id = prev_ids[0]
            else:
                peers = [
                    c for c in COMPANIES
                    if c["themeId"] == matched_company["themeId"] and c["id"] != matched_company["id"]
                ]
                peer_id = peers[0]["id"] if peers else matched_company["id"]
            next_context["companyIds"] = [matched_company["id"], peer_id]
            next_context["intent"] = "compare"
            return {
                "nextContext": next_context,
                "intent": "compare",
                "targetThemeId": matched_company["themeId"],
                "targetCompanyIds": [matched_company["id"], peer_id],
                "topicSwitched": topic_switched,
                "preferredCanvasTab": preferred_canvas_tab,
            }

        next_context["companyIds"] = [matched_company["id"]]
        intent = "evaluate" if (is_evaluate_keyword and not is_analyze_keyword) else ("analyze" if is_analyze_keyword else ("evaluate" if is_evaluate_keyword else "analyze"))
        next_context["intent"] = intent
        return {
            "nextContext": next_context,
            "intent": intent,
            "targetThemeId": matched_company["themeId"],
            "targetCompanyIds": [matched_company["id"]],
            "topicSwitched": topic_switched,
            "preferredCanvasTab": preferred_canvas_tab,
        }

    if matched_theme:
        if current_context.get("themeId") and current_context.get("themeId") != matched_theme["id"]:
            topic_switched = True
        next_context["themeId"] = matched_theme["id"]
        theme_companies = [c for c in COMPANIES if c["themeId"] == matched_theme["id"]]

        if is_compare_keyword and len(theme_companies) >= 2:
            real_stocks = [c for c in theme_companies if not c["id"].startswith("comp-")]
            pair = real_stocks[:2] if len(real_stocks) >= 2 else theme_companies[:2]
            ids = [c["id"] for c in pair]
            next_context["companyIds"] = ids
            next_context["intent"] = "compare"
            return {
                "nextContext": next_context,
                "intent": "compare",
                "targetThemeId": matched_theme["id"],
                "targetCompanyIds": ids,
                "topicSwitched": topic_switched,
                "preferredCanvasTab": preferred_canvas_tab,
            }

        ids = [c["id"] for c in theme_companies]
        next_context["companyIds"] = ids
        next_context["intent"] = "explore"
        return {
            "nextContext": next_context,
            "intent": "explore",
            "targetThemeId": matched_theme["id"],
            "targetCompanyIds": ids,
            "topicSwitched": topic_switched,
            "preferredCanvasTab": preferred_canvas_tab,
        }

    # Contextual follow-up (anaphora resolution)
    existing_ids = current_context.get("companyIds") or []
    existing_theme_id = current_context.get("themeId")

    if existing_ids:
        if is_compare_keyword:
            target_ids = list(existing_ids[:2])
            if len(target_ids) == 1:
                current_comp = next((c for c in COMPANIES if c["id"] == target_ids[0]), None)
                t_id = existing_theme_id or (current_comp["themeId"] if current_comp else "semiconductor")
                peers = [c for c in COMPANIES if c["themeId"] == t_id and c["id"] != target_ids[0]]
                if peers:
                    target_ids.append(peers[0]["id"])
            next_context["companyIds"] = target_ids
            next_context["intent"] = "compare"
            return {
                "nextContext": next_context,
                "intent": "compare",
                "targetThemeId": existing_theme_id,
                "targetCompanyIds": target_ids,
                "topicSwitched": False,
                "preferredCanvasTab": preferred_canvas_tab,
            }

        if is_evaluate_keyword and not is_analyze_keyword:
            target_id = existing_ids[0]
            next_context["companyIds"] = [target_id]
            next_context["intent"] = "evaluate"
            return {
                "nextContext": next_context,
                "intent": "evaluate",
                "targetThemeId": existing_theme_id,
                "targetCompanyIds": [target_id],
                "topicSwitched": False,
                "preferredCanvasTab": preferred_canvas_tab,
            }

        if is_analyze_keyword or not is_theme_keyword:
            target_id = existing_ids[0]
            intent = "evaluate" if (is_evaluate_keyword and not is_analyze_keyword) else "analyze"
            next_context["companyIds"] = [target_id]
            next_context["intent"] = intent
            return {
                "nextContext": next_context,
                "intent": intent,
                "targetThemeId": existing_theme_id,
                "targetCompanyIds": [target_id],
                "topicSwitched": False,
                "preferredCanvasTab": preferred_canvas_tab,
            }

    default_theme_id = existing_theme_id or "semiconductor"
    default_companies = [c["id"] for c in COMPANIES if c["themeId"] == default_theme_id]
    next_context["themeId"] = default_theme_id
    next_context["companyIds"] = default_companies
    next_context["intent"] = "explore"
    return {
        "nextContext": next_context,
        "intent": "explore",
        "targetThemeId": default_theme_id,
        "targetCompanyIds": default_companies,
        "topicSwitched": False,
        "preferredCanvasTab": preferred_canvas_tab,
    }
