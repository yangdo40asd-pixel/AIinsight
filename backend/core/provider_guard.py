"""Turn-scoped per-provider rate-limit guard to prevent repeated 429 bursts within a single turn."""
from __future__ import annotations

from contextvars import ContextVar, Token
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import time


_DEFAULT_COOLDOWN_SECONDS = 15.0
_MIN_COOLDOWN_SECONDS = 5.0
_MAX_COOLDOWN_SECONDS = 45.0

_TURN_COOLDOWNS: ContextVar[dict[str, float] | None] = ContextVar("llm_turn_cooldowns", default=None)


def reset_turn_cooldowns() -> Token[dict[str, float] | None]:
    return _TURN_COOLDOWNS.set({})


def restore_turn_cooldowns(token: Token[dict[str, float] | None]) -> None:
    _TURN_COOLDOWNS.reset(token)


def _retry_after_seconds(raw: str | int | float | None) -> float | None:
    """Read a Retry-After value: delta seconds (optionally with an "s" suffix) or an HTTP-date."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return float(raw) if raw > 0 else None
    text = str(raw).strip()
    if not text:
        return None
    number = text[:-1].strip() if text[-1] in "sS" else text
    try:
        seconds = float(number)
    except ValueError:
        try:
            moment = parsedate_to_datetime(text)
        except (TypeError, ValueError, IndexError, OverflowError):
            return None
        if moment is None:
            return None
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        seconds = (moment - datetime.now(timezone.utc)).total_seconds()
    return seconds if seconds > 0 else None


def _parse_retry_after(raw: str | int | float | None) -> float:
    seconds = _retry_after_seconds(raw)
    if seconds is None:
        return _DEFAULT_COOLDOWN_SECONDS
    return max(_MIN_COOLDOWN_SECONDS, min(_MAX_COOLDOWN_SECONDS, seconds))


def record_rate_limit(provider: str, retry_after: str | int | float | None = None) -> float:
    """Record a 429 cooldown for the current turn if a turn scope is active."""
    store = _TURN_COOLDOWNS.get()
    key = (provider or "").strip().lower()
    if store is None or not key:
        return 0.0
    seconds = _parse_retry_after(retry_after)
    store[key] = max(store.get(key, 0.0), time.monotonic() + seconds)
    return seconds


def provider_cooldown_remaining(provider: str) -> float:
    """Return the remaining cooldown for a provider in this turn."""
    store = _TURN_COOLDOWNS.get()
    key = (provider or "").strip().lower()
    if store is None or not key:
        return 0.0
    remaining = store.get(key, 0.0) - time.monotonic()
    return max(0.0, round(remaining, 2))


def provider_retry_after(provider: str) -> float:
    """Return the current retry hint for generation callers."""
    return provider_cooldown_remaining(provider)
