"""Dynamic empathetic response and optional single-offer industry bridge for casual everyday utterances."""
from __future__ import annotations

import asyncio
import re
from typing import Any

from backend.core.execution_trace import record_trace_step
from backend.llm.generation import generate_response
from backend.llm.turn_output import read_json
from backend.services.chat.scope_bridge import ScopeBridgePlan


_BRIDGE_TIMEOUT_SECONDS = 6.5
_FORBIDDEN_REPLY = re.compile(
    r"수혜주|대장주|추천\s*종목|매수|매도|목표\s*주가|어떤\s*관점으로\s*살펴볼까요|"
    r"지원\s*범위\s*밖|상장사|관련주|종목|[?？\n]|(?<!\d)\d{6}(?!\d)"
)
_MARKDOWN_NOISE = re.compile(r"[*`#]+")
_TOPIC_TRAILING_NOISE = re.compile(
    r"\s*(?:관련\s*(?:주식|종목|주|기업|회사|상장사)|테마주|수혜주|대장주|상장사|기업|회사|제조사|업체)$"
)
_CLEAN_TERM = re.compile(r"^[가-힣A-Za-z0-9][가-힣A-Za-z0-9 ·&/-]{1,20}$")
_FORBIDDEN_TERM = re.compile(r"수혜주|테마주|관련주|대장주|매수|매도|추천|(?<!\d)\d{6}(?!\d)")
_CRAVING_PATTERN = re.compile(
    r"(?:갑자기\s+|오늘\s+|요즘\s+|왠지\s+)?"
    r"(?P<item>[가-힣]{2,10}?)(?:이|가|을|를|도|은|는)?\s*"
    r"(?:먹고\s*싶|마시고\s*싶|당겨|당긴|당기네|당길|땡겨|땡긴|땡기네)"
)
_CRAVING_STOP = {"갑자기", "오늘", "요즘", "왠지", "너무", "진짜", "그냥", "뭐가", "뭔가", "아무거나", "집에", "밖에"}
_FATIGUE = re.compile(r"피곤|지쳤|지치|힘들|졸려|졸리|야근|버거")


def _subject_particle(word: str) -> str:
    if not word:
        return "이"
    code = ord(word[-1])
    if 0xAC00 <= code <= 0xD7A3:
        return "이" if (code - 0xAC00) % 28 != 0 else "가"
    return "이"


def _sanitize_topic(raw: Any) -> str:
    if not isinstance(raw, str):
        return ""
    cleaned = " ".join(raw.split()).strip()
    cleaned = _TOPIC_TRAILING_NOISE.sub("", cleaned).strip()
    if not cleaned or not _CLEAN_TERM.fullmatch(cleaned) or _FORBIDDEN_TERM.search(cleaned):
        return ""
    return cleaned


def _sanitize_hints(raw_hints: Any, topic: str) -> list[str]:
    if not isinstance(raw_hints, list):
        return []
    topic_key = re.sub(r"\s+", "", topic).casefold()
    seen = {topic_key}
    hints: list[str] = []
    for item in raw_hints:
        if not isinstance(item, str):
            continue
        cleaned = _sanitize_topic(item)
        if not cleaned:
            continue
        key = re.sub(r"\s+", "", cleaned).casefold()
        if key in seen:
            continue
        seen.add(key)
        hints.append(cleaned)
        if len(hints) >= 3:
            break
    return hints


def _build_offer(reply: str, topic: str, role: str, hints: list[str]) -> ScopeBridgePlan:
    subject = f"{topic} 제조" if role == "manufacturing" else f"{topic} 관련"
    particle = "을" if _subject_particle(topic) == "이" else "를"
    target = f"{topic}{particle} 만드는 국내 상장사" if role == "manufacturing" else f"{topic} 관련 국내 상장사"
    effective = f"{target} 알려줘"
    if not reply.endswith((".", "!", "…")):
        reply += "."
    return ScopeBridgePlan(
        text=f"{reply} 혹시 {target}도 궁금하세요?",
        suggestions=[{"id": "scope-bridge-casual", "label": f"{subject} 상장사 보기", "text": effective, "intent": "general"}],
        pending_action={
            "type": "discover_industry", "topic": topic, "listedOnly": True, "role": role,
            "explicitRole": role == "manufacturing", "searchHints": hints, "effectiveMessage": effective,
        },
        category="casual_chat",
    )


