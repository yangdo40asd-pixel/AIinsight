"""Turn-scoped per-provider rate-limit guard to prevent repeated 429 bursts within a single turn."""
from __future__ import annotations

from contextvars import ContextVar, Token


_DEFAULT_COOLDOWN_SECONDS = 15.0
_MIN_COOLDOWN_SECONDS = 5.0
_MAX_COOLDOWN_SECONDS = 45.0

_TURN_COOLDOWNS: ContextVar[dict[str, float] | None] = ContextVar("llm_turn_cooldowns", default=None)


def reset_turn_cooldowns() -> Token[dict[str, float] | None]:
    return _TURN_COOLDOWNS.set({})


def restore_turn_cooldowns(token: Token[dict[str, float] | None]) -> None:
    _TURN_COOLDOWNS.reset(token)


def _parse_retry_after(raw: str | int | float | None) -> float:
    if raw is None:
        return _DEFAULT_COOLDOWN_SECONDS
    try:
        seconds = float(str(raw).strip())
    except (TypeError, ValueError):
        return _DEFAULT_COOLDOWN_SECONDS
    if seconds <= 0:
        return _DEFAULT_COOLDOWN_SECONDS
    return max(_MIN_COOLDOWN_SECONDS, min(_MAX_COOLDOWN_SECONDS, seconds))


def record_rate_limit(provider: str, retry_after: str | int | float | None = None) -> float:
    """Record a 429 cooldown for the current turn if a turn scope is active."""
    store = _TURN_COOLDOWNS.get()
    key = (provider or "").strip().lower()
    if store is None or not key:
        return 0.0
    seconds = _parse_retry_after(retry_after)
    store[key] = seconds
    return seconds


def provider_retry_after(provider: str) -> float:
    """Return the retry hint for a provider already limited in this turn."""
    store = _TURN_COOLDOWNS.get()
    key = (provider or "").strip().lower()
    if store is None or not key:
        return 0.0
    return store.get(key, 0.0)
