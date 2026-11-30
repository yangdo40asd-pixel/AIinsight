"""Validate generated explanations against the already accepted business evidence."""
from __future__ import annotations

import re
import unicodedata

from backend.llm.turn_output import GROUNDED_SELECTION_MAX_CHARS, read_json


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
_GROUNDED_SUPERLATIVE = re.compile(r"단독|독점|최초|유일|최대|최고|세계\s*\d+위|국내\s*1위|업계\s*1위")
# Claims a filing rarely supports and a model often adds: effects, dedication and own production.
_UNVERIFIED_EFFECT = re.compile(
    r"매출\s*(?:증대|상승|확대|성장|개선)|비용\s*(?:절감|감소|축소)|수익(?:성)?\s*(?:개선|증대|향상)|"
    r"실적\s*(?:개선|상승|증대)\s*기대|도입\s*효과|경기\s*(?:침체|불황)\s*극복|주가\s*(?:상승|강세|전망)"
)
_DEDICATION_CLAIM = re.compile(r"전용")
_OWN_PROD_INFLATION = re.compile(r"직접\s*(?:제조|생산)|자체\s*(?:생산|제조)")
_BOILERPLATE_TAIL = re.compile(
    r"(?:관련\s*)?(?:사업(?:을|를)?\s*(?:영위|전개|진행|수행|하)|분야(?:의|에서)\s*(?:기업|회사|사업)|"
    r"확인(?:됩니|돼요|됐)|있(?:습니|어요)|합니|합니다|한다|입니다|이에요|예요)"
)
_BOILERPLATE_FILLER = {
    "사업", "분야", "업종", "영위", "전개", "진행", "수행", "확인", "기재",
    "주요", "중심", "기반", "국내", "상장사", "상장", "공시", "자료", "보도",
}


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


def _is_boilerplate_explanation(summary: str, passage_terms: set[str], identifiers: set[str]) -> bool:
    """A short sentence that only repeats the topic and a generic business verb explains nothing."""
    concrete_passage = passage_terms - _BOILERPLATE_FILLER
    concrete_summary = (_terms(summary) - identifiers) - _BOILERPLATE_FILLER
    shared = len(concrete_summary & concrete_passage)
    return shared <= 1 and len(summary) <= 85 and bool(_BOILERPLATE_TAIL.search(summary))


def read_grounded_discovery_selection(text: str, request: dict) -> tuple[list[dict], list[str]]:
    """Validate Blind official-evidence selection + explanation with Partial Acceptance.

    - Accepts `{"items": []}` as a valid empty selection when no candidate matches.
    - Validates each candidate item independently so a single bad quote/claim never drops
      other legitimately grounded companies.
    """
    parsed = read_json(text, max_length=GROUNDED_SELECTION_MAX_CHARS)
    if not parsed or not isinstance(parsed.get("items"), list):
        return [], ["grounded_selection_invalid_json"]
    rows = parsed["items"]
    if not rows:
        return [], []

    candidates = {str(item["id"]): item for item in (request.get("candidates") or []) if item.get("id")}
    max_select = max(1, min(int(request.get("maxSelect") or 5), 6))
    topic = str(request.get("topic") or "")

    accepted: list[dict] = []
    findings: list[str] = []
    seen_ids: set[str] = set()
    for row in rows:
        if not isinstance(row, dict) or not {"id", "source", "quote", "text"} <= set(row):
            findings.append("grounded_selection_structure")
            continue
        if not all(isinstance(row.get(field), str) for field in ("id", "source", "quote", "text")):
            findings.append("grounded_selection_structure")
            continue
        key, source, quote, summary = (row[field].strip() for field in ("id", "source", "quote", "text"))
        candidate = candidates.get(key)
        if not candidate or key in seen_ids:
            findings.append("grounded_selection_unknown_candidate")
            continue
        if not 12 <= len(summary) <= 360 or _FORBIDDEN.search(summary):
            findings.append(f"grounded_selection_forbidden:{key}")
            continue
        passage = next((item["text"] for item in candidate.get("passages", []) if item.get("id") == source), "")
        if not passage:
            findings.append(f"grounded_selection_unknown_source:{key}")
            continue
        excerpt = _plain(quote).rstrip(".!?。…")
        if not 8 <= len(excerpt) <= 240 or excerpt not in _plain(passage):
            findings.append(f"grounded_selection_unbound_quote:{key}")
            continue
        # Reject cross-company name leakage from other candidates in the bundle
        if any(
            other != key
            and _plain(item["company"]) in _plain(summary)
            and _plain(item["company"]) not in _plain(candidate["company"])
            for other, item in candidates.items()
        ):
            findings.append(f"grounded_selection_company_mismatch:{key}")
            continue
        known = _plain(passage)
        normalized = _plain(summary)
        if not set(_QUANTITY.findall(normalized)) <= set(_QUANTITY.findall(known)):
            findings.append(f"grounded_selection_invented_quantity:{key}")
            continue
        if any(_plain(name) not in known for name in _PRODUCT.findall(summary)):
            findings.append(f"grounded_selection_invented_product:{key}")
            continue
        if any(match not in known for match in _GROUNDED_SUPERLATIVE.findall(summary)):
            findings.append(f"grounded_selection_invented_strength:{key}")
            continue
        domain_topic = str((candidate.get("verification") or {}).get("domainTopic") or "")
        identifiers = _terms(f"{candidate.get('company', '')} {topic} {domain_topic}")
        passage_terms = _terms(passage) - identifiers
        summary_terms = _terms(summary) - identifiers
        if _UNVERIFIED_EFFECT.search(summary) and not _UNVERIFIED_EFFECT.search(passage):
            findings.append(f"grounded_selection_unverified_effect:{key}")
            continue
        if _DEDICATION_CLAIM.search(summary) and not _DEDICATION_CLAIM.search(known):
            findings.append(f"grounded_selection_unverified_dedication:{key}")
            continue
        if _OWN_PROD_INFLATION.search(summary) and not _OWN_PROD_INFLATION.search(passage):
            findings.append(f"grounded_selection_role_inflation:{key}")
            continue
        # Generic "관련 사업을 합니다" wording is reported as boilerplate before the role-claim check.
        if passage_terms and _is_boilerplate_explanation(summary, passage_terms, identifiers):
            findings.append(f"grounded_selection_boilerplate:{key}")
            continue
        if any(pattern.search(summary) and not pattern.search(passage) for pattern in _ROLE_CLAIMS.values()):
            findings.append(f"grounded_selection_invented_role:{key}")
            continue
        if passage_terms and not (passage_terms & summary_terms):
            findings.append(f"grounded_selection_no_overlap:{key}")
            continue

        seen_ids.add(key)
        accepted.append({
            "id": key,
            "source": source,
            "quote": quote,
            "text": summary,
        })
        if len(accepted) >= max_select:
            break

    return accepted, findings
