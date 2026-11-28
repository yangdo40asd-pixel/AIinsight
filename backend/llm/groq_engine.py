"""
Groq Cloud LPU Inference Client (`openai/gpt-oss-20b` primary, `llama-3.3-70b-versatile` & `llama-3.1-8b-instant` fallback).
- Passes multi-turn conversation history (`history[-6:]`) so follow-up questions flow naturally.
- Feeds live Naver Finance / KRX / DART real-time market & K-IFRS financial evidence into the prompt,
  including pre-calculated multi-year period transitions (`2023 → 2024`, `2024 → 2025`, `2023 → 2025`) and PER distortion warnings.
- Enforces strict evidence grounding: no invented operational causes, no buy/sell advice, and no period mix-ups.
"""
from __future__ import annotations
from backend.config import groq_settings
import json
import logging

logger = logging.getLogger(__name__)
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional
from backend.llm.answer_validation import validate_generated_answer
from backend.llm.response_prompt import build_chat_messages, build_evidence_prompt
from backend.llm.turn_output import read_industry_companies_detailed, read_news_sections, split_decisions

try:
    import httpx
    HAS_HTTPX = True
except ImportError:
    HAS_HTTPX = False

    class _FallbackResponse:
        def __init__(self, status_code: int = 200, json: Any = None, headers: Optional[Dict[str, str]] = None) -> None:
            self.status_code = status_code
            self._json = json if json is not None else {}
            self.headers = headers or {}

        def json(self) -> Any:
            return self._json

    class _FallbackHttpx:
        Response = _FallbackResponse
        AsyncClient = None

    httpx = _FallbackHttpx()  # type: ignore[assignment]

async def generate_groq_response(
    user_message: str,
    intent: str,
    topic_switched: bool,
    evidence: Dict[str, Any],
    history: Optional[List[Dict[str, str]]] = None,
) -> Optional[Dict[str, Any]]:
    settings = groq_settings()
    api_key = settings.api_key
    if not api_key:
        return None

    primary_model = settings.model
    candidate_models = list(
        dict.fromkeys([primary_model, "llama-3.3-70b-versatile", "llama-3.1-8b-instant"])
    )
    chat_messages = build_chat_messages(user_message, intent, topic_switched, evidence, history)

    if evidence.get("intentRouting"):
        max_tokens = 480
    elif any(evidence.get(key) for key in ("turnPlanning", "topicPlanning", "topicExpand")):
        max_tokens = 320
    else:
        max_tokens = 2048

    provider_errors = []
    for model in candidate_models:
        payload = {
            "model": model,
            "messages": chat_messages,
            "temperature": 0.15,
            "max_tokens": max_tokens,
        }
        if evidence.get("intentRouting"):
            payload['response_format'] = {'type': 'json_object'}
        if intent in {'concept', 'turn_plan', 'intent_route', 'topic_expand', 'industry_discovery', 'industry_narrative'} and model in {'openai/gpt-oss-20b', 'openai/gpt-oss-120b'}:
            # Definitions do not need a long reasoning budget. Keep the same
            # output limit and validation; do not send unsupported options to
            # unrelated fallback models.
            payload['reasoning_effort'] = 'low'
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        try:
            if HAS_HTTPX:
                async with httpx.AsyncClient(timeout=10.0) as client:
                    resp = await client.post(
                        "https://api.groq.com/openai/v1/chat/completions",
                        headers=headers,
                        json=payload,
                    )
                    if resp.status_code != 200:
                        logger.warning('Groq request unavailable: intent=%s status=%s model=%s', intent, resp.status_code, model)
                        provider_errors.append({"model": model, "status": resp.status_code})
                        if resp.status_code in (401, 403, 429):
                            # Credentials and account-level limits are shared by
                            # model candidates. Do not multiply failing requests.
                            return {"text": "", "model": model,
                                    "mode": "rate_limited" if resp.status_code == 429 else "provider_error",
                                    "providerErrors": provider_errors,
                                    "retryAfter": resp.headers.get("retry-after")}
                        continue
                    data = resp.json()
            else:
                req = urllib.request.Request(
                    "https://api.groq.com/openai/v1/chat/completions",
                    data=json.dumps(payload).encode("utf-8"),
                    headers=headers,
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=10.0) as r:
                    if r.status != 200:
                        continue
                    data = json.loads(r.read().decode("utf-8"))

            choice = (data.get("choices") or [{}])[0]
            finish_reason = choice.get("finish_reason")
            text = (
                (choice.get("message") or {})
                .get("content", "")
                .strip()
            )
            if finish_reason == "length":
                logger.warning('Groq answer truncated: intent=%s model=%s', intent, model)
                provider_errors.append({"model": model, "error": "finish_reason_length"})
                continue
            if text:
                if evidence.get("narrativeKind") == "news" and evidence.get("turnChoices"):
                    text, decisions, findings = read_news_sections(text, evidence)
                else:
                    text, decisions = split_decisions(text, evidence)
                    findings = [] if text else ["empty_response"]
                if not findings:
                    findings = validate_generated_answer(text, evidence, decisions=decisions)
                if findings:
                    logger.warning('Groq answer rejected: intent=%s findings=%s', intent, findings)
                    rejected = []
                    if request := evidence.get("industryDiscovery"):
                        _, _, rejected = read_industry_companies_detailed(text, request)
                    return {"text": "", "model": model, "mode": "validation_rejected",
                            "validationErrors": findings,
                            **({"industryRejections": [{**item, "provider": "groq"} for item in rejected]} if rejected else {})}
                return {"text": text, "model": model, "mode": "groq",
                        **({"decisions": decisions} if decisions else {})}
        except urllib.error.HTTPError as exc:
            provider_errors.append({"model": model, "status": exc.code})
            if exc.code in (401, 403, 429):
                return {"text": "", "model": model,
                        "mode": "rate_limited" if exc.code == 429 else "provider_error",
                        "providerErrors": provider_errors,
                        "retryAfter": exc.headers.get("retry-after") if exc.headers else None}
        except Exception as exc:
            logger.warning('Groq request failed: intent=%s model=%s error=%s', intent, model, type(exc).__name__)
            provider_errors.append({"model": model, "error": type(exc).__name__})
            continue

    return {"text": "", "model": primary_model, "mode": "provider_error",
            "providerErrors": provider_errors}
