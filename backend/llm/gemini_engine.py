"""Gemini Developer API adapter for grounded text generation."""
from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote

import httpx

from backend.config import gemini_settings
from backend.llm.answer_validation import validate_generated_answer
from backend.llm.response_prompt import build_chat_messages
from backend.llm.turn_output import read_industry_companies_detailed, read_news_sections, split_decisions

logger = logging.getLogger(__name__)

_BLOCKED_FINISH_REASONS = {
    "SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII",
    "IMAGE_SAFETY", "IMAGE_PROHIBITED_CONTENT", "MODEL_ARMOR",
}


async def generate_gemini_response(
    user_message: str,
    intent: str,
    topic_switched: bool,
    evidence: dict[str, Any],
    history: list[dict[str, str]] | None = None,
) -> dict[str, Any] | None:
    settings = gemini_settings()
    if not settings.api_key:
        return None

    model = settings.model.removeprefix("models/")
    messages = build_chat_messages(user_message, intent, topic_switched, evidence, history)
    body: dict[str, Any] = {
        "systemInstruction": {"parts": [{"text": messages[0]["content"]}]},
        "contents": [
            {"role": "model" if item["role"] == "assistant" else "user", "parts": [{"text": item["content"]}]}
            for item in messages[1:]
        ],
        "generationConfig": {"temperature": 0.15, "maxOutputTokens": 3072},
    }
    news_sections = evidence.get("narrativeKind") == "news" and bool(evidence.get("turnChoices"))
    is_agent_call = bool(evidence.get("agentPlan") or evidence.get("agentRespond"))
    if evidence.get("agentPlan"):
        body["generationConfig"].update(responseMimeType="application/json", maxOutputTokens=1536, temperature=0.15)
    elif evidence.get("agentRespond"):
        body["generationConfig"].update(responseMimeType="application/json", maxOutputTokens=3072, temperature=0.25)
    elif news_sections or evidence.get("industryDiscovery") or evidence.get("industryNarrative") or evidence.get("groundedDiscoverySelect"):
        body["generationConfig"]["responseMimeType"] = "application/json"
    elif evidence.get("intentRouting"):
        body["generationConfig"].update(responseMimeType="application/json", maxOutputTokens=1280)
    elif any(evidence.get(key) for key in ("topicExpand", "casualBridge")):
        body["generationConfig"].update(responseMimeType="application/json", maxOutputTokens=512)
    elif evidence.get("turnPlanning") or evidence.get("topicPlanning"):
        body["generationConfig"].update(responseMimeType="application/json", maxOutputTokens=256)
    if (evidence.get("intentRouting") or evidence.get("groundedDiscoverySelect")) and model in {
        "gemini-3.5-flash", "gemini-3.5-flash-lite",
    }:
        body["generationConfig"]["thinkingConfig"] = {"thinkingLevel": "LOW"}
    failure = {"text": "", "model": model, "provider": "gemini"}
    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{quote(model, safe='')}:generateContent"
    timeout_sec = 25.0 if evidence.get("agentRespond") else 15.0
    try:
        async with httpx.AsyncClient(timeout=timeout_sec) as client:
            response = await client.post(endpoint, headers={"x-goog-api-key": settings.api_key}, json=body)
        if response.status_code != 200:
            logger.warning("Gemini request unavailable: intent=%s status=%s model=%s", intent, response.status_code, model)
            return {
                **failure,
                "mode": "rate_limited" if response.status_code == 429 else "provider_error",
                "status": response.status_code,
                "retryAfter": response.headers.get("retry-after"),
            }
        data = response.json()
        candidate = (data.get("candidates") or [{}])[0]
        finish = candidate.get("finishReason")
        if (data.get("promptFeedback") or {}).get("blockReason") or finish in _BLOCKED_FINISH_REASONS:
            return {**failure, "mode": "provider_blocked"}
        if finish not in {None, "STOP"}:
            return {**failure, "mode": "truncated" if finish == "MAX_TOKENS" else "provider_error"}
        parts = (candidate.get("content") or {}).get("parts") or []
        text = "".join(part.get("text", "") for part in parts if not part.get("thought")).strip()
    except (httpx.HTTPError, ValueError, TypeError, AttributeError) as exc:
        logger.warning("Gemini request failed: intent=%s model=%s error=%s", intent, model, type(exc).__name__)
        return {**failure, "mode": "provider_error"}
    if not text:
        return {**failure, "mode": "empty_response"}
    if is_agent_call:
        return {"text": text, "model": model, "provider": "gemini", "mode": "gemini"}
    if news_sections:
        text, decisions, findings = read_news_sections(text, evidence)
        if findings:
            return {**failure, "mode": "validation_rejected", "validationErrors": findings}
    else:
        text, decisions = split_decisions(text, evidence)
    if not text:
        return {**failure, "mode": "empty_response"}
    findings = validate_generated_answer(text, evidence, decisions=decisions)
    if findings:
        rejected = []
        if request := evidence.get("industryDiscovery"):
            _, _, rejected = read_industry_companies_detailed(text, request)
        return {**failure, "mode": "validation_rejected", "validationErrors": findings,
                **({"industryRejections": [{**item, "provider": "gemini"} for item in rejected]} if rejected else {})}
    return {"text": text, "model": model, "provider": "gemini", "mode": "gemini",
            **({"decisions": decisions} if decisions else {})}
