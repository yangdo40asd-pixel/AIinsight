"""Constrain generated market explanations to their saved card evidence."""
from __future__ import annotations

from collections import Counter
from decimal import Decimal
import json
import re

from backend.adapters.world_market import DOMESTIC_INDICES, REGION_INDICES

_OFFICIAL_NAMES = {
    name for indices in (*REGION_INDICES.values(), DOMESTIC_INDICES) for _, name in indices
}
_EXTRA_INDEX_ALIASES = {
    "S&P 500": ("S&P500",), "나스닥 종합": ("나스닥",),
    "독일 DAX": ("DAX",), "영국 FTSE 100": ("FTSE100", "FTSE 100", "FTSE"),
    "홍콩 항셍": ("항셍",), "닛케이 225": ("닛케이",), "유로스톡스 50": ("유로스톡스",),
}
_INDEX_ALIASES = {name: (name, *_EXTRA_INDEX_ALIASES.get(name, ())) for name in _OFFICIAL_NAMES}
_REGION_NAMES = {
    "미국": ("미국", "뉴욕", "월가"),
    "유럽": ("유럽",),
    "아시아·한국": ("아시아",),
}
_COUNTRY_INDICES = {
    "독일": {"독일 DAX"}, "영국": {"영국 FTSE 100"}, "프랑스": set(),
    "일본": {"닛케이 225"}, "홍콩": {"홍콩 항셍"}, "중국": {"상하이종합"},
    "대만": set(), "인도": set(), "한국": {"코스피", "코스닥"}, "국내": {"코스피", "코스닥"},
}
_CAUSE = re.compile(r"때문|덕분|영향으로|여파|힘입|원인|요인|이끌|끌어올|끌어내|주도했|밀어올|반응해|영향을\s*받")
_UP = re.compile(r"상승|올랐|오르|급등|강세|반등")
_DOWN = re.compile(r"하락|내렸|내리|급락|약세|밀렸")
_UNCHANGED = re.compile(r"보합|제자리")
_MIXED = re.compile(r"엇갈|혼조|갈렸|반대로|서로\s*달랐")
_TIME = re.compile(r"오늘|어제|지난주|내일|전날|금일|이번\s*주")
_LINK_OR_FORMAT = re.compile(r"https?[:/]|(?:[a-z0-9-]+\.)+[a-z]{2,}|[<>{}\[\]\x00-\x1f]|```|\*\*|__", re.I)
_INVESTMENT_ADVICE = re.compile(r"매수|매도|매매|투자.{0,6}(?:추천|권유|권장)")
_DISPLAYED_AMOUNT = re.compile(r"\d[\d,.]*\s*(?:%|포인트|[조억만]?\s*원)")
_NEWS_TOPICS = re.compile(r"금리|환율|국채|인플레이션|선물|외국인|순매수|순매도|유가|원유|관세|실적|공시|반도체|대형주|소형주")
_FORECAST = re.compile(r"상승할|하락할|오를|내릴|반등할|급락할|예상됩니다|전망됩니다|확실합니다")
_NEGATED_MOVE = re.compile(r"(?:상승|하락|급등|급락|반등|반락|오르|내리).{0,6}(?:하지\s*않|지\s*않|못했|아니)")
_RANK = re.compile(r"가장|제일|최고|최저|상승\s*폭이\s*최대|낙폭이\s*최대")
_MARKET_SUBJECT = re.compile(r"지수|증시|거래|시장")


def build_market_generation(brief: dict, *, max_lines: int | None = None) -> dict | None:
    """Select only cards the answer can display, with server-issued citation IDs."""
    if brief.get("sourcesOnly") or brief.get("compactRepeat"):
        return None
    issues = [
        (position, issue) for position, issue in enumerate(brief.get("issues") or [])
        if issue.get("title")
    ]
    if max_lines is not None:
        issues = issues[:max(0, max_lines - bool(brief.get("metrics")))]
    cards = []
    for position, issue in issues:
        card = _card(f"market-{position}", position, issue, brief.get("indexMoves") or [])
        if card:
            cards.append(card)
    if (not issues and brief.get("indexMoves") and (max_lines is None or max_lines > 1)):
        overview = {
            **brief, "region": "한국", "title": "국내 지수 흐름", "evidenceLevel": "index_only", "analysis": "",
        }
        if card := _card("market-overview", None, overview, []):
            cards.append(card)
    return {"cards": cards, "maxLines": max_lines} if cards else None


