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


_GENERIC_HEAD_TAILS = frozenset({
    "기업", "회사", "업체", "상장", "종목", "관련", "분야", "산업", "시장", "사업",
    "제품", "상품", "품목", "기술", "방식", "구조", "부품", "소재", "장비", "기계",
    "장치", "시스템", "서비스", "플랫폼", "솔루션", "제조", "생산", "개발", "유통", "판매",
})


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


def _compound_head_fallbacks(topic: str) -> tuple[str, ...]:
    """Recall-only head-noun & token fallback when LLM expansion fails or hits rate limits."""
    cleaned = " ".join(topic.split()).strip()
    candidates: list[str] = []
    if " " in cleaned:
        for token in cleaned.split():
            if len(token) >= 2 and token not in _GENERIC_HEAD_TAILS and token not in candidates:
                candidates.append(token)
        return tuple(candidates)
    if len(cleaned) < 4 or not re.fullmatch(r"[가-힣]+", cleaned):
        return ()
    for tail_len in (2, 3):
        if len(cleaned) > tail_len:
            tail = cleaned[-tail_len:]
            if tail not in _GENERIC_HEAD_TAILS and tail not in candidates:
                candidates.append(tail)
    return tuple(candidates)


def compound_head_fallbacks(topic: str) -> tuple[str, ...]:
    """Public recall-only head-noun fallback when KRX directory results remain sparse."""
    return _compound_head_fallbacks(topic)


def decompose_hint_terms(terms: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    """Split multi-word hint phrases (e.g. '결제 단말기') into non-generic single tokens for KRX recall."""
    seen: set[str] = {re.sub(r"\s+", "", t).casefold() for t in terms if isinstance(t, str)}
    decomposed: list[str] = []
    for raw in terms:
        if not isinstance(raw, str):
            continue
        cleaned = " ".join(raw.split()).strip()
        if " " not in cleaned:
            continue
        for token in cleaned.split():
            key = token.casefold()
            if (
                len(token) < 2
                or token in _GENERIC_HEAD_TAILS
                or _FORBIDDEN_TERM.search(token)
                or key in seen
            ):
                continue
            seen.add(key)
            decomposed.append(token)
            if len(decomposed) >= 6:
                return tuple(decomposed)
    return tuple(decomposed)


def clear_topic_expansion_cache() -> None:
    _cache.clear()


async def expand_topic_terms(topic: str, *, allow_model: bool = True, timeout: float = 4.5) -> tuple[str, ...]:
    """Return cached recall-only search keywords for an arbitrary industry topic."""
    normalized = " ".join((topic or "").split()).strip()
    if len(normalized) < 2:
        return ()
    t_start = time.monotonic()
    now = time.monotonic()
    cached = _cache.get(normalized.casefold())
    if cached and cached[0] > now:
        record_trace_step(
            stage="topic_expand",
            module="backend.services.chat.topic_expander.expand_topic_terms",
            title="확장 키워드 조회 (캐시)",
            status="ok",
            summary=f"‘{normalized}’ 캐시 적중 → {', '.join(cached[1]) or '없음'}",
            detail={"topic": normalized, "terms": list(cached[1]), "cached": True},
            duration_ms=0,
        )
        return cached[1]

    terms = list(_structural_variants(normalized))
    model_succeeded = False
    model_error = ""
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
            result = None
            model_error = f"timeout({timeout}s)"
        except Exception as exc:
            result = None
            model_error = type(exc).__name__
        if isinstance(result, dict) and isinstance(result.get("text"), str) and result["text"].strip():
            model_succeeded = True
            for term in parse_expanded_terms(result["text"], normalized):
                if term not in terms:
                    terms.append(term)
        elif not model_error:
            model_error = str((result or {}).get("mode") or "unavailable")

    fallback_used: list[str] = []
    if not model_succeeded:
        for tail in _compound_head_fallbacks(normalized):
            if tail not in terms:
                terms.append(tail)
                fallback_used.append(tail)

    final_terms = tuple(terms[:5])
    if not allow_model or model_succeeded:
        if len(_cache) >= _MAX_CACHE_ENTRIES:
            oldest_key = min(_cache, key=lambda key: _cache[key][0])
            _cache.pop(oldest_key, None)
        _cache[normalized.casefold()] = (now + _CACHE_TTL_SECONDS, final_terms)
    elapsed_ms = int((time.monotonic() - t_start) * 1000)
    record_trace_step(
        stage="topic_expand",
        module="backend.services.chat.topic_expander.expand_topic_terms",
        title="확장 키워드 생성",
        status="ok" if (model_succeeded or not allow_model) else ("warning" if final_terms else "error"),
        summary=(
            f"‘{normalized}’ 확장어: {', '.join(final_terms)}"
            if final_terms
            else f"‘{normalized}’ 확장어 생성 실패 ({model_error})"
        ),
        detail={
            "topic": normalized,
            "terms": list(final_terms),
            "modelSucceeded": model_succeeded,
            "fallbackTerms": fallback_used,
        },
        error="" if model_succeeded else model_error,
        duration_ms=elapsed_ms,
    )
    return final_terms
