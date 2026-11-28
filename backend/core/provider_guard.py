"""Turn-scoped rate-limit cooldown guard for external LLM/search providers (`backend/core/provider_guard.py`).

Placed in `backend/core/` so both `backend/llm` and `backend/adapters` can share the
exact same per-turn cooldown without violating layer dependency rules.
Uses `ContextVar` so cooldowns never leak across different user turns or unit tests.
"""
from __future__ import annotations

from contextvars import ContextVar, Token
import time
from typing import Dict, Optional


_DEFAULT_COOLDOWN_SECONDS = 25.0
_MAX_COOLDOWN_SECONDS = 60.0

_turn_cooldowns: ContextVar[Optional[Dict[str, float]]] = ContextVar(
    "aiinsight_provider_cooldowns",
    default=None,
)


def reset_turn_cooldowns() -> Token[Optional[Dict[str, float]]]:
    """Start a fresh per-turn rate-limit cooldown table."""
    return _turn_cooldowns.set({})


def restore_turn_cooldowns(token: Token[Optional[Dict[str, float]]]) -> None:
    """Restore previous turn cooldown context."""
    _turn_cooldowns.reset(token)


def record_rate_limit(provider: str, retry_after: Optional[float] = None) -> float:
    """Record a 429 rate-limit for `provider` within the active turn."""
    table = _turn_cooldowns.get()
    if table is None:
        return 0.0
    wait_seconds = _DEFAULT_COOLDOWN_SECONDS
    if retry_after is not None and retry_after > 0:
        wait_seconds = min(float(retry_after), _MAX_COOLDOWN_SECONDS)
    table[provider.casefold()] = time.monotonic() + wait_seconds
    return wait_seconds


def provider_cooldown_remaining(provider: str) -> float:
    """Return remaining cooldown seconds for `provider` in the active turn, or 0.0."""
    table = _turn_cooldowns.get()
    if not table:
        return 0.0
    until = table.get(provider.casefold(), 0.0)
    remaining = until - time.monotonic()
    return round(remaining, 2) if remaining > 0 else 0.0
