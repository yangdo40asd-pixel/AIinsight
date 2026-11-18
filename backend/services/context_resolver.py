"""
Multi-turn Conversation Context Resolver & Intent Classifier.
- Prioritizes REAL KRX listed companies (never defaults to virtual fixture companies unless explicitly named).
- Handles casual greetings, meta questions ("지금 MOCK데이터만 사용중인거야?"), financial concepts (PER/PBR/ROE/EPS/BPS),
  broad market theme questions ("요즘 관심 가질 만한 테마주 알려줘"), 3-line summary requests ("세 줄로 다시 요약해줘"),
  and ambiguous pronoun clarification ("그 회사는 어때?" after comparing two companies).
- Dynamically resolves any Korean listed stock via `market_client.search_krx_stock_sync` without forcing a false themeId.
"""
from __future__ import annotations
import re
from typing import Any, Dict, List, Optional
from backend.adapters.catalog import THEMES, COMPANIES, COMPANIES_LIST
from backend.adapters.market_client import (
    NAME_TO_TICKER,
    COMPANY_NAME_MAP,
    search_krx_stock_sync,
)
from backend.services.term_glossary import match_glossary_terms, resolve_concept_entry, is_concept_follow_up
from backend.services.company_roles import wants_company_roles
from backend.services.market_brief import resolve_market_intent

