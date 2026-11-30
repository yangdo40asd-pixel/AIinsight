"""Dynamic, cached, recall-only search-term expansion for arbitrary industry topics."""
from __future__ import annotations

import asyncio
import re
import time

from backend.core.execution_trace import record_trace_step
from backend.llm.generation import generate_response
from backend.llm.turn_output import read_json


_CACHE_TTL_SECONDS = 6 * 3600
_MAX_CACHE_ENTRIES = 256
_TERM_PATTERN = re.compile(r"^[가-힣A-Za-z0-9][가-힣A-Za-z0-9 ·&/-]{1,22}$")
_FORBIDDEN_TERM = re.compile(
    r"수혜주|테마주|관련주|대장주|매수|매도|상승|급등|추천|(?:\(\d{6}\))|(?<!\d)\d{6}(?!\d)"
)
_GENERIC_SEARCH_TERM = re.compile(
    r"^(?:제조|생산|양산|판매|유통|가공|개발|공급|납품|운영)(?:업|사|기업|업체|회사|산업|사업)?$"
    r"|^(?:제품|품목|기업|상장사|산업|업계|업종|분야|공장|회사|업체|관련사업)$"
)
_GENERIC_PRODUCT_SUFFIXES = frozenset({"부품", "소재", "장비", "기기", "제품", "업종", "산업", "분야", "시스템", "서비스"})

_cache: dict[str, tuple[float, tuple[str, ...]]] = {}


def clean_search_terms(raw_terms: object, topic: str) -> tuple[str, ...]:
    """Keep distinct product and industry terms for use as search leads."""
    if not isinstance(raw_terms, list):
        return ()
    topic_norm = re.sub(r"\s+", "", topic).casefold()
    accepted: list[str] = []
    seen = {topic_norm}
    for raw in raw_terms:
        if not isinstance(raw, str):
            continue
        cleaned = " ".join(raw.split()).strip()
        if not cleaned or not _TERM_PATTERN.fullmatch(cleaned) or _FORBIDDEN_TERM.search(cleaned):
            continue
        key = re.sub(r"\s+", "", cleaned).casefold()
        if key in seen or len(key) < 2 or _GENERIC_SEARCH_TERM.fullmatch(key):
            continue
        seen.add(key)
        accepted.append(cleaned)
        if len(accepted) >= 5:
            break
    return tuple(accepted)


def parse_expanded_terms(text: str, topic: str) -> tuple[str, ...]:
    return clean_search_terms(read_json(text).get("terms"), topic)


def _structural_variants(topic: str) -> tuple[str, ...]:
    """Deterministic morphological/spacing variants requiring zero external calls."""
    cleaned = " ".join(topic.split()).strip()
    if not cleaned:
        return ()
    variants: list[str] = []
    if " " in cleaned:
        compact = cleaned.replace(" ", "")
        if compact != cleaned:
            variants.append(compact)
    return tuple(variants)


def compound_search_terms(topic: str) -> tuple[str, ...]:
    words = topic.split()
    if len(words) > 1 and words[-1] in _GENERIC_PRODUCT_SUFFIXES:
        return clean_search_terms([" ".join(words[:-1])], topic)
    if not re.fullmatch(r"[가-힣]{4,}", topic):
        return ()
    # These suffixes only suggest which directory entries to inspect.
    return clean_search_terms([topic[-2:], topic[-3:]], topic)


def decompose_hint_terms(hints: tuple[str, ...], topic: str = "") -> tuple[str, ...]:
    """Keep compact spellings and final product nouns as search leads."""
    known = {" ".join(hint.split()).casefold() for hint in hints}
    variants = []
    for hint in hints:
        words = hint.split()
        if len(words) < 2:
            continue
        variants.append("".join(words))
        if words[-1] not in _GENERIC_PRODUCT_SUFFIXES:
            variants.append(words[-1])
    return clean_search_terms([term for term in variants if term.casefold() not in known], topic)


def clear_topic_expansion_cache() -> None:
    _cache.clear()


async def expand_topic_terms(topic: str, *, allow_model: bool = True, timeout: float = 2.5) -> tuple[str, ...]:
    """Return cached recall-only search keywords for an arbitrary industry topic."""
    normalized = " ".join((topic or "").split()).strip()
    if len(normalized) < 2:
        return ()
    now = time.monotonic()
    stage = {"stage": "topic", "module": __name__ + ".expand_topic_terms", "title": "검색어 확장"}
    cached = _cache.get(normalized.casefold())
    if cached and cached[0] > now:
        record_trace_step(**stage, summary="검증된 형식의 검색어 캐시 사용", detail={"termCount": len(cached[1])})
        return cached[1]

    terms = list(_structural_variants(normalized))
    model_terms: tuple[str, ...] = ()
    failure = ""
    if allow_model:
        try:
            result = await asyncio.wait_for(
                generate_response(
                    normalized,
                    "topic_expand",
                    False,
                    {"topicExpand": {"topic": normalized}},
                ),
                timeout=timeout,
            )
        except TimeoutError:
            failure = "topic_expansion_timeout"
            result = None
        except Exception:
            failure = "topic_expansion_failed"
            result = None
        if isinstance(result, dict) and isinstance(result.get("text"), str) and result["text"].strip():
            model_terms = parse_expanded_terms(result["text"], normalized)
        if not model_terms and not failure:
            failure = str(result.get("mode") or "no_usable_terms") if isinstance(result, dict) else "no_usable_terms"

    final_terms = tuple(dict.fromkeys([*terms, *(model_terms or compound_search_terms(normalized))]))[:5]
    if model_terms:
        if len(_cache) >= _MAX_CACHE_ENTRIES:
            oldest_key = min(_cache, key=lambda key: _cache[key][0])
            _cache.pop(oldest_key, None)
        _cache[normalized.casefold()] = (time.monotonic() + _CACHE_TTL_SECONDS, final_terms)
    record_trace_step(**stage, status="ok" if model_terms else ("warning" if allow_model else "skipped"),
                      summary=f"검색 후보 표현 {len(final_terms)}개", error=failure,
                      detail={"termCount": len(final_terms), "usedFallback": not bool(model_terms)},
                      duration_ms=int((time.monotonic() - now) * 1000))
    return final_terms
