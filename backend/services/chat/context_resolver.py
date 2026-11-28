"""
Multi-turn Conversation Context Resolver & Intent Classifier.
- Resolves user requests against listed companies. Fixture companies are kept out of analysis.
- Handles casual greetings, meta questions ("지금 MOCK데이터만 사용중인거야?"), financial concepts (PER/PBR/ROE/EPS/BPS),
  broad market theme questions ("요즘 관심 가질 만한 테마주 알려줘"), 3-line summary requests ("세 줄로 다시 요약해줘"),
  and ambiguous pronoun clarification ("그 회사는 어때?" after comparing two companies).
- Dynamically resolves any Korean listed stock via `market_client.search_krx_stock_sync` without forcing a false themeId.
"""
from __future__ import annotations
import re
import unicodedata
from collections.abc import Iterable
from functools import lru_cache
from typing import Any, Dict, List, Optional
from backend.adapters.catalog import THEMES, COMPANIES, COMPANIES_LIST
from backend.adapters.market_client import (
    NAME_TO_TICKER,
    COMPANY_NAME_MAP,
    search_krx_stock_sync,
)
from backend.services.chat.answer_requirements import extract_answer_requirements
from backend.services.chat.response_scope import QUOTES
from backend.services.chat.term_glossary import match_glossary_terms, resolve_concept_entry, is_concept_follow_up
from backend.services.finance.company_roles import wants_company_roles
from backend.services.chat.concept_response import industry_impact_background
from backend.services.finance.financial_periods import wants_annual_financials
from backend.services.market.market_brief import market_follow_up_mode, resolve_market_intent
from backend.services.chat.question_scope import company_discovery_request, has_financial_subject, has_industry_concept, scoped_request
from backend.services.chat.industry_context import INDUSTRY_FOCUS, industry_followup, stock_reference_message
from backend.services.chat.scope_guard import (
    has_narrow_theme_subtopic,
    is_everyday_theme_false_positive,
    is_non_financial_company_mention,
    is_word_boundary_greeting,
)

THEME_SYNONYMS: Dict[str, List[str]] = {
    "semiconductor": ["반도체", "ai 반도체", "ai반도체", "hbm", "칩", "파운드리", "메모리", "패키징", "웨이퍼"],
    "robotics": ["로봇", "휴머노이드", "자동화", "스마트팩토리", "협동로봇", "감속기", "액추에이터"],
    "secondary-battery": ["2차전지", "이차전지", "배터리", "양극재", "음극재", "전고체", "전기차", "ess"],
    "power-infra": ["전력", "전력설비", "전력인프라", "변압기", "전력망", "송배전", "차단기", "그리드"],
}

# Discovery may use the full catalog for a sector name. Other related
# keywords in THEME_SYNONYMS can name a product or activity within it.
_SECTOR_ALIASES = {
    "semiconductor": ("AI 반도체",),
    "secondary-battery": ("배터리", "이차전지"),
    "power-infra": ("전력", "전력설비"),
}

COMPANY_SYNONYMS: Dict[str, List[str]] = {
    "samsung-elec": ["삼성전자", "삼전", "005930"],
    "sk-hynix": ["sk하이닉스", "하이닉스", "000660"],
    "hanmi-semi": ["한미반도체", "042700"],
    "samsung-cnt": ["삼성물산", "028260"],
    "leeno-industrial": ["리노공업", "058470"],
    "eo-technics": ["이오테크닉스", "039030"],
    "isu-petasys": ["이수페타시스", "007660"],
    "hana-micron": ["하나마이크론", "067310"],
    "doosan-robotics": ["두산로보틱스", "두산로봇", "454910"],
    "rainbow-robotics": ["레인보우로보틱스", "레인보우로봇", "277810"],
    "spg": ["에스피지", "spg", "058610"],
    "robotis": ["로보티즈", "108490"],
    "sfa": ["에스에프에이", "056190"],
    "yuil-robotics": ["유일로보틱스", "388720"],
    "hyundai-movex": ["현대무벡스", "319400"],
    "t-robotics": ["티로보틱스", "117730"],
    "lg-energy-solution": ["lg에너지솔루션", "엘지에너지솔루션", "lg엔솔", "엘지엔솔", "373220"],
    "samsung-sdi": ["삼성sdi", "006400"],
    "posco-future-m": ["포스코퓨처엠", "퓨처엠", "003670"],
    "ecopro-bm": ["에코프로비엠", "247540"],
    "l-and-f": ["엘앤에프", "066970"],
    "ecopro": ["에코프로", "086520"],
    "sk-innovation": ["sk이노베이션", "096770"],
    "lotte-energy-materials": ["롯데에너지머티리얼즈", "020150"],
    "hd-hyundai-electric": ["hd현대일렉트릭", "현대일렉트릭", "현대일렉", "267260"],
    "ls-electric": ["ls일렉트릭", "ls electric", "ls일렉", "엘에스일렉트릭", "010120"],
    "hyosung-heavy": ["효성중공업", "298040"],
    "cheryong-electric": ["제룡전기", "033100"],
    "iljin-electric": ["일진전기", "103590"],
    "daehan-electric-wire": ["대한전선", "001440"],
    "ls-corp": ["㈜ls", "ls지주", "006260"],
    "sanil-electric": ["산일전기", "062040"],
    # Virtual scenario fixtures (matched ONLY when user explicitly mentions their name)
    "hanbit-semi": ["한빛반도체", "네오세미텍"],
    "saerom-equip": ["새롬장비"],
    "jungwoo-sub": ["정우기판"],
    "saerom-memo": ["새롬메모리"],
    "hanbit-robotics": ["한빛협동로봇"],
    "precision-drive": ["정밀구동시스템"],
    "mirae-robot": ["미래로봇플랫폼"],
}

DEFAULT_REAL_PEER_MAP: Dict[str, str] = {
    "samsung-elec": "sk-hynix",
    "sk-hynix": "samsung-elec",
    "hanmi-semi": "sk-hynix",
    "leeno-industrial": "eo-technics",
    "eo-technics": "leeno-industrial",
    "isu-petasys": "hanmi-semi",
    "hana-micron": "leeno-industrial",
    "doosan-robotics": "rainbow-robotics",
    "rainbow-robotics": "doosan-robotics",
    "spg": "robotis",
    "robotis": "spg",
    "sfa": "hyundai-movex",
    "yuil-robotics": "doosan-robotics",
    "hyundai-movex": "sfa",
    "t-robotics": "robotis",
    "lg-energy-solution": "samsung-sdi",
    "samsung-sdi": "lg-energy-solution",
    "posco-future-m": "ecopro-bm",
    "ecopro-bm": "posco-future-m",
    "l-and-f": "ecopro-bm",
    "ecopro": "posco-future-m",
    "sk-innovation": "lg-energy-solution",
    "lotte-energy-materials": "posco-future-m",
    "hd-hyundai-electric": "ls-electric",
    "ls-electric": "hd-hyundai-electric",
    "hyosung-heavy": "hd-hyundai-electric",
    "cheryong-electric": "ls-electric",
    "iljin-electric": "daehan-electric-wire",
    "daehan-electric-wire": "iljin-electric",
    "ls-corp": "ls-electric",
    "sanil-electric": "cheryong-electric",
    "hanbit-semi": "saerom-memo",
    "saerom-memo": "hanbit-semi",
    "hanbit-robotics": "precision-drive",
    "precision-drive": "hanbit-robotics",
}

INITIAL_EXPLORE_COUNT = 4
FOLLOW_UP_EXPLORE_COUNT = 2

_FOLLOW_UP_EXPLORE_STRONG_PATTERNS = [
    "이거 말고", "이거말고", "이것 말고", "이것말고", "얘네 말고", "이 기업들 말고", "이 종목들 말고",
    "그것들 말고", "그것들말고", "그거 말고", "그거말고", "저것들 말고", "저것들말고", "걔네 말고", "걔네말고",
    "아까 나온 거 말고", "아까 나온거 말고", "다른 거 말고", "다른거 말고",
    "방금 말고", "말고 더", "말고 다른", "말고 또",
    "더 없어", "더없어", "더 없나", "더없나", "또 없어", "또없어",
    "다른 관련주", "다른 종목", "다른 기업", "다른 회사", "다른 상장주", "다른 후보", "다른 데", "다른 곳",
    "추가 종목", "추가 기업", "추가 관련주", "추가 탐색", "후보 더", "종목 더", "기업 더",
    "그 외", "그외", "이 외", "이외에", "외에 더", "외 다른",
]

_FOLLOW_UP_EXPLORE_SOFT_PATTERNS = [
    "추가로", "더 알려", "더 보여", "더 찾아", "더 추천", "더 소개", "더 있", "더있", "또 있", "또있",
    "다른 건", "다른건", "또 뭐", "다른 거", "다른거",
]

_DEEP_DIVE_EXCLUSION_PATTERNS = [
    "더 자세히", "자세히", "쉽게 설명", "상세히", "구체적으로", "깊게",
]


def _is_unscoped_related_stock_request(msg_lower: str) -> bool:
    """A stock-list ask that does not itself name the theme, such as '관련주 알려줘'."""
    return any(
        cue in msg_lower
        for cue in (
            "관련주", "관련 기업", "관련기업", "관련 종목", "관련종목",
            "대표주", "대표 기업", "대표기업", "테마주", "수혜주",
        )
    )