def _card(card_id: str, position: int | None, issue: dict, context_moves: list[dict]) -> dict | None:
    sources = {
        f"{card_id}-source-{index}": {"label": source["label"], "date": source.get("date")}
        for index, source in enumerate(issue.get("sources") or []) if source.get("url")
    }
    level = issue.get("evidenceLevel", "background")
    if not sources or level == "unavailable":
        return None
    return {
        "cardId": card_id,
        "position": position,
        "region": issue["region"],
        "title": issue["title"],
        "evidenceLevel": level,
        "metrics": issue.get("metrics", ""),
        "indexMoves": issue.get("indexMoves", context_moves),
        "contextOnlyMoves": "indexMoves" not in issue,
        "reference": issue.get("evidenceAnalysis", issue.get("analysis", "")),
        "reportedContext": issue.get("reportedContext", ""),
        "sources": sources,
    }


def inspect_market_generation(text: str, request: dict) -> tuple[dict[str, str], list[str]]:
    """Validate each submitted explanation against its intended card."""
    if len(text) > 10_000:
        return {}, ["market_output_size"]
    try:
        payload = json.loads(text)
    except (ValueError, RecursionError):
        return {}, ["market_output_shape"]
    if not isinstance(payload, dict) or set(payload) != {"sections"} or not isinstance(payload["sections"], list):
        return {}, ["market_output_shape"]
    cards = {card["cardId"]: card for card in request["cards"]}
    submitted = [section for section in payload["sections"]
                 if isinstance(section, dict) and isinstance(section.get("cardId"), str)]
    counts = Counter(section["cardId"] for section in submitted)
    accepted = {}
    findings = ["market_unknown_card"] if set(counts) - set(cards) else []
    for card_id, card in cards.items():
        if counts[card_id] != 1:
            reason = "market_duplicate_card" if counts[card_id] else "market_missing_card"
            findings.append(f"{reason}:{card_id}")
            continue
        section = next(section for section in submitted if section["cardId"] == card_id)
        if reason := _validate_section(section, card):
            findings.append(f"{reason}:{card_id}")
        else:
            accepted[card_id] = section["text"].strip()
    return accepted, findings


def _validate_section(section: dict, card: dict) -> str:
    if set(section) != {"cardId", "sourceIds", "text"} or not isinstance(section.get("text"), str):
        return "market_output_shape"
    sources = section["sourceIds"]
    if (not isinstance(sources, list) or not sources or any(not isinstance(source, str) for source in sources)
            or len(set(sources)) != len(sources) or not set(sources) <= set(card["sources"])):
        return "market_source_mismatch"
    text = section["text"].strip()
    if not 12 <= len(text) <= 280 or _LINK_OR_FORMAT.search(text) or not re.search(r"[가-힣]", text):
        return "market_invalid_text"
    if _INVESTMENT_ADVICE.search(re.sub(r"순\s*매[수도]", "", text)):
        return "market_investment_advice"
    reference = f"{card['title']} {card['reference']} {card['metrics']}"
    moves = card["indexMoves"]
    named = {move["name"] for move in moves}
    allowed_names = _named_indices(reference) | named
    if not _named_indices(text) <= allowed_names:
        return "market_index_mismatch"
    without_names = text
    if terms := [alias for name in allowed_names for alias in _INDEX_ALIASES.get(name, (name,))]:
        without_names = re.sub("|".join(map(re.escape, sorted(terms, key=len, reverse=True))), "", text, flags=re.I)
    if re.search(r"\d", without_names) or _TIME.search(text):
        return "market_quantity_or_date"
    if not _region_matches(text, card["region"], reference, allowed_names):
        return "market_region_mismatch"
    text_topics = set(_NEWS_TOPICS.findall(text))
    if any(topic not in reference for topic in text_topics):
        return "market_unverified_background"
    issue_topics = set(_NEWS_TOPICS.findall(card["title"]))
    if card["contextOnlyMoves"] and issue_topics and not text_topics.intersection(issue_topics):
        return "market_issue_not_explained"
    if not (text_topics or _named_indices(text) or _MARKET_SUBJECT.search(text)):
        return "market_subject_missing"
    if _NEGATED_MOVE.search(text) or _RANK.search(text):
        return "market_unverified_comparison"
    if _FORECAST.search(text):
        return "market_unverified_forecast"
    if reason := _check_index_state(text, moves, context_only=card["contextOnlyMoves"]):
        return reason
    if not moves and any(regex.search(text) and not regex.search(reference) for regex in (_UP, _DOWN, _UNCHANGED, _MIXED)):
        return "market_direction_mismatch"
    # Causal evidence is attached as a server-authored excerpt. Generated text
    # explains the observed movement or event without claiming a new cause.
    if _CAUSE.search(text):
        return "market_unverified_cause"
    return ""


