"""Select the chat generation provider and retain fallback diagnostics."""
from typing import Any

from backend.llm.gemini_engine import generate_gemini_response
from backend.llm.groq_engine import generate_groq_response


async def generate_response(
    user_message: str,
    intent: str,
    topic_switched: bool,
    evidence: dict[str, Any],
    history: list[dict[str, str]] | None = None,
) -> dict[str, Any] | None:
    gemini = await generate_gemini_response(user_message, intent, topic_switched, evidence, history)
    if gemini and (gemini.get("text") or gemini.get("mode") == "provider_blocked"):
        return gemini

    groq = await generate_groq_response(user_message, intent, topic_switched, evidence, history)
    if groq is None:
        return gemini
    return {
        **groq,
        "provider": "groq",
        "fallbackFrom": "gemini",
        "fallbackReason": gemini["mode"] if gemini else "missing_api_key",
        **({"fallbackStatus": gemini["status"]} if gemini and "status" in gemini else {}),
    }
