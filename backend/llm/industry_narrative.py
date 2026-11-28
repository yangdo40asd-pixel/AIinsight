"""Validate generated explanations against the already accepted business evidence."""
from __future__ import annotations

import re
import unicodedata

from backend.llm.turn_output import read_json


_ROLES = {
    "manufacturing": r"제조|생산|양산|만들|제작",
    "development": r"개발|개발사",
    "operation": r"운영|운영사",
    "supply": r"납품|공급",
    "release": r"출시|선보|내놓|내놨",
    "business": r"사업|영위|전개|수주|수출|제공|구축|보급|유통|판매|제작|취급|서비스",
}
_ROLE_CLAIMS = {
    role: re.compile(
        rf"(?:{verbs})(?=\s*(?:하|한|해|했|을|를|된|되|기업|업체|회사|법인|사\b|고|며|어|었|니까|기\b|사업|중\b))"
    )
    for role, verbs in _ROLES.items()
}
_QUANTITY = re.compile(r"[a-zA-Z]*\d+(?:[.,]\d+)*[a-zA-Z%]*")
_PRODUCT = re.compile(r"[‘“「『]([^’”」』\n]{2,64})[’”」』]")
_TOKEN = re.compile(r"[가-힣]{2,}|[A-Za-z][A-Za-z0-9-]{1,}")
_SUFFIX = re.compile(r"(?:으로부터|에서는|에서도|으로는|으로|에서|되는|하는|하며|라고|에게|이다|에는|은|는|을|를|이|가|의|에|도)$")
_STOP_WORDS = {"기업", "회사", "제품", "서비스", "관련", "사용", "있어요", "입니다", "합니다", "제공", "통해", "있습니다"}
_FORBIDDEN = re.compile(
    r"https?\s*:|[\[\]{}<>\x60\n]|투자\s*추천|매수\s*권|매도\s*권|"
    r"(?:시장|업계)[^.!?]{0,15}(?:선도|주도|장악|선두)|(?:대표|선두)\s*주자|(?:시장|제조사)\s*점유율"
)
_STRENGTH = re.compile(r"직접|자체|단독|독점|최초|유일|최대|최고|세계\s*\d+위")


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(text.split())


def _terms(text: str) -> set[str]:
    return {
        word for token in _TOKEN.findall(_plain(text))
        if len(word := _SUFFIX.sub("", token)) > 1 and word not in _STOP_WORDS
    }


def read_industry_narrative(text: str, request: dict) -> tuple[dict[str, tuple[str, str]], list[str]]:
    """Accept one short sourced explanation per candidate, including all required IDs."""
    parsed = read_json(text)
    rows = parsed.get("items")
    candidates = {item["id"]: item for item in request["candidates"]}
    if not isinstance(rows, list) or len(rows) != len(candidates):
        return {}, ["industry_narrative_coverage"]

    explanations = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"id", "source", "quote", "text"} or not all(
            isinstance(value, str) for value in row.values()
        ):
            return {}, ["industry_narrative_structure"]
        key, source, quote, summary = (row[field].strip() for field in ("id", "source", "quote", "text"))
        candidate = candidates.get(key)
        if not candidate or key in explanations or not 12 <= len(summary) <= 360 or _FORBIDDEN.search(summary):
            return {}, ["industry_narrative_structure"]
        passage = next((item["text"] for item in candidate["passages"] if item["id"] == source), "")
        excerpt = _plain(quote).rstrip(".!?。…")
        if not 8 <= len(excerpt) <= 260 or excerpt not in _plain(passage):
            return {}, ["industry_narrative_unbound_quote"]
        # Retain attribution, direction and uncertainty on event-sensitive claims.
        if candidate["role"] == "exposure" and _plain(summary).rstrip(".") != _plain(candidate["exposureQuote"]).rstrip("."):
            return {}, ["industry_narrative_unbound_exposure"]
        if any(
            other != key and _plain(item["company"]) in _plain(summary)
            and _plain(item["company"]) not in _plain(candidate["company"])
            for other, item in candidates.items()
        ):
            return {}, ["industry_narrative_company_mismatch"]
        usage = _plain(candidate.get("usage", "")).replace(" ", "")
        if usage and usage not in _plain(summary).replace(" ", ""):
            return {}, ["industry_narrative_missing_usage"]
        required_sources = candidate.get("requiredSources", [])
        if required_sources:
            if not _ROLE_CLAIMS[candidate["role"]].search(summary):
                return {}, ["industry_narrative_missing_role"]
            passage = "\n".join(item["text"] for item in candidate["passages"]
                                if item["id"] == source or item["id"] in required_sources)
        if _unsupported_claim(summary, passage, quote, candidate, request["topic"]):
            return {}, ["industry_narrative_unbound_claim"]
        explanations[key] = summary, source
    return explanations, []


def _unsupported_claim(summary: str, passage: str, quote: str, candidate: dict, topic: str) -> bool:
    known = _plain(" ".join((passage, candidate["company"], candidate["product"], topic)))
    if not set(_QUANTITY.findall(_plain(summary))) <= set(_QUANTITY.findall(known)):
        return True
    if any(_plain(name) not in known for name in _PRODUCT.findall(summary)):
        return True
    if any(match not in known for match in _STRENGTH.findall(summary)):
        return True

    role = candidate["role"]
    for action, pattern in _ROLE_CLAIMS.items():
        if not pattern.search(summary):
            continue
        if role in ("app_provider", "release") and action in ("manufacturing", "development", "operation"):
            return True
        if role == "contract" and action == "supply" and (
            "계약" not in summary or re.search(r"(?:납품|공급)\s*(?:했|하였다|하(?:고|는)|중)", summary)
        ):
            return True
        if not pattern.search(passage) and not (
            action == role or (role == "development" and action == candidate.get("serviceActivity"))
        ):
            return True

    identifiers = _terms(f"{candidate['company']} {topic}")
    supported = _terms(quote) - identifiers
    specific_words = _terms(summary) - identifiers
    if not (supported & specific_words) and not (
        candidate["product"] and _plain(candidate["product"]) in _plain(summary)
    ):
        return True
    passage_terms = _terms(passage) - identifiers
    return any(not (_terms(sentence) & passage_terms) for sentence in re.split(r"(?<=[.!?。])\s+", summary))