THEME_SYNONYMS: Dict[str, List[str]] = {
    "semiconductor": ["반도체", "ai 반도체", "ai반도체", "hbm", "칩", "파운드리", "메모리", "패키징", "웨이퍼"],
    "robotics": ["로봇", "휴머노이드", "자동화", "스마트팩토리", "협동로봇", "감속기", "액추에이터"],
    "secondary-battery": ["2차전지", "이차전지", "배터리", "양극재", "음극재", "전고체", "전기차", "ess"],
    "power-infra": ["전력", "전력설비", "전력인프라", "변압기", "전력망", "송배전", "차단기", "그리드"],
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


def _prioritize_by_sub_role(companies: List[Dict[str, Any]], msg_lower: str) -> List[Dict[str, Any]]:
    """If the user mentions a supply-chain sub-segment (e.g., 소재, 양극재, 동박, 셀, 장비, 기판, 감속기, 전선, 변압기), prioritize matching candidates."""
    sub_role_keywords = [
        "양극재", "음극재", "동박", "전구체", "분리막", "소재", "셀",
        "장비", "소켓", "테스트", "기판", "패키징", "후공정",
        "감속기", "액추에이터", "물류", "협동로봇", "다관절", "자율주행",
        "변압기", "케이블", "전선", "해저", "배전",
    ]
    matched_roles = [kw for kw in sub_role_keywords if kw in msg_lower]
    if not matched_roles:
        return companies

    def _score(comp: Dict[str, Any]) -> int:
        text = " ".join([
            str(comp.get("roleTag", "")),
            str(comp.get("description", "")),
            str(comp.get("businessSummary", "")),
        ]).lower()
        return 0 if any(kw in text for kw in matched_roles) else 1

    return sorted(companies, key=_score)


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

    if not is_follow_up or topic_switched:
        prioritized = _prioritize_by_sub_role(real_theme_companies, msg_lower)
        initial_ids = [c["id"] for c in prioritized[:INITIAL_EXPLORE_COUNT]]
        next_context["themeId"] = theme_id
        next_context["companyIds"] = initial_ids
        next_context["exploredCompanyIds"] = list(initial_ids)
        next_context["previousExploredCompanyIds"] = []
        next_context["candidateExhausted"] = False
        next_context["intent"] = "explore"
        return {
            "nextContext": next_context,
            "intent": "explore",
            "targetThemeId": theme_id,
            "targetCompanyIds": initial_ids,
            "previousCompanyIds": [],
            "isFollowUpExplore": False,
            "candidateExhausted": False,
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
    if not already_seen:
        already_seen = [c["id"] for c in real_theme_companies[:INITIAL_EXPLORE_COUNT]]

    remaining = [c for c in real_theme_companies if c["id"] not in already_seen]
    remaining = _prioritize_by_sub_role(remaining, msg_lower)
    next_batch_ids = [c["id"] for c in remaining[:FOLLOW_UP_EXPLORE_COUNT]]

    if not next_batch_ids:
        # Candidate exhaustion: preserve active theme and previously explored companies
        preserved_ids = [
            cid for cid in (current_context.get("companyIds") or [])
            if not COMPANIES.get(cid, {}).get("isVirtual")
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
        "topicSwitched": False,
        "preferredCanvasTab": preferred_canvas_tab,
        "isCanvasExplicit": is_canvas_explicit,
    }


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


def _try_resolve_external_krx_stock(msg: str, msg_lower: str) -> List[Dict[str, Any]]:
    """Checks if the user mentioned a known or searchable KRX stock outside the base 17 companies."""
    found: List[Dict[str, Any]] = []
    # Sort NAME_TO_TICKER by descending name length so longer names ('에코프로비엠') match before shorter prefixes ('에코프로')
    matched_spans: List[tuple[int, int]] = []
    for name_lower, ticker in sorted(NAME_TO_TICKER.items(), key=lambda kv: len(kv[0]), reverse=True):
        start_idx = 0
        while True:
            pos = msg_lower.find(name_lower, start_idx)
            if pos == -1:
                break
            end = pos + len(name_lower)
            start_idx = pos + 1
            if any(s <= pos and end <= e for s, e in matched_spans):
                continue
            matched_spans.append((pos, end))
            existing = next((c for c in COMPANIES_LIST if c.get("ticker") == ticker), None)
            if existing:
                if existing not in found:
                    found.append(existing)
            else:
                cid = f"krx-{ticker}"
                display_name = COMPANY_NAME_MAP.get(cid, name_lower.upper())
                comp = _ensure_dynamic_company(cid, display_name, ticker)
                found.append(comp)
            break
    if found:
        return found

    # Extract candidate company token before keywords like 주가, 실적, 전망, 분석, 어때, 비교, 얼마
    m = re.search(r"([가-힣A-Za-z0-9]{2,12})\s*(?:주가|실적|재무|전망|분석|어때|얼마|시세|뉴스|공시|살까|사도|투자)", msg)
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


def _match_companies_in_message(msg_lower: str) -> List[Dict[str, Any]]:
    """Matches companies in order of appearance while ignoring substring collisions (e.g., '에코프로' inside '에코프로비엠', 'LS' inside 'LS일렉트릭')."""
    all_occurrences: List[tuple[int, int, Dict[str, Any]]] = []
    for c in COMPANIES_LIST:
        cid = c["id"]
        synonyms = COMPANY_SYNONYMS.get(cid, [])
        candidates = [c["name"].lower(), cid.lower()] + [s.lower() for s in synonyms]
        for pat in candidates:
            if not pat:
                continue
            start_idx = 0
            while True:
                pos = msg_lower.find(pat, start_idx)
                if pos == -1:
                    break
                end = pos + len(pat)
                start_idx = pos + 1
                # Short ASCII tokens like 'ls' or 'spg' must not match inside longer Latin words or 'ls일렉트릭'
                if pat in ("ls", "spg"):
                    before_ok = pos == 0 or not msg_lower[pos - 1].isalnum()
                    after_char = msg_lower[end] if end < len(msg_lower) else ""
                    after_ok = not after_char.isalnum() and after_char not in ("일", "전", "머", "마", "네", "에", "증")
                    if not (before_ok and after_ok):
                        continue
                all_occurrences.append((pos, end, c))

    # Filter out occurrences whose span [pos, end) is strictly contained within another company's match span
    filtered_occurrences: List[tuple[int, int, Dict[str, Any]]] = []
    for pos, end, comp in all_occurrences:
        is_subspan = any(
            pos2 <= pos and end <= end2 and (end - pos) < (end2 - pos2) and comp2["id"] != comp["id"]
            for pos2, end2, comp2 in all_occurrences
        )
        if not is_subspan:
            filtered_occurrences.append((pos, end, comp))

    matched_with_pos: List[tuple[int, Dict[str, Any]]] = []
    seen_cids = set()
    for pos, _end, comp in sorted(filtered_occurrences, key=lambda x: (x[0], -(x[1] - x[0]))):
        cid = comp["id"]
        if cid not in seen_cids:
            seen_cids.add(cid)
            matched_with_pos.append((pos, comp))

    matched_with_pos.sort(key=lambda x: x[0])
    return [c for _, c in matched_with_pos]


_BARE_ACCEPTANCE_PHRASES = {
    "응", "네", "예", "그래", "그래요", "좋아", "좋아요", "ㅇㅇ", "어", "웅",
    "살펴볼래", "살펴볼래요", "살펴보자", "볼래", "볼래요",
}
_PENDING_ACCEPTANCE_PHRASES = _BARE_ACCEPTANCE_PHRASES | {
    "알려줘", "알려주세요", "보여줘", "보여주세요",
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


def resolve_context(message: str, current_context: Dict[str, Any]) -> Dict[str, Any]:
    msg = (message or "").strip()
    msg_lower = msg.lower()
    msg_norm = re.sub(r"\s+", " ", re.sub(r"[?？!！.,~]+", " ", msg_lower)).strip()

    pending_action = current_context.get("pendingAction")
    next_context = dict(current_context)
    # Always consume/clear pendingAction on the next turn so stale proposals never resurrect
    next_context["pendingAction"] = None

    if wants_company_roles(msg) and current_context.get('companyIds'):
        # Reorganize the companies the user already saw; do not select a peer
        # or issue another batch of market requests for a presentation change.
        return {
            'nextContext': next_context, 'intent': 'general',
            'targetThemeId': current_context.get('themeId'),
            'targetCompanyIds': list(current_context['companyIds']),
            'topicSwitched': False, 'preferredCanvasTab': 'overview',
            'isCanvasExplicit': False, 'responseMode': 'company_roles',
        }

    is_canvas_explicit = any(
        w in msg_lower
        for w in ["차트", "그래프", "캔버스", "재무표", "표로", "표 보여", "상세 자료", "엑셀"]
    )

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

    # 1. Match Companies (preserving order of appearance in message, substring-safe)
    matched_companies: List[Dict[str, Any]] = _match_companies_in_message(msg_lower)

    market_intent = resolve_market_intent(msg, previous_intent=current_context.get("intent") or "")
    if (isinstance(pending_action, dict) and pending_action.get("type") == "world_market_brief"
            and msg_norm in _PENDING_ACCEPTANCE_PHRASES):
        market_intent = "market_brief"
    if not matched_companies and market_intent:
        next_context.update(
            themeId=None, companyIds=[], intent=market_intent,
            exploredCompanyIds=[], previousExploredCompanyIds=[], candidateExhausted=False,
            pendingAction={"type": "world_market_brief"} if market_intent == "market_summary" else None,
        )
        return {
            "nextContext": next_context,
            "intent": market_intent,
            "targetThemeId": None,
            "targetCompanyIds": [],
            "topicSwitched": bool(current_context.get("companyIds") or current_context.get("themeId")),
            "preferredCanvasTab": "overview",
            "isCanvasExplicit": False,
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

    # 2. Match Themes
    matched_theme = None
    for t in THEMES:
        tid = t["id"]
        synonyms = THEME_SYNONYMS.get(tid, [])
        if (
            t["name"].lower() in msg_intent_lower
            or tid.lower() in msg_intent_lower
            or any(k in msg_intent_lower for k in synonyms)
        ):
            matched_theme = t
            break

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

    is_greeting_or_meta = any(
        w in msg_intent_lower
        for w in [
            "안녕", "반가워", "반갑", "하이", "hello", "hi",
            "넌 누구", "누구야", "무슨 기능", "도움말", "사용법",
            "mock", "모크", "목데이터", "가짜 데이터", "실제 데이터", "무슨 데이터", "어디 데이터", "데이터 출처", "자료 출처", "출처가 뭐",
            "고마워", "감사합니다", "오케이", "알겠어",
        ]
    ) and not matched_companies and not matched_theme

    is_summary_keyword = any(
        w in msg_intent_lower
        for w in [
            "세 줄", "세줄", "3줄", "한 줄", "한줄", "한 문장",
            "다시 요약", "짧게 요약", "핵심만 요약", "간단히 요약", "요약해줘", "요약해 줘", "쉽게 요약",
        ]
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

    is_concept_query = (
        not matched_companies
        and not is_broad_theme_query
        and not is_greeting_or_meta
        and not is_summary_keyword
        and not has_stock_target_keyword
        and not is_broad_theme_selection
        and "테마" not in msg_intent_lower
        and (
            is_concept_deep_dive
            or is_concept_follow_up(msg, current_context)
            or (len(matched_glossary) >= 2 and (has_concept_comparison_cue or has_definition_cue))
            or (len(matched_glossary) == 1 and (has_definition_cue or msg.endswith("?")))
            or (has_general_term_pattern and not _is_follow_up_explore_query(msg_intent_lower, current_context))
        )
    )

    # If no catalog company matched, no theme matched, and not a broad theme or concept query, check external KRX stock
    if not matched_companies and not matched_theme and not is_broad_theme_query and not is_concept_query:
        matched_companies = _try_resolve_external_krx_stock(msg, msg_intent_lower)

    matched_company = matched_companies[0] if matched_companies else None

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
        next_context["intent"] = "concept"
        next_context["conceptKey"] = concept_info.get("conceptKey")
        next_context["pendingAction"] = concept_info.get("pendingAction")
        return {
            "nextContext": next_context,
            "intent": "concept",
            "targetThemeId": next_context.get("themeId"),
            "targetCompanyIds": [],
            "topicSwitched": False,
            "preferredCanvasTab": preferred_canvas_tab,
            "isCanvasExplicit": False,
            "conceptInfo": concept_info,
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
    period_comparison = re.search(r"전년|전분기|작년|지난해|20\d{2}", msg_intent_lower)
    peer_comparison = any(w in msg_intent_lower for w in ["경쟁사", "동종", "다른 기업", "두 기업", "둘 중"])
    if period_comparison and len(matched_companies) <= 1 and not peer_comparison:
        is_compare_keyword = False
    is_evaluate_keyword = any(
        w in msg_intent_lower
        for w in [
            "평가", "어때", "괜찮을까", "괜찮나", "괜찮은지", "사도 괜찮", "투자해도 괜찮", "괜찮아?",
            "전망", "투자", "매력", "매력도", "결론", "의견",
            "생각", "판단", "살까", "사도", "좋을까", "어떨까", "장단점", "강점", "리스크 평가",
        ]
    )
    is_analyze_keyword = any(
        w in msg_intent_lower
        for w in [
            "실적", "재무", "매출", "영업이익", "수익성", "성장", "뉴스", "추이", "이유", "원인", "왜",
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
    # Allow virtual company follow-up ONLY if the user was explicitly analyzing a single virtual company
    raw_existing = current_context.get("companyIds") or []
    if len(raw_existing) == 1 and COMPANIES.get(raw_existing[0], {}).get("isVirtual"):
        existing_ids = raw_existing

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
        if len(existing_ids) >= 2 and not is_compare_keyword and (
            current_context.get("intent") == "compare" or has_ambiguous_singular_pronoun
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
            return {
                "nextContext": next_context,
                "intent": "compare",
                "targetThemeId": existing_theme_id,
                "targetCompanyIds": target_ids,
                "topicSwitched": False,
                "preferredCanvasTab": preferred_canvas_tab,
                "isCanvasExplicit": is_canvas_explicit,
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

        if is_analyze_keyword or any(
            w in msg_lower for w in ["그럼", "그러면", "왜", "어떻게", "쉽게", "더 자세히", "앞으로"]
        ):
            intent = "analyze"
            next_context["companyIds"] = [target_id]
            next_context["intent"] = intent
            return {
                "nextContext": next_context,
                "intent": intent,
                "targetThemeId": existing_theme_id,
                "targetCompanyIds": [target_id],
                "topicSwitched": False,
                "preferredCanvasTab": preferred_canvas_tab,
                "isCanvasExplicit": is_canvas_explicit,
            }

    # Case E: Unrecognized general question without any prior company context -> General conversational response
    return {
        "nextContext": next_context,
        "intent": "general",
        "targetThemeId": existing_theme_id,
        "targetCompanyIds": [],
        "topicSwitched": False,
        "preferredCanvasTab": preferred_canvas_tab,
        "isCanvasExplicit": False,
    }


def matched_company_in_list(companies: List[Dict[str, Any]]) -> bool:
    return bool(companies)

