"""Select the chat generation provider and retain fallback diagnostics."""
from __future__ import annotations

import time
from typing import Any

from backend.core.execution_trace import record_trace_step
from backend.llm.gemini_engine import generate_gemini_response
from backend.llm.groq_engine import generate_groq_response
from backend.llm.provider_guard import provider_cooldown_remaining, record_rate_limit


def _call_label(intent: str, evidence: dict[str, Any]) -> str:
    if evidence.get("intentRouting"):
        return "질문 의도 추론"
    if evidence.get("casualBridge"):
        return "일상 응답·브릿지 생성"
    if evidence.get("topicExpand"):
        return "확장 키워드 생성"
    if evidence.get("industryDiscovery"):
        return "기사 기반 기업 추출"
    if evidence.get("industryNarrative"):
        return "탐색 답변 문장 정리"
    if evidence.get("turnPlanning"):
        return "대화 의도 계획"
    if evidence.get("topicPlanning"):
        return "주제 관계 판별"
    return f"응답 생성 ({intent})"


async def generate_response(
    user_message: str,
    intent: str,
    topic_switched: bool,
    evidence: dict[str, Any],
    history: list[dict[str, str]] | None = None,
) -> dict[str, Any] | None:
    label = _call_label(intent, evidence)
    t_gemini = time.monotonic()
    gemini_cd = provider_cooldown_remaining("gemini")
    if gemini_cd > 0:
        gemini: dict[str, Any] | None = {
            "text": "",
            "provider": "gemini",
            "mode": "rate_limited",
            "cooldown": True,
            "retryAfter": str(gemini_cd),
        }
    else:
        gemini = await generate_gemini_response(user_message, intent, topic_switched, evidence, history)
        if gemini and gemini.get("mode") == "rate_limited":
            record_rate_limit("gemini", gemini.get("retryAfter"))
    gemini_ms = int((time.monotonic() - t_gemini) * 1000)

    if gemini and (gemini.get("text") or gemini.get("mode") == "provider_blocked"):
        blocked = gemini.get("mode") == "provider_blocked"
        record_trace_step(
            stage="llm",
            module="backend.llm.generation.generate_response",
            title=f"LLM · {label} (Gemini)",
            status="warning" if blocked else "ok",
            summary="Gemini 안전 정책 차단" if blocked else f"Gemini 응답 성공 ({gemini.get('model', '')})",
            detail={
                "intent": intent,
                "provider": "gemini",
                "model": gemini.get("model", ""),
                "mode": gemini.get("mode", "gemini"),
            },
            error="provider_blocked" if blocked else "",
            duration_ms=gemini_ms,
        )
        return gemini

    gemini_reason = gemini["mode"] if gemini else "missing_api_key"
    t_groq = time.monotonic()
    groq_cd = provider_cooldown_remaining("groq")
    if groq_cd > 0:
        groq: dict[str, Any] | None = {
            "text": "",
            "provider": "groq",
            "mode": "rate_limited",
            "cooldown": True,
            "retryAfter": str(groq_cd),
        }
    else:
        groq = await generate_groq_response(user_message, intent, topic_switched, evidence, history)
        if groq and groq.get("mode") == "rate_limited":
            record_rate_limit("groq", groq.get("retryAfter"))
    groq_ms = int((time.monotonic() - t_groq) * 1000)

    if groq is None:
        record_trace_step(
            stage="llm",
            module="backend.llm.generation.generate_response",
            title=f"LLM · {label}",
            status="error" if gemini_reason != "missing_api_key" else "skipped",
            summary=f"Gemini 실패({gemini_reason}) · Groq 키 미설정",
            detail={
                "intent": intent,
                "geminiReason": gemini_reason,
                "geminiStatus": (gemini or {}).get("status"),
                "groqReason": "missing_api_key",
            },
            error=f"gemini:{gemini_reason}, groq:missing_api_key",
            duration_ms=gemini_ms + groq_ms,
        )
        return gemini

    merged = {
        **groq,
        "provider": "groq",
        "fallbackFrom": "gemini",
        "fallbackReason": gemini_reason,
        **({"fallbackStatus": gemini["status"]} if gemini and "status" in gemini else {}),
    }
    groq_ok = bool(merged.get("text"))
    groq_mode = str(merged.get("mode") or "")
    status = "warning" if groq_ok else "error"
    if groq_ok:
        summary = f"Gemini 실패({gemini_reason}) → Groq 대체 성공 ({merged.get('model', '')})"
        err_msg = ""
    else:
        retry = merged.get("retryAfter")
        retry_note = f", retry-after={retry}s" if retry else ""
        cd_note = " [동일 턴 쿨다운 스킵]" if merged.get("cooldown") else ""
        summary = f"Gemini 실패({gemini_reason}) → Groq 실패({groq_mode}{retry_note}){cd_note}"
        err_msg = f"gemini:{gemini_reason} -> groq:{groq_mode}{retry_note}"
    record_trace_step(
        stage="llm",
        module="backend.llm.generation.generate_response",
        title=f"LLM · {label} (Gemini → Groq)",
        status=status,
        summary=summary,
        detail={
            "intent": intent,
            "fallbackFrom": "gemini",
            "fallbackReason": gemini_reason,
            "fallbackStatus": (gemini or {}).get("status"),
            "provider": "groq",
            "model": merged.get("model", ""),
            "mode": groq_mode,
            "retryAfter": merged.get("retryAfter"),
            "cooldown": bool(merged.get("cooldown")),
            "providerErrors": merged.get("providerErrors") or [],
            "validationErrors": merged.get("validationErrors") or [],
        },
        error=err_msg,
        duration_ms=gemini_ms + groq_ms,
    )
    return merged
