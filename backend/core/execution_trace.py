"""Context-local structured execution trace collector for per-turn pipeline diagnostics."""
from __future__ import annotations

from contextvars import ContextVar, Token
from dataclasses import dataclass, field
import re
import time
from typing import Any


_SECRET_KEYS = ("apikey", "secret", "password", "authorization", "accesstoken", "refreshtoken", "crtfckey")
_SECRET_VALUE = re.compile(
    r"(?i)\bBearer\s+[^\s,;]+|\b(?:AIza[\w-]{20,}|gsk_[\w-]{12,}|ghp_[\w-]{12,})\b"
    r"|\b(?:api[_-]?key|crtfc_key|password|secret|token)[\"']?\s*[:=]\s*[^\s,;&]+"
)


def _safe_text(text: str, limit: int = 400) -> str:
    return _SECRET_VALUE.sub("[REDACTED]", text)[:limit]


def _sanitize_value(value: Any, *, depth: int = 0) -> Any:
    if depth > 4:
        return "[TRUNCATED]"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return _safe_text(value)
    if isinstance(value, (list, tuple)):
        return [_sanitize_value(item, depth=depth + 1) for item in value[:20]]
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for k, v in list(value.items())[:25]:
            key = _safe_text(str(k), 100)
            normalized_key = re.sub(r"[^a-z]", "", key.lower())
            if normalized_key == "token" or any(bad in normalized_key for bad in _SECRET_KEYS):
                cleaned[key] = "[REDACTED]"
            else:
                cleaned[key] = _sanitize_value(v, depth=depth + 1)
        return cleaned
    return "[OMITTED]"


@dataclass
class TraceStep:
    stage: str
    module: str
    title: str
    status: str = "ok"  # ok | warning | error | skipped
    summary: str = ""
    detail: dict[str, Any] = field(default_factory=dict)
    error: str = ""
    duration_ms: int | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "stage": self.stage,
            "module": self.module,
            "title": self.title,
            "status": self.status,
            "summary": _safe_text(self.summary),
        }
        if self.duration_ms is not None:
            payload["durationMs"] = self.duration_ms
        if self.error:
            payload["error"] = _safe_text(self.error)
        if self.detail:
            payload["detail"] = _sanitize_value(self.detail)
        return payload


@dataclass
class TurnTrace:
    started_at: float = field(default_factory=time.monotonic)
    steps: list[TraceStep] = field(default_factory=list)

    def add(self, step: TraceStep) -> None:
        if len(self.steps) < 40:
            self.steps.append(step)

    def finalize(
        self,
        *,
        intent: str = "",
        response_mode: str = "",
    ) -> dict[str, Any]:
        total_ms = max(0, int((time.monotonic() - self.started_at) * 1000))
        statuses = [step.status for step in self.steps]
        if "error" in statuses:
            overall = "error"
        elif "warning" in statuses:
            overall = "warning"
        else:
            overall = "ok"
        issues = [
            _safe_text(f"[{step.title}] {step.error or step.summary}")
            for step in self.steps
            if step.status in {"error", "warning"} and (step.error or step.summary)
        ]
        return {
            "intent": intent,
            "responseMode": response_mode,
            "overallStatus": overall,
            "totalMs": total_ms,
            "issues": issues,
            "steps": [step.to_dict() for step in self.steps],
        }


_CURRENT_TRACE: ContextVar[TurnTrace | None] = ContextVar("turn_execution_trace", default=None)


def start_turn_trace() -> Token[TurnTrace | None]:
    return _CURRENT_TRACE.set(TurnTrace())


def reset_turn_trace(token: Token[TurnTrace | None]) -> None:
    _CURRENT_TRACE.reset(token)


def record_trace_step(
    *,
    stage: str,
    module: str,
    title: str,
    status: str = "ok",
    summary: str = "",
    detail: dict[str, Any] | None = None,
    error: str = "",
    duration_ms: int | None = None,
) -> None:
    trace = _CURRENT_TRACE.get()
    if trace is None:
        return
    trace.add(
        TraceStep(
            stage=stage,
            module=module,
            title=title,
            status=status,
            summary=summary,
            detail=dict(detail or {}),
            error=error,
            duration_ms=max(0, int(duration_ms)) if duration_ms is not None else None,
        )
    )


def finish_turn_trace(
    *,
    intent: str = "",
    response_mode: str = "",
) -> dict[str, Any] | None:
    trace = _CURRENT_TRACE.get()
    if trace is None:
        return None
    return trace.finalize(intent=intent, response_mode=response_mode)
