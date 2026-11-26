"""Dynamic, cached, recall-only search-term expansion for arbitrary industry topics."""
from __future__ import annotations

import asyncio
import re
import time

from backend.llm.generation import generate_response
from backend.llm.turn_output import read_json


_CACHE_TTL_SECONDS = 6 * 3600
_MAX_CACHE_ENTRIES = 256
_TERM_PATTERN = re.compile(r"^[가-힣A-Za-z0-9][가-힣A-Za-z0-9 ·&/-]{1,22}$")
_FORBIDDEN_TERM = re.compile(
    r"수혜주|테마주|관련주|대장주|매수|매도|상승|급등|추천|(?:\(\d{6}\))|(?<!\d)\d{6}(?!\d)"
)

_cache: dict[str, tuple[float, tuple[str, ...]]] = {}


def parse_expanded_terms(text: str, topic: str) -> tuple[str, ...]:
    """Validate model-suggested search keywords. Strictly recall-only, never company names."""
    payload = read_json(text)
    raw_terms = payload.get("terms")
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
        if key in seen or len(key) < 2:
            continue
        seen.add(key)
        accepted.append(cleaned)
        if len(accepted) >= 5:
            break
    return tuple(accepted)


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


def clear_topic_expansion_cache() -> None:
    _cache.clear()


async def expand_topic_terms(topic: str, *, allow_model: bool = True, timeout: float = 2.5) -> tuple[str, ...]:
    """Return cached recall-only search keywords for an arbitrary industry topic."""
    normalized = " ".join((topic or "").split()).strip()
    if len(normalized) < 2:
        return ()
    now = time.monotonic()
    cached = _cache.get(normalized.casefold())
    if cached and cached[0] > now:
        return cached[1]

    terms = list(_structural_variants(normalized))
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
        except (TimeoutError, Exception):
            result = None
        if isinstance(result, dict) and isinstance(result.get("text"), str) and result["text"].strip():
            for term in parse_expanded_terms(result["text"], normalized):
                if term not in terms:
                    terms.append(term)

    final_terms = tuple(terms[:5])
    if len(_cache) >= _MAX_CACHE_ENTRIES:
        oldest_key = min(_cache, key=lambda key: _cache[key][0])
        _cache.pop(oldest_key, None)
    _cache[normalized.casefold()] = (now + _CACHE_TTL_SECONDS, final_terms)
    return final_terms
