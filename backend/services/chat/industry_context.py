"""Resolve follow-ups against the last industry lookup from this session."""
from __future__ import annotations

import re
import unicodedata

from backend.services.chat.question_scope import company_discovery_request


INDUSTRY_FOCUS = "industryDiscoveryFocus"
_OUTER_QUOTE_PAIRS = (
    ('"', '"'),
    ("'", "'"),
    ("“", "”"),
    ("‘", "’"),
    ("「", "」"),
    ("『", "』"),
)


def normalize_user_message(message: str) -> str:
    """Normalize NFKC width, surrounding spaces, and symmetric outer quotes without changing meaning."""
    text = " ".join(unicodedata.normalize("NFKC", str(message or "")).split()).strip()
    changed = True
    while changed and len(text) >= 2:
        changed = False
        for left, right in _OUTER_QUOTE_PAIRS:
            if text.startswith(left) and text.endswith(right) and len(text) > len(left) + len(right):
                inner = text[len(left):-len(right)].strip()
                if inner:
                    text = inner
                    changed = True
                    break
    return text


_LISTED_FOLLOWUP = re.compile(
    r"^(?:(?:그\s*중|이\s*중)(?:에서)?\s*)?(?:(?P<region>국내|한국|우리나라|해외|미국|일본|중국|유럽)\s*)?"
    r"(?:상장사|상장(?:된|한)?\s*(?:종목|기업|회사|업체)|관련주)(?:만|도|는|은)?"
    r"(?:\s*(?:뭐야|어디(?:야|예요)?|(?:알려|보여)\s*(?:줘|주세요)|보기|있어(?:요)?|있나요))?[?？.!]*$"
)
_ANY_MORE = r"(?:있|없)(?:어(?:요)?|나(?:요)?|을까(?:요)?)"
_SHOW_MORE = r"(?:알려|보여|찾아)\s*(?:줘|주세요)"
_IMPLICIT_COMPANIES = re.compile(
    r"(?:(?:그럼|그러면|근데|그래서)\s+)?(?:(?:그게|그건|거기|어떤\s*(?:곳|데|회사|업체|종목)(?:들이?)?)\s*)?"
    r"(?:뭐(?:뭐)?(?:가)?|어디(?:가)?)\s*(?P<more>더\s*|또\s*)?(?:있는데|있나요|있어(?:요)?|있을까(?:요)?|야|예요)[?？.!]*$"
)
_MORE_COMPANIES = re.compile(
    r"^(?:(?:그럼|그러면|근데)\s+)?(?:(?:말해준|나온|방금\s*나온|앞선|앞서\s*나온)\s*(?:곳|데|회사|기업|종목)\s*말고\s*|그\s*외에도\s*)?"
    r"(?:(?:다른|추가로)\s*(?:회사|업체|기업|제조사|곳|데|종목|관련주)(?:들)?(?:도|는|이|은)?|"
    rf"(?:더|또|추가로)\s*(?:어디(?:가)?\s*)?(?:{_ANY_MORE}|{_SHOW_MORE})|(?:이거|여기)\s*말고\s*더\s*{_ANY_MORE})"
    rf"(?:\s*(?:더\s*)?(?:{_ANY_MORE}|{_SHOW_MORE}))?[?？.!]*$"
)
_ROLE_FOLLOWUP = re.compile(r"^(?P<filter>그\s*중(?:에서)?|이\s*중(?:에서)?|그\s*가운데(?:서)?)\s*|^(?:이번엔|이번에는|그러면)\s+")
_COMPANY_REFERENCE = re.compile(
    r"^(?:그\s*중\s*)?(?:(?:그|이|해당|방금\s*본|(?P<ordinal>첫|두|세|네|다섯|여섯|[1-6])\s*번(?:째)?)"
    r"\s*(?:회사|기업|종목)?(?:의|는|은)?\s*"
    r"(?=주가|시세|실적|매출|재무|뉴스|소식|per|pbr|roe)|"
    r"(?=(?:주가|시세|실적|매출|재무|뉴스|소식)(?:도|은|는|이|가|만)?"
    r"(?:\s*(?:어때|얼마|알려|보여|보고|궁금|요약|[?？.!]|$))))", re.I
)
_ORDINALS = dict(zip(("첫", "두", "세", "네", "다섯", "여섯"), range(6)))


def _merge_role_update(saved: dict, request: dict, *, action: str, keep_topic: bool = False) -> dict:
    incompatible = {
        "serviceActivity", "unsupported", "onlyMatching", "relation",
        "defaultRelation", "background", "searchTerms",
    }
    if request["role"] != "supply":
        incompatible.add("buyer")
    if request["role"] != "manufacturing":
        incompatible.add("ownProduction")
    updated = {key: value for key, value in saved.items() if key not in incompatible}
    merged = {
        **updated,
        **request,
        "listedOnly": bool(saved.get("listedOnly")) or bool(request.get("listedOnly")),
        "action": action,
    }
    if keep_topic:
        merged["topic"] = saved["topic"]
        if request.get("topic") and request["topic"] != saved["topic"]:
            merged["filterTopic"] = request["topic"]
    return merged


def industry_followup(message: str, focus: dict | None) -> dict | None:
    if not focus or not (saved := focus.get("request")):
        return None
    cleaned = normalize_user_message(message)
    if not cleaned:
        return None
    if listed := _LISTED_FOLLOWUP.fullmatch(cleaned):
        return {**saved, **({"region": listed["region"]} if listed["region"] else {}),
                "listedOnly": True, "action": "filter"}
    if _MORE_COMPANIES.fullmatch(cleaned):
        return {**saved, "action": "more"}
    if implicit := _IMPLICIT_COMPANIES.fullmatch(cleaned):
        if implicit["more"]:
            return {**saved, "action": "more"}
        return {**saved, "action": "filter" if focus.get("companies") else "search"}
    if prefix := _ROLE_FOLLOWUP.match(cleaned):
        tail = cleaned[prefix.end():].strip()
        request = company_discovery_request(f"{saved['topic']} {tail}")
        if request and request.get("explicitRole") and request["topic"] == saved["topic"]:
            return _merge_role_update(saved, request, action="filter" if prefix["filter"] else "search")
        # Subset role filter on already returned companies (e.g. "그중 실제로 매장에 주문 서비스를 운영하는 곳만 보여줘.")
        if prefix["filter"] and tail:
            narrowed = company_discovery_request(tail)
            if narrowed and narrowed.get("explicitRole") and not narrowed.get("unsupported"):
                return _merge_role_update(saved, narrowed, action="filter", keep_topic=True)
    if _COMPANY_REFERENCE.search(cleaned):
        return {**saved, "action": "reference"}
    return None


def stock_reference_message(message: str, focus: dict) -> str:
    companies = focus.get("companies") or []
    cleaned = normalize_user_message(message)
    reference = _COMPANY_REFERENCE.match(cleaned)
    if not reference:
        return ""
    ordinal = reference["ordinal"]
    index = _ORDINALS.get(ordinal, int(ordinal) - 1 if ordinal and ordinal.isdigit() else 0)
    if (ordinal or len(companies) == 1) and index < len(companies) and companies[index].get("ticker"):
        return f"{companies[index]['name']} {cleaned[reference.end():]}"
    return ""
