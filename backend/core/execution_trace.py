"""Context-local structured execution trace collector for per-turn pipeline diagnostics."""
from __future__ import annotations

from contextvars import ContextVar, Token
from dataclasses import dataclass, field
import time
from typing import Any


_SECRET_KEY_SUBSTRINGS = ("api_key", "apikey", "secret", "password", "authorization", "token", "crtfc_key")


def _sanitize_value(value: Any, *, depth: int = 0) -> Any:
    if depth > 4:
        return str(value)[:160]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value[:400]
    if isinstance(value, (list, tuple)):
        return [_sanitize_value(item, depth=depth + 1) for item in value[:20]]
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for k, v in list(value.items())[:25]:
            key = str(k)
            if any(bad in key.lower() for bad in _SECRET_KEY_SUBSTRINGS):
                cleaned[key] = "[REDACTED]"
            else:
                cleaned[key] = _sanitize_value(v, depth=depth + 1)
        return cleaned
    return str(value)[:200]


@dataclass
class TraceStep:
    stage: str
    module: str
    title: str
    status: str = "ok"  # ok | warning | error | skipped
    summary: str = ""
    detail: dict[str, Any] = field(default_factory=dict)
    error: str = ""
    duration_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "stage": self.stage,
            "module": self.module,
            "title": self.title,
            "status": self.status,
            "summary": self.summary,
            "durationMs": self.duration_ms,
        }
        if self.error:
            payload["error"] = self.error
        if self.detail:
            payload["detail"] = _sanitize_value(self.detail)
        return payload


@dataclass
class TurnTrace:
    question: str
    started_at: float = field(default_factory=time.monotonic)
    steps: list[TraceStep] = field(default_factory=list)

    def add(self, step: TraceStep) -> None:
        if len(self.steps) < 40:
            self.steps.append(step)

    def finalize(
        self,
        *,
        effective_question: str = "",
        intent: str = "",
        response_mode: str = "",
        answer_preview: str = "",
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
            f"[{step.title}] {step.error or step.summary}"
            for step in self.steps
            if step.status in {"error", "warning"} and (step.error or step.summary)
        ]
        return {
            "question": self.question[:240],
            "effectiveQuestion": (effective_question or self.question)[:240],
            "intent": intent,
            "responseMode": response_mode,
            "answerPreview": answer_preview[:180],
            "overallStatus": overall,
            "totalMs": total_ms,
            "issues": issues,
            "steps": [step.to_dict() for step in self.steps],
        }


_CURRENT_TRACE: ContextVar[TurnTrace | None] = ContextVar("turn_execution_trace", default=None)


def start_turn_trace(question: str) -> Token[TurnTrace | None]:
    return _CURRENT_TRACE.set(TurnTrace(question=(question or "").strip()))


def reset_turn_trace(token: Token[TurnTrace | None]) -> None:
    _CURRENT_TRACE.reset(token)


def current_trace_active() -> bool:
    return _CURRENT_TRACE.get() is not None


def record_trace_step(
    *,
    stage: str,
    module: str,
    title: str,
    status: str = "ok",
    summary: str = "",
    detail: dict[str, Any] | None = None,
    error: str = "",
    duration_ms: int = 0,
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
            duration_ms=max(0, int(duration_ms)),
        )
    )


def finish_turn_trace(
    *,
    effective_question: str = "",
    intent: str = "",
    response_mode: str = "",
    answer_preview: str = "",
) -> dict[str, Any] | None:
    trace = _CURRENT_TRACE.get()
    if trace is None:
        return None
    return trace.finalize(
        effective_question=effective_question,
        intent=intent,
        response_mode=response_mode,
        answer_preview=answer_preview,
    )