def _message_names_other_theme(msg_lower: str, pending_theme_id: str) -> bool:
    for theme_id, synonyms in THEME_SYNONYMS.items():
        if theme_id == pending_theme_id:
            continue
        if any(synonym and synonym in msg_lower for synonym in synonyms):
            return True
    return False


def _is_follow_up_explore_query(
    msg_lower: str,
    current_context: Dict[str, Any],
    has_analyze_or_eval_keyword: bool = False,
    is_compare_keyword: bool = False,
) -> bool:
    """Detects follow-up theme exploration requests ('이거 말고 더 없어?', '다른 관련주는?', '추가로 알려줘', etc.)."""
    if is_compare_keyword:
        return False
    if any(p in msg_lower for p in _DEEP_DIVE_EXCLUSION_PATTERNS):
        return False

    has_strong = any(p in msg_lower for p in _FOLLOW_UP_EXPLORE_STRONG_PATTERNS)
    if has_strong and not has_analyze_or_eval_keyword:
        return True

    has_soft = any(p in msg_lower for p in _FOLLOW_UP_EXPLORE_SOFT_PATTERNS)
    if has_soft and not has_analyze_or_eval_keyword:
        if current_context.get("intent") == "explore" or any(
            w in msg_lower for w in ["관련주", "종목", "기업", "회사", "상장주", "테마", "후보", "소재", "장비", "셀", "부품"]
        ):
            return True
        if current_context.get("themeId") and any(
            p in msg_lower for p in ["추가로 알려", "추가로 보여", "더 보여", "더 알려줘", "더 알려 줘", "더 있나", "더 있어"]
        ):
            return True
    return False


_EXPLORE_ROLE_KEYWORDS = (
    "양극재", "음극재", "동박", "전구체", "분리막", "소재", "셀",
    "장비", "소켓", "테스트", "기판", "패키징", "후공정",
    "감속기", "액추에이터", "물류", "협동로봇", "다관절", "자율주행",
    "변압기", "케이블", "전선", "해저", "배전",
)
_ROLE_ONLY = re.compile(
    r"(?:관련주|기업|종목|회사|분야|업체|주식|" + "|".join(_EXPLORE_ROLE_KEYWORDS)
    + r")\s*만(?=\s|[?？.!！]|$)|에\s*한정|로만\s*좁혀"
)


def _has_explore_role(company: dict, roles: list[str]) -> bool:
    text = " ".join(str(company.get(field) or "") for field in (
        "roleTag", "description", "businessSummary",
    )).lower()
    return any(role in text for role in roles)


def _prioritize_by_sub_role(companies: List[Dict[str, Any]], msg_lower: str) -> List[Dict[str, Any]]:
    matched_roles = [kw for kw in _EXPLORE_ROLE_KEYWORDS if kw in msg_lower]
    if not matched_roles:
        return companies
    return sorted(companies, key=lambda company: not _has_explore_role(company, matched_roles))


def _resolve_theme_explore_batch(
    theme_id: str,
    msg_lower: str,
    current_context: Dict[str, Any],
    next_context: Dict[str, Any],
    is_follow_up: bool,
    topic_switched: bool,
    preferred_canvas_tab: str,
    is_canvas_explicit: bool,
) -> Dict[str, Any]:
    real_theme_companies = [
        c for c in COMPANIES_LIST
        if c.get("themeId") == theme_id and not c.get("isVirtual")
    ]
    role_filter = []
    if _ROLE_ONLY.search(msg_lower) or company_discovery_request(msg_lower):
        role_filter = [role for role in _EXPLORE_ROLE_KEYWORDS if role in msg_lower]
    if (not role_filter and is_follow_up and not topic_switched and current_context.get("themeId") == theme_id
            and not re.search(r"테마\s*전체|전체\s*(?:에서|기업|종목)|제한\s*없이", msg_lower)):
        role_filter = [role for role in (current_context.get("exploreRoleFilter") or []) if role in _EXPLORE_ROLE_KEYWORDS]
    next_context["exploreRoleFilter"] = role_filter
    if role_filter:
        real_theme_companies = [c for c in real_theme_companies if _has_explore_role(c, role_filter)]
    eligible_ids = {company["id"] for company in real_theme_companies}

    if not is_follow_up or topic_switched:
        prioritized = _prioritize_by_sub_role(real_theme_companies, msg_lower)
        initial_ids = [c["id"] for c in prioritized[:INITIAL_EXPLORE_COUNT]]
        next_context["themeId"] = theme_id
        next_context["companyIds"] = initial_ids
        next_context["exploredCompanyIds"] = list(initial_ids)
        next_context["previousExploredCompanyIds"] = []
        next_context["candidateExhausted"] = bool(role_filter and not initial_ids)
        next_context["intent"] = "explore"
        return {
            "nextContext": next_context,
            "intent": "explore",
            "targetThemeId": theme_id,
            "targetCompanyIds": initial_ids,
            "previousCompanyIds": [],
            "isFollowUpExplore": False,
            "candidateExhausted": next_context["candidateExhausted"],
            "exploreRoleFilter": role_filter,
            "topicSwitched": topic_switched,
            "preferredCanvasTab": preferred_canvas_tab,
            "isCanvasExplicit": is_canvas_explicit,
        }

    # Follow-up explore on the active theme: gather already presented companies in this theme
    already_seen: List[str] = []
    if current_context.get("themeId") == theme_id:
        for cid in (current_context.get("exploredCompanyIds") or []):
            if cid not in already_seen and COMPANIES.get(cid, {}).get("themeId") == theme_id:
                already_seen.append(cid)
        for cid in (current_context.get("companyIds") or []):
            if cid not in already_seen and COMPANIES.get(cid, {}).get("themeId") == theme_id and not COMPANIES.get(cid, {}).get("isVirtual"):
                already_seen.append(cid)
    already_seen = [cid for cid in already_seen if cid in eligible_ids]
    if not already_seen and not role_filter:
        already_seen = [c["id"] for c in real_theme_companies[:INITIAL_EXPLORE_COUNT]]

    remaining = [c for c in real_theme_companies if c["id"] not in already_seen]
    remaining = _prioritize_by_sub_role(remaining, msg_lower)
    next_batch_ids = [c["id"] for c in remaining[:FOLLOW_UP_EXPLORE_COUNT]]

    if not next_batch_ids:
        # Candidate exhaustion: preserve active theme and previously explored companies
        preserved_ids = [
            cid for cid in (current_context.get("companyIds") or [])
            if cid in eligible_ids
        ] or list(already_seen[-FOLLOW_UP_EXPLORE_COUNT:])
        next_context["themeId"] = theme_id
        next_context["companyIds"] = preserved_ids
        next_context["exploredCompanyIds"] = list(already_seen)
        next_context["previousExploredCompanyIds"] = list(already_seen)
        next_context["candidateExhausted"] = True
        next_context["intent"] = "explore"
        return {
            "nextContext": next_context,
            "intent": "explore",
            "targetThemeId": theme_id,
            "targetCompanyIds": [],
            "previousCompanyIds": list(already_seen),
            "isFollowUpExplore": True,
            "candidateExhausted": True,
            "exploreRoleFilter": role_filter,
            "topicSwitched": False,
            "preferredCanvasTab": preferred_canvas_tab,
            "isCanvasExplicit": is_canvas_explicit,
        }

    updated_explored = list(already_seen) + [cid for cid in next_batch_ids if cid not in already_seen]
    next_context["themeId"] = theme_id
    next_context["companyIds"] = next_batch_ids
    next_context["exploredCompanyIds"] = updated_explored
    next_context["previousExploredCompanyIds"] = list(already_seen)
    next_context["candidateExhausted"] = False
    next_context["intent"] = "explore"
    return {
        "nextContext": next_context,
        "intent": "explore",
        "targetThemeId": theme_id,
        "targetCompanyIds": next_batch_ids,
        "previousCompanyIds": list(already_seen),
        "isFollowUpExplore": True,
        "candidateExhausted": False,
        "exploreRoleFilter": role_filter,
        "topicSwitched": False,
        "preferredCanvasTab": preferred_canvas_tab,
        "isCanvasExplicit": is_canvas_explicit,
    }


def resolve_catalog_theme_explore(
    theme_id: str,
    message: str,
    current_context: Dict[str, Any],
    *,
    theme_rationale: str = "",
) -> Dict[str, Any]:
    """Public entry point for AI-matched core catalog theme exploration."""
    next_context = dict(current_context)
    next_context["pendingAction"] = None
    next_context["pendingAxisChoices"] = None
    next_context[INDUSTRY_FOCUS] = None
    topic_switched = bool(current_context.get("themeId") and current_context.get("themeId") != theme_id)
    result = _resolve_theme_explore_batch(
        theme_id=theme_id,
        msg_lower=(message or "").strip().lower(),
        current_context=current_context,
        next_context=next_context,
        is_follow_up=False,
        topic_switched=topic_switched,
        preferred_canvas_tab="overview",
        is_canvas_explicit=False,
    )
    result["responseMode"] = ""
    result["effectiveMessage"] = (message or "").strip()
    if theme_rationale:
        result["themeRationale"] = theme_rationale
    return result