def _named_craving(message: str) -> tuple[str, str]:
    match = _CRAVING_PATTERN.search(message)
    item = match["item"] if match else ""
    if not item or item in _CRAVING_STOP:
        return "", ""
    return item, "음료" if "마시고" in match.group(0) else "간편식"


def parse_casual_bridge_response(raw_text: str, *, message: str = "") -> ScopeBridgePlan | None:
    """Validate structured casual-bridge JSON; return None if unsafe or malformed."""
    payload = read_json(raw_text)
    if not isinstance(payload, dict):
        return None
    if not isinstance(payload.get("reply"), str):
        return None
    reply = " ".join(_MARKDOWN_NOISE.sub("", payload["reply"]).split())
    if not reply or len(reply) < 6 or len(reply) > 240 or _FORBIDDEN_REPLY.search(reply):
        return None

    raw_bridge = payload.get("bridge")
    if raw_bridge is None:
        return ScopeBridgePlan(text=reply, category="casual_chat")
    if not isinstance(raw_bridge, dict):
        return None

    topic = _sanitize_topic(raw_bridge.get("topic") or "")
    role = raw_bridge.get("role")
    if not topic or role not in ("manufacturing", "direct"):
        return ScopeBridgePlan(text=reply, category="casual_chat")
    item, category = _named_craving(message)
    if item and (item == topic or (item not in topic and not topic.startswith(item[:2]))):
        # A named dish in casual conversation can suggest a retail category. The offer must say so.
        return _build_offer(reply, category, "direct", _sanitize_hints([item], category))
    return _build_offer(reply, topic, role, _sanitize_hints(raw_bridge.get("searchHints"), topic))


def fallback_casual_bridge(message: str) -> ScopeBridgePlan:
    """Grammar-based offline fallback when LLM is unavailable — never shows a rigid menu prompt."""
    item, category = _named_craving(message)
    if item:
        particle = _subject_particle(item)
        reply = f"{item}{particle} 생각나셨군요. 맛있게 챙겨 드실 수 있으면 좋겠어요."
        return _build_offer(reply, category, "direct", _sanitize_hints([item], category))
    reply = "많이 지치셨겠어요. 잠깐이라도 편하게 쉬어 가세요." if _FATIGUE.search(message) else "그런 날도 있죠."
    return ScopeBridgePlan(text=reply, category="casual_chat")


async def build_casual_bridge(message: str) -> tuple[ScopeBridgePlan, dict]:
    """React naturally to casual everyday remarks and optionally offer one relevant industry bridge."""
    evidence = {"casualBridge": {"utterance": message.strip()}}
    reason = "provider_unavailable"
    try:
        generated = await asyncio.wait_for(
            generate_response(message, "general", False, evidence),
            timeout=_BRIDGE_TIMEOUT_SECONDS,
        )
    except TimeoutError:
        reason = "provider_timeout"
        generated = None
    except Exception:
        generated = None
    meta = {key: generated[key] for key in ("provider", "model", "fallbackFrom", "fallbackReason") if generated and key in generated}
    if generated and isinstance(generated.get("text"), str):
        if parsed := parse_casual_bridge_response(generated["text"], message=message):
            return parsed, {**meta, "mode": generated.get("mode") or "llm", "reason": "casual_bridge"}
        if generated["text"]:
            reason = "invalid_casual_bridge"
    record_trace_step(stage="fallback", module=__name__ + ".build_casual_bridge", title="일상 응답 대체 경로",
                      status="warning", summary="로컬 일상 응답 사용", error=reason)
    return fallback_casual_bridge(message), {**meta, "mode": "rule_based", "reason": reason}