def _region_matches(text: str, region: str, reference: str, names: set[str]) -> bool:
    aliases = _REGION_NAMES.get(region, _REGION_NAMES["아시아·한국"])
    known_region = all(alias in aliases or alias not in text or alias in reference
                       for region_aliases in _REGION_NAMES.values() for alias in region_aliases)
    return known_region and all(country not in text or country in reference or indices & names
                                for country, indices in _COUNTRY_INDICES.items())


def _named_indices(text: str) -> set[str]:
    lowered = text.lower()
    return {name for name, aliases in _INDEX_ALIASES.items() if any(alias.lower() in lowered for alias in aliases)}


def _check_index_state(text: str, moves: list[dict], *, context_only: bool) -> str:
    if not moves:
        return ""
    for clause in re.split(r"(?<=[.!?])\s+|,|지만|반면|(?:했고|였고|었고)\s+", text):
        named = _named_indices(clause)
        mentioned = [move for move in moves if move["name"] in named]
        if not mentioned and context_only and not re.search(r"지수|증시|시장 전체", clause):
            continue
        scoped = mentioned or moves
        dates = {(move["sessionDate"], move["state"]) for move in scoped}
        if ((re.search(r"장중|개장", clause) and all(state != "open" for _, state in dates))
                or (re.search(r"마감|장\s*종료|거래를\s*마쳤", clause) and all(state != "closed" for _, state in dates))
                or (len(dates) > 1 and re.search(r"동시|같은\s*(?:날|거래일|장)", clause))):
            return "market_session_mismatch"
        changes = [Decimal(move["changePct"]) for move in scoped]
        directions = {1 if change > 0 else -1 if change < 0 else 0 for change in changes}
        stated = {direction for regex, direction in ((_UP, 1), (_DOWN, -1), (_UNCHANGED, 0)) if regex.search(clause)}
        if ((stated and not stated <= directions) or (_MIXED.search(clause) and len(directions) == 1)
                or (len(stated) == 1 and len(directions) > 1 and not _MIXED.search(clause))
                or (len(stated) > 1 and len(mentioned) > 1)):
            return "market_direction_mismatch"
    return ""


def merge_market_generation(brief: dict, text: str, request: dict) -> tuple[dict, list[str]]:
    accepted, findings = inspect_market_generation(text, request)
    if not accepted:
        return brief, findings
    issues = list(brief.get("issues") or [])
    result = {**brief, "issues": issues}
    for card in request["cards"]:
        if (explanation := accepted.get(card["cardId"])) is None:
            continue
        position = card["position"]
        if position is None:
            result["lead"] = " ".join(filter(None, (explanation, brief.get("lead"))))
        else:
            issue = issues[position]
            context = card["reportedContext"]
            if not context and _DISPLAYED_AMOUNT.search(card["reference"]):
                context = card["reference"]
            issues[position] = {**issue, "evidenceAnalysis": issue["analysis"],
                                "analysis": " ".join(filter(None, (explanation, context)))}
    return result, findings