def _ensure_dynamic_company(cid: str, name: str, ticker: str, market: str = "KOSPI") -> Dict[str, Any]:
    """Registers an external KRX company without forcing a false semiconductor themeId (CT-08)."""
    if cid in COMPANIES:
        return COMPANIES[cid]
    comp = {
        "id": cid,
        "name": name,
        "ticker": ticker,
        "market": market,
        "roleTag": f"{market} 상장기업",
        "description": f"{name}({ticker}) 실시간 거래소 시세 및 K-IFRS 재무 분석 대상 기업",
        "themeIds": [],
        "themeId": None,
        "businessSummary": f"{name}({ticker})의 실시간 주가, 밸류에이션(PER/PBR/ROE) 및 최근 결산/분기 실적을 네이버 금융·DART에서 실시간 조회합니다.",
        "keyHighlights": [f"{name}({ticker}) 실시간 시세 및 재무 연동"],
        "SelectReason": f"{market} 상장 종목 ({ticker})",
        "summary": f"{name}({ticker}) 실시간 재무 및 시세 분석",
        "financialHighlight": "실시간 K-IFRS 연결 재무제표 및 거래소 시세 연동",
        "sourceIds": [],
        "isVirtual": False,
    }
    COMPANIES[cid] = comp
    COMPANIES_LIST.insert(0, comp)
    return comp


def _normalized_company_text(value: str) -> str:
    return unicodedata.normalize("NFKC", value).casefold()


@lru_cache(maxsize=512)
def _company_alias_pattern(alias: str) -> re.Pattern[str] | None:
    # Keep Latin words and ticker digits intact. Korean brand compounds can be
    # separated by horizontal whitespace without changing the registered name.
    name = _normalized_company_text(alias).strip()
    units = re.findall(r"[a-z]+|[0-9]+|[^ \t\r\n]", name)
    if not units:
        return None
    pattern = r"[ \t]*".join(re.escape(unit) for unit in units)
    if re.search(r"^[a-z0-9]", name):
        pattern = r"(?<![a-z0-9])" + pattern
    if re.search(r"[a-z0-9]$", name):
        pattern += r"(?![a-z0-9])"
    if re.fullmatch(r"[a-z]{1,3}", name):
        # Short symbols such as LS and SPG need a word boundary or a Korean
        # particle, otherwise they match unrelated Latin/Korean compounds.
        pattern = r"(?<![가-힣])" + pattern
        pattern += r"(?=$|[^가-힣]|(?:은|는|이|가|을|를|의|도|와|과|랑)(?=$|\W))"
    return re.compile(pattern)


def _registered_company_mentions(
    message: str, registrations: Iterable[tuple[str, Iterable[str]]],
) -> list[str]:
    """Resolve complete registered names and codes, in message order."""
    normalized = _normalized_company_text(message)
    occurrences: list[tuple[int, int, str]] = []
    for identifier, aliases in registrations:
        for alias in dict.fromkeys(aliases):
            pattern = _company_alias_pattern(alias)
            if pattern:
                occurrences.extend((m.start(), m.end(), identifier) for m in pattern.finditer(normalized))

    # Prefer the full name whenever a shorter alias is inside another match.
    # Keep separate mentions, even when two companies are linked by a particle.
    full_mentions = [
        (start, end, identifier)
        for start, end, identifier in occurrences
        if not any(
            other != identifier and left <= start and end <= right and (left < start or end < right)
            for left, right, other in occurrences
        )
    ]
    return list(dict.fromkeys(
        identifier for _, _, identifier in sorted(full_mentions, key=lambda match: (match[0], -match[1]))
    ))


def _try_resolve_external_krx_stock(msg: str, msg_lower: str, *, allow_lookup: bool = True) -> List[Dict[str, Any]]:
    """Checks if the user mentioned a known or searchable stock outside the catalog."""
    found: List[Dict[str, Any]] = []
    aliases_by_ticker: dict[str, list[str]] = {}
    for alias, ticker in NAME_TO_TICKER.items():
        aliases_by_ticker.setdefault(ticker, []).append(alias)
    for ticker in _registered_company_mentions(msg_lower, aliases_by_ticker.items()):
        if existing := next((c for c in COMPANIES_LIST if c.get("ticker") == ticker), None):
            found.append(existing)
        else:
            cid = f"krx-{ticker}"
            display_name = COMPANY_NAME_MAP.get(cid, aliases_by_ticker[ticker][0].upper())
            found.append(_ensure_dynamic_company(cid, display_name, ticker))
    if found or not allow_lookup:
        return found

    # A time modifier before a metric describes the lookup, rather than naming a company.
    m = re.search(
        rf"([가-힣A-Za-z0-9]{{2,12}})(?:\s+(?:지금|현재|최근|오늘|당일|정규장))*"
        rf"\s*(?:{QUOTES.pattern}|실적|재무|전망|분석|어때|얼마|뉴스|공시|살까|사도|투자)",
        msg, re.I,
    )
    if m:
        candidate = m.group(1).strip()
        stop_words = {
            "지금", "현재", "최근", "올해", "내년", "우리", "여기", "어떤", "무슨",
            "테마", "테마주", "종목", "기업", "회사", "관련주", "반도체", "로봇", "배터리", "전력",
            "실제", "모크", "가상", "데이터", "차트", "캔버스", "그", "이", "저", "거기",
        }
        if candidate not in stop_words and not re.fullmatch(
            r"(?:그|이|저)?(?:회사|기업|종목|곳)(?:는|은|가|를|을|도)?",
            candidate,
        ):
            searched = search_krx_stock_sync(candidate)
            if searched:
                comp = _ensure_dynamic_company(
                    searched["id"], searched["name"], searched["ticker"], searched.get("market", "KOSPI")
                )
                found.append(comp)
    return found


def _match_companies_in_message(message: str) -> List[Dict[str, Any]]:
    registered = (
        (company["id"], (company["name"], company["id"], *COMPANY_SYNONYMS.get(company["id"], ())))
        for company in COMPANIES_LIST
    )
    return [COMPANIES[cid] for cid in _registered_company_mentions(message, registered)]


_BARE_ACCEPTANCE_PHRASES = {
    "응", "네", "예", "그래", "그래요", "좋아", "좋아요", "ㅇㅇ", "어", "웅",
    "살펴볼래", "살펴볼래요", "살펴보자", "볼래", "볼래요",
}
_PENDING_ACCEPTANCE_PHRASES = _BARE_ACCEPTANCE_PHRASES | {
    "알려줘", "알려주세요", "보여줘", "보여주세요",
    "궁금해", "궁금해요", "응 궁금해", "어 궁금해", "네 궁금해요", "응 궁금해요",
    "네 알려줘", "응 알려줘", "예 알려줘", "그래 알려줘", "좋아 알려줘",
    "네 보여줘", "응 보여줘", "예 보여줘", "그래 보여줘", "좋아 보여줘",
    "네 살펴볼래", "응 살펴볼래", "네 살펴볼래요", "부탁해", "그렇게 해줘",
    "오케이",
}
_SHORT_REJECTION_OR_ACK_PHRASES = {
    "아니", "아니요", "아뇨", "괜찮아", "괜찮아요", "괜찮습니다",
    "됐어", "됐어요", "됐습니다", "안 볼래", "안볼래", "필요 없어", "필요없어",
    "충분해", "충분해요", "아직 괜찮아", "그만", "패스", "넣어둬",
    "아니 괜찮아", "아뇨 괜찮아요", "아니 됐어", "아뇨 됐어요",
}


_CONTEXTUAL_QUESTION = re.compile(
    r"^(?:(?:그럼|그러면|그래서|근데|그런데)\s*[,，]?\s*)?"
    r"(?:(?:그건|이건|그게|앞으로|그때|방금\s*(?:내용은|말한\s*건))\s*)?"
    r"(?:왜(?:\s*그래)?|어떻게(?:\s*된\s*거야)?|어때|뭐가\s*달라|"
    r"(?:더\s*)?(?:쉽게|자세히|구체적으로)(?:\s*설명해\s*줘)?|앞으로는?)\s*[?？.!]*$"
)
_PERIOD_FOLLOW_UP = re.compile(
    r"^(?:(?:그럼|그러면)\s*[,，]?\s*)?(?:지난\s*분기|전\s*분기|직전\s*분기|"
    r"(?:(?:20\d{2}\s*년|올해|작년|지난해)\s*)?[1-4]\s*분기|"
    r"(?:20\d{2}\s*년|올해|작년|지난해|연간))(?:\s*(?:은|는|도))?\s*[?？.!]*$"
)


_BRIDGE_CURIOSITY_ACCEPT = re.compile(
    r"^(?:(?:그럼|그러면|응|네|예|그래|좋아)\s*)?"
    r"(?:(?:그게|그건|거기|관련\s*(?:기업|회사|종목|상장사|테마주)(?:들)?(?:은|는|이|가)?|어떤\s*(?:기업|회사|종목|곳)(?:들)?(?:이|가)?)\s*)?"
    r"(?:뭐(?:뭐)?(?:가)?|어디(?:가)?)\s*(?:있는데|있나요|있어(?:요)?|있을까(?:요)?|야|예요)\s*[?？.!]*$"
)


def _scope_notice(
    current_context: Dict[str, Any],
    mode: str,
    *,
    mentioned_company: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    res: Dict[str, Any] = {
        "nextContext": {**current_context, "pendingAction": None},
        "intent": "general",
        "targetThemeId": None,
        "targetCompanyIds": [],
        "topicSwitched": False,
        "preferredCanvasTab": "overview",
        "isCanvasExplicit": False,
        "responseMode": mode,
    }
    if mentioned_company:
        res["scopeMentionedCompany"] = mentioned_company
    return res


def _pending_discovery_payload(pending_action: Dict[str, Any]) -> Dict[str, Any]:
    discovery_req: Dict[str, Any] = {
        "topic": str(pending_action["topic"]),
        "listedOnly": bool(pending_action.get("listedOnly", True)),
        "role": str(pending_action.get("role") or "direct"),
    }
    if pending_action.get("explicitRole"):
        discovery_req["explicitRole"] = True
    if pending_action.get("searchHints"):
        discovery_req["searchHints"] = list(pending_action["searchHints"])
    return discovery_req


def resolve_context(message: str, current_context: Dict[str, Any]) -> Dict[str, Any]:
    raw_msg = (message or "").strip()
    pending_action = current_context.get("pendingAction")
    if (
        isinstance(pending_action, dict)
        and pending_action.get("type") == "discover_industry"
        and pending_action.get("topic")
        and pending_action.get("effectiveMessage")
        and " ".join(raw_msg.split()) == " ".join(str(pending_action["effectiveMessage"]).split())
    ):
        effective_msg = str(pending_action["effectiveMessage"])
        return {
            **_scope_notice(current_context, "industry_discovery"),
            "industryDiscovery": _pending_discovery_payload(pending_action),
            "originalMessage": raw_msg,
            "effectiveMessage": effective_msg,
        }
    axis_choices = current_context.get("pendingAxisChoices") or []
    if isinstance(axis_choices, list) and raw_msg:
        raw_norm = " ".join(raw_msg.split()).casefold()
        for axis in axis_choices:
            if not isinstance(axis, dict) or not axis.get("topic"):
                continue
            candidates = {
                " ".join(str(axis.get(key) or "").split()).casefold()
                for key in ("effectiveMessage", "label", "topic")
                if axis.get(key)
            }
            if raw_norm in candidates:
                discovery_req: Dict[str, Any] = {
                    "topic": str(axis["topic"]).strip(),
                    "role": str(axis.get("role") or "direct"),
                    "listedOnly": bool(axis.get("listedOnly", True)),
                    "inferredByLlm": True,
                }
                if axis.get("searchHints"):
                    discovery_req["searchHints"] = list(axis["searchHints"])
                if axis.get("themeRationale"):
                    discovery_req["themeRationale"] = str(axis["themeRationale"])
                effective_msg = str(axis.get("effectiveMessage") or raw_msg)
                resolved = _scope_notice(current_context, "industry_discovery")
                resolved["nextContext"]["pendingAxisChoices"] = None
                return {
                    **resolved,
                    "industryDiscovery": discovery_req,
                    "originalMessage": raw_msg,
                    "effectiveMessage": effective_msg,
                }
    effective, notice = scoped_request(raw_msg)
    if notice:
        mentioned = _match_companies_in_message(raw_msg)
        return _scope_notice(current_context, notice, mentioned_company=mentioned[0] if mentioned else None)
    discovery = company_discovery_request(effective)
    if discovery and any(discovery.get(key) for key in ("explicitRole", "region", "limit")):
        return {**_scope_notice(current_context, "industry_discovery"),
                "industryDiscovery": discovery, "effectiveMessage": effective}
    focus = current_context.get(INDUSTRY_FOCUS)
    if followup := industry_followup(effective, focus):
        reference = stock_reference_message(effective, focus) if followup["action"] == "reference" else ""
        if not reference:
            return {**_scope_notice(current_context, "industry_discovery"),
                    "industryDiscovery": followup, "effectiveMessage": effective}
        # Even an unsuccessful company lookup must not reuse an older stock.
        result = _resolve_context(reference, {**current_context, "companyIds": [], "themeId": None})
        result["effectiveMessage"] = reference
        if result.get("targetCompanyIds"):
            result["nextContext"][INDUSTRY_FOCUS] = None
            return result
        return {**_scope_notice(current_context, "industry_discovery"),
                "industryDiscovery": followup, "effectiveMessage": effective}
    result = _resolve_context(effective, current_context)
    if effective != (message or "").strip():
        result.setdefault("effectiveMessage", effective)
    if focus and (result["intent"] not in {"general", "clarify"} or result.get("unverifiedCompanyNames")):
        result["nextContext"][INDUSTRY_FOCUS] = None
    return result


def _resolve_context(message: str, current_context: Dict[str, Any]) -> Dict[str, Any]:
    msg = (message or "").strip()
    msg_lower = msg.lower()
    msg_norm = re.sub(r"\s+", " ", re.sub(r"[?？!！.,~]+", " ", msg_lower)).strip()

    context_ids = current_context.get("companyIds") or []
    real_context_ids = [cid for cid in context_ids if not COMPANIES.get(cid, {}).get("isVirtual")]
    if len(real_context_ids) != len(context_ids):
        current_context = {**current_context, "companyIds": real_context_ids}
        if not real_context_ids:
            current_context.update(themeId=None, pendingAction=None, intent="general")

    pending_action = current_context.get("pendingAction")
    next_context = dict(current_context)
    # Always consume/clear pendingAction and pendingAxisChoices on the next turn so stale proposals never resurrect
    next_context["pendingAction"] = None
    next_context["pendingAxisChoices"] = None

    if wants_company_roles(msg) and current_context.get('companyIds') and not re.search(r"어떻게\s*달라|차이|비교", msg):
        # Reorganize the companies the user already saw; do not select a peer
        # or issue another batch of market requests for a presentation change.
        return {
            'nextContext': next_context, 'intent': 'general',
            'targetThemeId': current_context.get('themeId'),
            'targetCompanyIds': list(current_context['companyIds']),
            'topicSwitched': False, 'preferredCanvasTab': 'overview',
            'isCanvasExplicit': False, 'responseMode': 'company_roles',
        }

    is_canvas_explicit = bool(re.search(r"(?:주가|시세)\s*(?:흐름|추이).{0,12}(?:보고|보여|볼래)", msg_lower)) or any(
        w in msg_lower
        for w in ["차트", "그래프", "캔버스", "재무표", "표로", "표 보여", "상세 자료", "엑셀"]
    )

    has_quote_request = bool(QUOTES.search(msg_lower))
    has_price_keyword = has_quote_request or any(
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

    # 1. Match Companies (preserving order of appearance in message, substring-safe)
    matched_companies: List[Dict[str, Any]] = _match_companies_in_message(msg)
    if matched_companies and is_non_financial_company_mention(
        msg, has_financial=(has_quote_request or has_financial_subject(msg_lower))
    ):
        return _scope_notice(current_context, "out_of_scope", mentioned_company=matched_companies[0])
    fixture_names = [company["name"] for company in matched_companies if company.get("isVirtual")]
    if fixture_names:
        next_context["intent"] = "clarify"
        return {
            "nextContext": next_context,
            "intent": "clarify",
            "targetThemeId": next_context.get("themeId"),
            "targetCompanyIds": [],
            "topicSwitched": False,
            "preferredCanvasTab": "overview",
            "isCanvasExplicit": False,
            "unverifiedCompanyNames": fixture_names,
        }

    previous_intent = current_context.get("intent") or ""
    market_intent = resolve_market_intent(msg, previous_intent=previous_intent)
    if (isinstance(pending_action, dict) and pending_action.get("type") == "world_market_brief"
            and msg_norm in _PENDING_ACCEPTANCE_PHRASES):
        market_intent = "market_brief"
    if not matched_companies and market_intent:
        market_mode = market_follow_up_mode(msg, previous_intent) if market_intent == previous_intent else ""
        next_context.update(
            themeId=None, companyIds=[], intent=market_intent,
            exploredCompanyIds=[], previousExploredCompanyIds=[], candidateExhausted=False,
            pendingAction={"type": "world_market_brief"}
            if market_intent == "market_summary" and market_mode != "market_sources" else None,
        )
        return {
            "nextContext": next_context,
            "intent": market_intent,
            "targetThemeId": None,
            "targetCompanyIds": [],
            "topicSwitched": bool(current_context.get("companyIds") or current_context.get("themeId")),
            "preferredCanvasTab": "overview",
            "isCanvasExplicit": False,
            "responseMode": market_mode,
        }

    # 1.1 Handle one-shot pendingAction acceptance/rejection and short confirm/decline before theme/stock fallback
    if not matched_companies:
        if (
            msg_norm in _PENDING_ACCEPTANCE_PHRASES
            and isinstance(pending_action, dict)
            and pending_action.get("type") == "explore_theme"
            and pending_action.get("themeId")
        ):
            target_tid = str(pending_action["themeId"])
            effective_msg = str(pending_action.get("effectiveMessage") or f"{target_tid} 관련 대표 기업 알려줘")
            topic_switched = bool(
                current_context.get("themeId") and current_context.get("themeId") != target_tid
            )
            res = _resolve_theme_explore_batch(
                theme_id=target_tid,
                msg_lower=effective_msg.lower(),
                current_context=current_context,
                next_context=next_context,
                is_follow_up=False,
                topic_switched=topic_switched,
                preferred_canvas_tab=preferred_canvas_tab,
                is_canvas_explicit=is_canvas_explicit,
            )
            res["originalMessage"] = msg
            res["effectiveMessage"] = effective_msg
            return res

        # "관련주 알려줘" after a term explanation keeps that term's theme.
        # A named company or a different theme still uses the normal route.
        if (
            isinstance(pending_action, dict)
            and pending_action.get("type") == "explore_theme"
            and pending_action.get("themeId")
            and _is_unscoped_related_stock_request(msg_lower)
            and not _message_names_other_theme(msg_lower, str(pending_action["themeId"]))
        ):
            target_tid = str(pending_action["themeId"])
            effective_msg = str(pending_action.get("effectiveMessage") or f"{target_tid} 관련 대표 기업 알려줘")
            res = _resolve_theme_explore_batch(
                theme_id=target_tid,
                msg_lower=effective_msg.lower(),
                current_context=current_context,
                next_context=next_context,
                is_follow_up=False,
                topic_switched=False,
                preferred_canvas_tab=preferred_canvas_tab,
                is_canvas_explicit=is_canvas_explicit,
            )
            res["originalMessage"] = msg
            res["effectiveMessage"] = effective_msg
            return res

        # Accept conversational bridge proposals (discover_industry / analyze_company / concept_followup)
        if isinstance(pending_action, dict):
            pending_type = pending_action.get("type")
            is_accepted = msg_norm in _PENDING_ACCEPTANCE_PHRASES or bool(_BRIDGE_CURIOSITY_ACCEPT.fullmatch(msg_lower))
            if pending_type == "discover_industry" and pending_action.get("topic") and (
                is_accepted or _is_unscoped_related_stock_request(msg_lower)
            ):
                effective_msg = str(
                    pending_action.get("effectiveMessage")
                    or f"{pending_action['topic']} 관련 기업 알려줘"
                )
                return {
                    **_scope_notice(next_context, "industry_discovery"),
                    "industryDiscovery": _pending_discovery_payload(pending_action),
                    "originalMessage": msg,
                    "effectiveMessage": effective_msg,
                }
            if pending_type in {"analyze_company", "concept_followup"} and pending_action.get("effectiveMessage") and msg_norm in _PENDING_ACCEPTANCE_PHRASES:
                effective_msg = str(pending_action["effectiveMessage"])
                res = _resolve_context(effective_msg, {**next_context, "pendingAction": None})
                res["originalMessage"] = msg
                res["effectiveMessage"] = effective_msg
                return res

        if msg_norm in _BARE_ACCEPTANCE_PHRASES and not pending_action:
            return {
                "nextContext": next_context,
                "intent": "general",
                "shortAck": "no_pending_proposal",
                "targetThemeId": next_context.get("themeId"),
                "targetCompanyIds": [],
                "topicSwitched": False,
                "preferredCanvasTab": preferred_canvas_tab,
                "isCanvasExplicit": False,
            }

        if msg_norm in _SHORT_REJECTION_OR_ACK_PHRASES:
            return {
                "nextContext": next_context,
                "intent": "general",
                "shortAck": "proposal_declined" if pending_action else "ack_only",
                "targetThemeId": next_context.get("themeId"),
                "targetCompanyIds": [],
                "topicSwitched": False,
                "preferredCanvasTab": preferred_canvas_tab,
                "isCanvasExplicit": False,
            }

    # Strip leading rejection interjection when followed by an explicit request (e.g., "아니 삼성전자 분석해줘")
    msg_intent_lower = re.sub(
        r"^(?:아니요|아니|아뇨|괜찮아요|괜찮아|괜찮고|됐고|됐어)\s*[,，]?\s*",
        "",
        msg_lower,
    ).strip() or msg_lower

    discovery = company_discovery_request(msg)
    has_fin_in_intent = has_quote_request or has_financial_subject(msg_intent_lower)
    # 2. Match Themes (blocking everyday non-financial false positives like '감자칩', '휴대폰 배터리')
    matched_theme = None
    for t in THEMES:
        tid = t["id"]
        synonyms = THEME_SYNONYMS.get(tid, [])
        if (
            t["name"].lower() in msg_intent_lower
            or tid.lower() in msg_intent_lower
            or any(k in msg_intent_lower for k in synonyms)
        ):
            if is_everyday_theme_false_positive(msg, tid, has_financial=has_fin_in_intent):
                continue
            matched_theme = t
            break

    # Catalog membership is an exact subject match. A narrower product or
    # activity may have different issuers from its parent industry.
    catalog_scope = False
    if discovery and matched_theme:
        subject = re.sub(r"\s+", "", discovery["topic"].casefold())
        subject = re.sub(r"^(?:(?:요즘|최근|주목받는|대표|다른))+", "", subject).removesuffix("테마")
        names = [matched_theme["name"], *matched_theme["name"].split("·"), matched_theme["id"],
                 *_SECTOR_ALIASES.get(matched_theme["id"], ())]
        aliases = {re.sub(r"\s+", "", name.casefold()) for name in names}
        catalog_scope = (
            not has_narrow_theme_subtopic(msg, matched_theme["id"])
            and (
                subject in aliases
                or subject in _EXPLORE_ROLE_KEYWORDS
                or any(subject == alias + role for alias in aliases for role in _EXPLORE_ROLE_KEYWORDS)
            )
        )
    if not matched_companies and discovery and not catalog_scope:
        if discovery.get("bareStockQuery"):
            external = _try_resolve_external_krx_stock(msg, msg_intent_lower)
            if external:
                matched_companies = external
            else:
                return {**_scope_notice(current_context, "industry_discovery"), "industryDiscovery": discovery}
        else:
            return {**_scope_notice(current_context, "industry_discovery"), "industryDiscovery": discovery}

    # Check if user asked a broad theme discovery question BEFORE external stock regex
    is_broad_theme_query = (
        (
            any(
                w in msg_intent_lower
                for w in [
                    "어떤 테마", "유망한 테마", "테마 추천", "살펴볼 만한 테마", "주목받는 테마",
                    "주목받고 있", "전체 테마", "관심 가질 만한 테마", "관심 가질만한 테마",
                    "주목할 테마", "테마주 알려줘", "테마 알려줘", "테마주 추천", "무슨 테마", "요즘 테마",
                ]
            )
            or ("테마" in msg_intent_lower and any(w in msg_intent_lower for w in ["알려줘", "추천", "어때", "뭐가", "무엇", "요즘", "관심", "뭐야"]))
        )
        and not matched_company_in_list(matched_companies)
        and not matched_theme
    )

    is_greeting_or_meta = (
        is_word_boundary_greeting(msg_intent_lower)
        and not matched_companies
        and not matched_theme
    )

    has_data_request = has_quote_request or has_fin_keyword or has_news_keyword
    refers_to_prior_answer = bool(re.search(r"방금|아까|앞서|이전|직전|다시", msg_intent_lower))
    is_summary_keyword = (
        ("요약" in msg_intent_lower and (not has_quote_request or refers_to_prior_answer))
        or (not has_data_request and extract_answer_requirements(msg_intent_lower)["requestedLines"] is not None)
    )

    # Mask financial metric names that contain '영업이익', '주가', '주식' as substrings before checking stock target keywords
    masked_for_stock_target = re.sub(
        r"영업이익률|주가수익비율|주가순자산비율|주당순이익|주당순자산(?:가치)?|주식\s*할\s*때|주식\s*시장|주식\s*용어|주식\s*기초",
        " ",
        msg_intent_lower,
    )
    has_stock_target_keyword = any(
        w in masked_for_stock_target
        for w in [
            "관련주", "대표주", "테마주", "수혜주", "대장주", "상장주", "상장사", "상장기업",
            "종목", "기업", "회사", "후보", "실적", "재무", "매출", "영업이익", "순이익",
            "현재가", "시세", "주가", "시가총액", "시총",
        ]
    )

    matched_glossary = match_glossary_terms(msg_intent_lower) if not matched_companies else []
    concept_example_request = bool(
        matched_glossary and extract_answer_requirements(msg_intent_lower)["conceptTask"] == "example"
    )
    has_concept_comparison_cue = any(
        w in msg_intent_lower for w in ["차이", "비교", "다른 점", "다른점", "구분", "vs", "어떻게 달라", "뭐가 달라"]
    )
    has_definition_cue = any(
        w in msg_intent_lower
        for w in [
            "뭐야", "뭔가", "무엇", "뭔지", "뜻", "개념", "의미", "정의",
            "이란", "란?", "란 ", "알려", "설명", "소개", "원리",
        ]
    )
    has_general_term_pattern = bool(
        re.search(
            r"(?:이\s*뭐야|가\s*뭐야|은\s*뭐야|는\s*뭐야|이\s*뭔가요|가\s*뭔가요|은\s*뭔가요|는\s*뭔가요|이\s*무엇|가\s*무엇|은\s*무엇|는\s*무엇|이란\s*뭐|란\s*뭐|이란\?|란\?|이란\s*무엇|란\s*무엇|의?\s*뜻이?\s*뭐|의?\s*개념이?\s*뭐|뜻\s*알려|개념\s*알려|개념\s*설명|뜻\s*설명)",
            msg_intent_lower,
        )
    )
    is_broad_theme_selection = bool(
        current_context.get("intent") == "broad_theme"
        and matched_theme
        and re.search(r"만(?:\s|알려|보|해|$)", msg_intent_lower)
        and not any(p in msg_intent_lower for p in ("뭐야", "뭔가", "무엇", "뜻", "의미", "개념", "정의"))
    )
    is_concept_deep_dive = (
        any(p in msg_intent_lower for p in _DEEP_DIVE_EXCLUSION_PATTERNS)
        and not has_stock_target_keyword
        and (
            current_context.get("intent") == "concept"
            or (
                current_context.get("intent") == "explore"
                and current_context.get("conceptKey")
            )
        )
    )

    financial_subject = has_quote_request or has_financial_subject(msg_intent_lower)
    industry_subject = has_industry_concept(msg_intent_lower)
    contextual_question = bool(_CONTEXTUAL_QUESTION.fullmatch(msg_intent_lower))
    period_follow_up = bool(_PERIOD_FOLLOW_UP.fullmatch(msg_intent_lower))
    profitability_focus = bool(re.search(r"수익성|영업\s*이익률|마진", msg_intent_lower))
    profit_follow_up = bool(re.search(r"^(?:(?:그럼|그러면)\s*)?(?:영업\s*)?이익\s*(?:쪽은|은|는|도)\s*[?？.!]*$", msg_intent_lower))
    concept_follow_up = bool(
        is_concept_follow_up(msg, current_context)
        or (previous_intent == "concept" and current_context.get("conceptKey")
            and (contextual_question or re.fullmatch(r"(?:그럼|그래서)\s*왜\s*중요해\s*[?？.!]*", msg_intent_lower)))
    )
    industry_impact = matched_theme and not matched_companies and (
        financial_subject or bool(re.search(r"(?:주|업종|산업|기업|시장)(?:에|의)", msg_intent_lower))
    ) and bool(
        re.search(r"(?:미치|주|미칠)\s*(?:는|는지|을)?\s*영향|영향(?:을|이|은|은요)?\s*(?:줘|줄|있|뭐|어때)|어떤\s*영향", msg_intent_lower)
    )
    general_financial_question = (
        financial_subject
        and not real_context_ids
        and not contextual_question
        and not matched_theme
        and not discovery
        and bool(re.search(r"왜|원리|의미|무엇|뭐|뭘|어떻게|어디|차이|비교|영향|요건|기준|뜻|개념|알려|설명", msg_intent_lower))
        and not re.search(r"관련주|대표주|테마주|수혜주|대장주|상장사|상장기업|종목\s*(?:추천|알려|찾아)", msg_intent_lower)
    )
    is_concept_query = (
        not matched_companies
        and not is_broad_theme_query
        and not is_greeting_or_meta
        and not is_summary_keyword
        and not is_broad_theme_selection
        and "테마" not in msg_intent_lower
        and (
            general_financial_question
            or (
                not has_stock_target_keyword
                and (
                    is_concept_deep_dive
                    or concept_follow_up
                    or concept_example_request
                    or (len(matched_glossary) >= 2 and (has_concept_comparison_cue or has_definition_cue))
                    or (len(matched_glossary) == 1 and (has_definition_cue or msg.endswith("?")))
                    or (has_general_term_pattern and (financial_subject or industry_subject or matched_theme)
                        and not _is_follow_up_explore_query(msg_intent_lower, current_context))
                )
            )
        )
    ) or industry_impact

    # A group name on its own is not an exchange-listed company name.
    if not matched_companies and re.fullmatch(
        r"삼성\s*(?:을|은|이)?\s*(?:분석|평가|실적|주가|전망|어때).{0,12}", msg_intent_lower
    ):
        return {
            "nextContext": next_context, "intent": "clarify",
            "targetThemeId": None, "targetCompanyIds": [],
            "candidateCompanyIds": ["samsung-elec", "samsung-sdi", "samsung-cnt"],
            "topicSwitched": False, "preferredCanvasTab": "overview", "isCanvasExplicit": False,
            "responseMode": "company_group",
        }

    pair_reference = len(real_context_ids) == 2 and bool(re.search(
        r"둘\s*(?:다|모두)|양사|두\s*(?:기업|회사)\s*(?:다|모두)", msg_intent_lower,
    ))
    # Pair references are resolved against the current comparison before using a fuzzy ticker lookup.
    if (not matched_companies and not matched_theme and not is_broad_theme_query
            and not is_concept_query and not is_greeting_or_meta and not pair_reference):
        allow_lookup = financial_subject or has_stock_target_keyword
        if allow_lookup:
            matched_companies = _try_resolve_external_krx_stock(msg, msg_intent_lower)
        elif re.search(r"분석|평가|어때|전망|(?<!\d)\d{6}(?!\d)", msg_intent_lower):
            matched_companies = _try_resolve_external_krx_stock(msg, msg_intent_lower, allow_lookup=False)

    matched_company = matched_companies[0] if matched_companies else None

    named_ids = [company["id"] for company in matched_companies]
    active_ids = named_ids or list(real_context_ids)
    previous_news = bool(current_context.get("companyNewsFocus")) and (
        not named_ids or set(named_ids).issubset(real_context_ids)
    )
    next_context["companyNewsFocus"] = None
    news_terms = re.search(r"뉴스|기사|소식|보도|원문|이슈", msg_intent_lower)
    recent_followup = re.search(r"더\s*(?:최근|최신)|(?:새|추가)\s*(?:소식|기사|뉴스)", msg_intent_lower)
    contextual_news = financial_subject or re.fullmatch(
        r"(?:(?:그럼|그러면|이\s*회사|그\s*회사|관련|최근|최신|주요)\s*)*"
        r"(?:뉴스|기사|소식|보도|이슈)(?:도|은|는|이|가|을|를)?"
        r"\s*(?:(?:알려|보여|요약해)\s*줘|있어|어때)?\s*[?？.!]*",
        msg_intent_lower,
    )
    news_facts = re.search(r"(?:사실|확정).*(?:기대|전망|관측)|(?:기대|전망|관측).*(?:사실|확정)", msg_intent_lower)
    direct_news = re.search(r"(?:사업|기업).{0,10}직접\s*관련|직접\s*관련된\s*(?:기사|뉴스|소식|내용)", msg_intent_lower)
    if active_ids and len(active_ids) <= 2 and not is_greeting_or_meta and not matched_theme:
        mode = ""
        if previous_news and "원문" in msg_intent_lower and (not named_ids or named_ids == real_context_ids):
            mode = "news_original"
        elif previous_news and recent_followup and not named_ids:
            mode = "news_refresh"
        elif previous_news and news_facts:
            mode = "news_facts"
        elif previous_news and direct_news:
            mode = "news_direct"
        elif news_terms and not has_fin_keyword and not has_price_keyword and not re.search(
            r"투자|매력|평가|살까|사도|매수|매도", msg_intent_lower
        ) and (
            len(named_ids) == 1
            or (len(active_ids) == 1 and not named_ids and contextual_news
                and previous_intent in {"analyze", "evaluate", "summary"})
            or (len(active_ids) == 2 and pair_reference)
        ):
            mode = "company_news"
        if mode:
            intent = "compare" if len(active_ids) == 2 else "analyze"
            theme_id = COMPANIES.get(active_ids[0], {}).get("themeId")
            next_context.update(companyIds=active_ids, themeId=theme_id, intent=intent, companyNewsFocus=True)
            return {
                "nextContext": next_context, "intent": intent,
                "targetThemeId": theme_id, "targetCompanyIds": active_ids,
                "topicSwitched": bool(named_ids and named_ids != real_context_ids),
                "preferredCanvasTab": "news", "isCanvasExplicit": is_canvas_explicit,
                "responseMode": mode,
            }

    role_comparison = re.search(r"(?:하는\s*일|사업|제품).{0,15}(?:어떻게\s*달라|차이)", msg_intent_lower)
    role_profile = re.search(r"어떤\s*(?:회사|기업)|뭐\s*하는\s*(?:회사|기업)|무슨\s*일을?\s*하", msg_intent_lower)
    if role_comparison or (role_profile and len(active_ids) == 1):
        ids = list(dict.fromkeys(named_ids + real_context_ids))[:2] if role_comparison else active_ids
        if len(ids) == (2 if role_comparison else 1):
            theme_id = COMPANIES.get(ids[0], {}).get("themeId")
            next_context.update(companyIds=ids, themeId=theme_id, intent="compare" if role_comparison else "analyze")
            return {
                "nextContext": next_context, "intent": next_context["intent"],
                "targetThemeId": theme_id, "targetCompanyIds": ids,
                "topicSwitched": bool(named_ids and named_ids != real_context_ids),
                "preferredCanvasTab": "overview", "isCanvasExplicit": False,
                "responseMode": "business_roles",
            }

    if not named_ids and real_context_ids and re.search(r"(?:자료\s*)?출처(?:가|는)?\s*(?:뭐|무엇|어디|알려|보여|확인)", msg_intent_lower):
        if previous_news:
            next_context["companyNewsFocus"] = True
        return {
            "nextContext": next_context, "intent": "general",
            "targetThemeId": current_context.get("themeId"), "targetCompanyIds": list(real_context_ids),
            "topicSwitched": False, "preferredCanvasTab": "overview", "isCanvasExplicit": False,
            "responseMode": "previous_sources",
        }

    if not named_ids and re.search(r"(?:확실히|무조건|반드시|100\s*%)\s*(?:오를|상승할|오르는|상승하는)", msg_intent_lower):
        return {
            "nextContext": next_context, "intent": "general",
            "targetThemeId": current_context.get("themeId"), "targetCompanyIds": [],
            "topicSwitched": False, "preferredCanvasTab": "overview", "isCanvasExplicit": False,
            "responseMode": "market_certainty",
        }

    if is_greeting_or_meta and not matched_company:
        return {
            "nextContext": next_context,
            "intent": "general",
            "targetThemeId": next_context.get("themeId"),
            "targetCompanyIds": [],
            "topicSwitched": False,
            "preferredCanvasTab": preferred_canvas_tab,
            "isCanvasExplicit": False,
        }

    if is_concept_query and not matched_company:
        concept_info = resolve_concept_entry(msg, current_context)
        if industry_impact:
            background = industry_impact_background(matched_theme["id"], msg_intent_lower)
            concept_info = {
                **concept_info,
                "financeImpact": True,
                "isKnownGlossaryTerm": False,
                "conceptKey": None,
                "pendingAction": None,
                "suggestions": [],
                "impactBackground": background,
                "answerText": background or (
                    "질문에서 언급한 요인이 업종 수요나 비용에 어떤 영향을 줄 수 있는지 살펴볼 수 있습니다. "
                    "실제 실적이나 주가에 미친 영향을 확인하려면 해당 기간의 기업 자료와 시장 자료가 필요합니다."
                ),
            }
        next_context["intent"] = "concept"
        next_context["conceptKey"] = concept_info.get("conceptKey")
        next_context["pendingAction"] = concept_info.get("pendingAction")
        return {
            "nextContext": next_context,
            "intent": "concept",
            "targetThemeId": matched_theme["id"] if industry_impact else next_context.get("themeId"),
            "targetCompanyIds": [],
            "topicSwitched": False,
            "preferredCanvasTab": preferred_canvas_tab,
            "isCanvasExplicit": False,
            "conceptInfo": concept_info,
            "responseMode": "industry_impact" if industry_impact else "",
        }

    if is_broad_theme_query:
        next_context.update({
            "themeId": None,
            "companyIds": [],
            "exploredCompanyIds": [],
            "previousExploredCompanyIds": [],
            "candidateExhausted": False,
            "intent": "broad_theme",
        })
        return {
            "nextContext": next_context,
            "intent": "broad_theme",
            "targetThemeId": None,
            "targetCompanyIds": [],
            "topicSwitched": True,
            "preferredCanvasTab": preferred_canvas_tab,
            "isCanvasExplicit": False,
        }

    is_compare_keyword = any(
        w in msg_intent_lower for w in ["비교", "어느", "누가", "vs", "차이", "경쟁", "대비", "양사", "두 기업", "둘 중"]
    )
    # Comparing a company with its prior period is not a request for another company.
    period_comparison = re.search(
        r"전년|전분기|전일|(?:전|직전)\s*거래일|작년|지난해|20\d{2}|같은\s*기간|동일\s*기간",
        msg_intent_lower,
    )
    peer_comparison = any(w in msg_intent_lower for w in ["경쟁사", "동종", "다른 기업", "두 기업", "둘 중", "양사"])
    has_pair = len(real_context_ids) == 2 and previous_intent in {"compare", "summary"}
    annual_comparison = (bool(matched_companies) or len(real_context_ids) == 1) and wants_annual_financials(msg_intent_lower)
    if (period_comparison or annual_comparison) and len(matched_companies) <= 1 and not peer_comparison and (not has_pair or matched_companies):
        is_compare_keyword = False
    pair_requested = has_pair and not matched_companies and not matched_theme and bool(re.search(
        r"(?:둘\s*(?:다|모두)|두\s*(?:기업|회사)\s*(?:다|모두)|양사|어디가.{0,10}(?:높|낮|좋|나|크|작))",
        msg_intent_lower,
    ))
    if pair_requested:
        is_compare_keyword = True

    financial_change = has_fin_keyword and bool(re.search(
        r"좋아졌|나빠졌|늘었다|줄었다|증가했|감소했|같은\s*기간|동일\s*기간|흑자\s*전환|적자\s*전환|"
        r"(?:왜|어떻게).{0,10}(?:달라|변했|늘었|줄었)",
        msg_intent_lower,
    ))
    change_cause = bool(re.search(r"왜\s*(?:그렇게\s*)?(?:달라|변|늘|줄)|(?:달라진|변화의)\s*(?:이유|원인)|확인되는\s*(?:이유|원인)", msg_intent_lower))
    is_analyze_follow_up = bool(
        change_cause and current_context.get("financialChangeFocus") and not matched_companies and len(real_context_ids) == 1
    )
    next_context["financialChangeFocus"] = None
    if not has_pair or matched_companies or matched_theme:
        next_context["comparisonFocus"] = None
    is_evaluate_keyword = any(
        w in msg_intent_lower
        for w in [
            "평가", "어때", "괜찮을까", "괜찮나", "괜찮은지", "사도 괜찮", "투자해도 괜찮", "괜찮아?",
            "전망", "투자", "매력", "매력도", "결론", "의견",
            "생각", "판단", "살까", "사도", "좋을까", "어떨까", "장단점", "강점", "리스크 평가",
        ]
    )
    is_analyze_keyword = has_quote_request or any(
        w in msg_intent_lower
        for w in [
            "실적", "재무", "매출", "영업이익", "순이익", "수익성", "성장", "뉴스", "추이", "이유", "원인", "왜",
            "분석", "주가", "시세", "현재가", "얼마", "시총", "시가총액", "per", "pbr", "roe", "부채",
            "배당", "모멘텀", "리스크",
        ]
    )
    is_follow_up_explore = _is_follow_up_explore_query(
        msg_intent_lower,
        current_context,
        has_analyze_or_eval_keyword=(is_analyze_keyword or is_evaluate_keyword),
        is_compare_keyword=is_compare_keyword,
    )

    topic_switched = False

    # Case A: 2+ companies explicitly mentioned -> Compare
    if len(matched_companies) >= 2:
        c1, c2 = matched_companies[0], matched_companies[1]
        if current_context.get("themeId") != c1.get("themeId"):
            next_context["exploredCompanyIds"] = []
            next_context["previousExploredCompanyIds"] = []
        next_context["themeId"] = c1.get("themeId")
        next_context["companyIds"] = [c1["id"], c2["id"]]
        next_context["candidateExhausted"] = False
        next_context["intent"] = "summary" if is_summary_keyword else "compare"
        return {
            "nextContext": next_context,
            "intent": next_context["intent"],
            "targetThemeId": c1.get("themeId"),
            "targetCompanyIds": [c1["id"], c2["id"]],
            "topicSwitched": True,
            "preferredCanvasTab": preferred_canvas_tab,
            "isCanvasExplicit": is_canvas_explicit,
        }

    # Case B: 1 company explicitly mentioned -> Compare (with peer) or Summary or Analyze / Evaluate
    if matched_company:
        comp_theme_id = matched_company.get("themeId")
        if current_context.get("themeId") and comp_theme_id and current_context.get("themeId") != comp_theme_id:
            topic_switched = True
            next_context["exploredCompanyIds"] = []
            next_context["previousExploredCompanyIds"] = []
        else:
            # Preserve previously explored theme companies when drilling down into a single company in the same theme (계획06)
            preserved_explored: List[str] = []
            for cid in (current_context.get("exploredCompanyIds") or []):
                if cid not in preserved_explored and COMPANIES.get(cid, {}).get("themeId") == comp_theme_id:
                    preserved_explored.append(cid)
            if current_context.get("intent") == "explore":
                for cid in (current_context.get("companyIds") or []):
                    if cid not in preserved_explored and COMPANIES.get(cid, {}).get("themeId") == comp_theme_id and not COMPANIES.get(cid, {}).get("isVirtual"):
                        preserved_explored.append(cid)
            if matched_company["id"] not in preserved_explored and not matched_company.get("isVirtual") and comp_theme_id:
                preserved_explored.append(matched_company["id"])
            if preserved_explored:
                next_context["exploredCompanyIds"] = preserved_explored
        next_context["themeId"] = comp_theme_id
        next_context["candidateExhausted"] = False

        if is_compare_keyword:
            prev_ids = [
                cid for cid in (current_context.get("companyIds") or [])
                if cid != matched_company["id"] and not COMPANIES.get(cid, {}).get("isVirtual")
            ]
            if prev_ids:
                peer_id = prev_ids[0]
            elif matched_company["id"] in DEFAULT_REAL_PEER_MAP:
                peer_id = DEFAULT_REAL_PEER_MAP[matched_company["id"]]
            else:
                peers = [
                    c for c in COMPANIES_LIST
                    if c.get("themeId") and c.get("themeId") == comp_theme_id
                    and c["id"] != matched_company["id"]
                    and not c.get("isVirtual")
                ]
                peer_id = peers[0]["id"] if peers else "samsung-elec"

            next_context["companyIds"] = [matched_company["id"], peer_id]
            next_context["intent"] = "compare"
            return {
                "nextContext": next_context,
                "intent": "compare",
                "targetThemeId": comp_theme_id,
                "targetCompanyIds": [matched_company["id"], peer_id],
                "topicSwitched": topic_switched,
                "preferredCanvasTab": preferred_canvas_tab,
                "isCanvasExplicit": is_canvas_explicit,
            }

        next_context["companyIds"] = [matched_company["id"]]
        if financial_change:
            next_context["financialChangeFocus"] = True
        assess_ratios = bool(re.search(r"(?<![a-z])(?:per|pbr)(?![a-z]).*(?:해석|어떻게.{0,10}(?:봐|보|읽))", msg_intent_lower))
        if is_summary_keyword:
            intent = "summary"
        else:
            intent = "evaluate" if is_evaluate_keyword else ("analyze" if is_analyze_keyword else "analyze")
        next_context["intent"] = intent
        return {
            "nextContext": next_context,
            "intent": intent,
            "targetThemeId": comp_theme_id,
            "targetCompanyIds": [matched_company["id"]],
            "topicSwitched": topic_switched,
            "preferredCanvasTab": preferred_canvas_tab,
            "isCanvasExplicit": is_canvas_explicit,
            "responseMode": ("financial_change" if financial_change else "valuation_reading" if assess_ratios else "") if intent == "analyze" else "",
        }

    # Case C: Theme mentioned -> Explore real KRX companies in that theme (or Compare top 2 real stocks)
    if matched_theme:
        if current_context.get("themeId") and current_context.get("themeId") != matched_theme["id"]:
            topic_switched = True
        real_theme_companies = [
            c for c in COMPANIES_LIST
            if c.get("themeId") == matched_theme["id"] and not c.get("isVirtual")
        ]

        if is_compare_keyword and len(real_theme_companies) >= 2:
            ids = [real_theme_companies[0]["id"], real_theme_companies[1]["id"]]
            next_context["themeId"] = matched_theme["id"]
            next_context["companyIds"] = ids
            next_context["candidateExhausted"] = False
            next_context["intent"] = "compare"
            return {
                "nextContext": next_context,
                "intent": "compare",
                "targetThemeId": matched_theme["id"],
                "targetCompanyIds": ids,
                "topicSwitched": topic_switched,
                "preferredCanvasTab": preferred_canvas_tab,
                "isCanvasExplicit": is_canvas_explicit,
            }

        same_theme_follow_up = (
            not topic_switched
            and current_context.get("themeId") == matched_theme["id"]
            and is_follow_up_explore
        )
        return _resolve_theme_explore_batch(
            theme_id=matched_theme["id"],
            msg_lower=msg_lower,
            current_context=current_context,
            next_context=next_context,
            is_follow_up=same_theme_follow_up,
            topic_switched=topic_switched,
            preferred_canvas_tab=preferred_canvas_tab,
            is_canvas_explicit=is_canvas_explicit,
        )

    # Case D: Contextual Follow-Up (anaphora resolution on active real company/theme)
    existing_ids = [
        cid for cid in (current_context.get("companyIds") or [])
        if not COMPANIES.get(cid, {}).get("isVirtual")
    ]
    existing_theme_id = current_context.get("themeId")
    if not existing_theme_id and existing_ids:
        existing_theme_id = COMPANIES.get(existing_ids[0], {}).get("themeId")

    # Follow-up theme exploration ('이거 말고 더 없어?', '다른 관련주는?', '추가로 알려줘', '더 보여줘')
    if existing_theme_id and is_follow_up_explore:
        return _resolve_theme_explore_batch(
            theme_id=existing_theme_id,
            msg_lower=msg_lower,
            current_context=current_context,
            next_context=next_context,
            is_follow_up=True,
            topic_switched=False,
            preferred_canvas_tab=preferred_canvas_tab,
            is_canvas_explicit=is_canvas_explicit,
        )

    if existing_ids:
        # Summary follow-up ("세 줄로 다시 요약해줘", "한 줄로 요약해줘") preserves active companies (L09)
        if is_summary_keyword:
            # Explicitly naming two companies in a summary sets intent=summary.
            # Keep that pair on later summary turns as well; an exploration
            # candidate list must not become a comparison just because it has two entries.
            comparison_context = current_context.get("intent") == "compare" or (
                current_context.get("intent") == "summary" and len(existing_ids) == 2
            )
            target_ids = list(existing_ids[:2]) if comparison_context else [existing_ids[0]]
            return {
                "nextContext": next_context,
                "intent": "summary",
                "targetThemeId": existing_theme_id,
                "targetCompanyIds": target_ids,
                "topicSwitched": False,
                "preferredCanvasTab": preferred_canvas_tab,
                "isCanvasExplicit": is_canvas_explicit,
            }

        # Ambiguous singular reference after a multi-company comparison (CT-07)
        has_ambiguous_singular_pronoun = any(
            w in msg_lower
            for w in ["그 회사", "이 회사", "그 기업", "이 기업", "그 종목", "이 종목", "거기는", "거기 "]
        )
        contextual_comparison = has_pair and bool(re.fullmatch(
            r"(?:(?:그|둘의|두\s*기업(?:의)?)\s*)?(?:차이|수익성)(?:는|가|만\s*보면)?"
            r"\s*(?:왜\s*(?:생겼어|달라)|뭐야|어때|어디가\s*좋아)?\s*[?？.!]*",
            msg_intent_lower,
        ))
        if not (
            financial_subject or contextual_question or period_follow_up or profit_follow_up
            or has_ambiguous_singular_pronoun or contextual_comparison or pair_requested
            or financial_change or is_analyze_follow_up or contextual_news
            or re.search(r"^그럼\s*(?:어느|누가|얼마|왜)|^(?:차트|그래프|캔버스|재무표|상세\s*자료)"
                         r"|^(?:배당|부채|외국인|시가총액|시총|거래량|최근\s*소식)", msg_intent_lower)
        ):
            return _scope_notice(current_context, "scope_clarification")

        if has_pair and not has_ambiguous_singular_pronoun and (profitability_focus or period_follow_up):
            is_compare_keyword = True
        if len(existing_ids) >= 2 and not is_compare_keyword and (
            has_ambiguous_singular_pronoun
            or (has_pair and (is_analyze_keyword or is_evaluate_keyword or contextual_question))
        ):
            candidate_ids = list(existing_ids[:2])
            return {
                "nextContext": next_context,
                "intent": "clarify",
                "targetThemeId": existing_theme_id,
                "targetCompanyIds": [],
                "candidateCompanyIds": candidate_ids,
                "clarificationNeeded": True,
                "topicSwitched": False,
                "preferredCanvasTab": preferred_canvas_tab,
                "isCanvasExplicit": False,
            }

        target_id = existing_ids[0]
        if is_compare_keyword:
            target_ids = list(existing_ids[:2])
            if len(target_ids) == 1:
                peer_id = DEFAULT_REAL_PEER_MAP.get(target_id)
                if not peer_id:
                    current_comp = COMPANIES.get(target_id)
                    t_id = existing_theme_id or (current_comp.get("themeId") if current_comp else None)
                    peers = [
                        c for c in COMPANIES_LIST
                        if t_id and c.get("themeId") == t_id and c["id"] != target_id and not c.get("isVirtual")
                    ]
                    peer_id = peers[0]["id"] if peers else "sk-hynix"
                target_ids.append(peer_id)
            next_context["companyIds"] = target_ids
            next_context["intent"] = "compare"
            focus = ""
            if has_pair:
                if has_news_keyword and pair_requested:
                    focus = "company_news"
                elif "차이" in msg_intent_lower and re.search(r"왜|이유|원인", msg_intent_lower):
                    focus = "profitability_cause" if current_context.get("comparisonFocus") == "profitability" else ""
                elif re.search(r"수익성|영업이익률|마진", msg_intent_lower):
                    focus = "profitability"
                if focus in {"profitability", "profitability_cause"}:
                    next_context["comparisonFocus"] = "profitability"
            return {
                "nextContext": next_context,
                "intent": "compare",
                "targetThemeId": existing_theme_id,
                "targetCompanyIds": target_ids,
                "topicSwitched": False,
                "preferredCanvasTab": "news" if focus == "company_news" else preferred_canvas_tab,
                "isCanvasExplicit": is_canvas_explicit,
                "responseMode": focus,
            }

        if is_evaluate_keyword:
            next_context["companyIds"] = [target_id]
            next_context["intent"] = "evaluate"
            return {
                "nextContext": next_context,
                "intent": "evaluate",
                "targetThemeId": existing_theme_id,
                "targetCompanyIds": [target_id],
                "topicSwitched": False,
                "preferredCanvasTab": preferred_canvas_tab,
                "isCanvasExplicit": is_canvas_explicit,
            }

        if financial_change or is_analyze_follow_up or is_analyze_keyword or contextual_question or period_follow_up or profit_follow_up:
            intent = "analyze"
            next_context["companyIds"] = [target_id]
            next_context["intent"] = intent
            if financial_change or is_analyze_follow_up:
                next_context["financialChangeFocus"] = True
            return {
                "nextContext": next_context,
                "intent": intent,
                "targetThemeId": existing_theme_id,
                "targetCompanyIds": [target_id],
                "topicSwitched": False,
                "preferredCanvasTab": preferred_canvas_tab,
                "isCanvasExplicit": is_canvas_explicit,
                "responseMode": (
                    "financial_change" if financial_change or is_analyze_follow_up
                    else "period_follow_up" if period_follow_up or profit_follow_up
                    else ""
                ),
            }

    return _scope_notice(current_context, "scope_clarification")


def matched_company_in_list(companies: List[Dict[str, Any]]) -> bool:
    return bool(companies)

