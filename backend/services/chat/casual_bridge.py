"""Dynamic empathetic response and optional single-offer industry bridge for casual everyday utterances."""
from __future__ import annotations

import asyncio
import re
from typing import Any

from backend.llm.generation import generate_response
from backend.llm.turn_output import read_json
from backend.services.chat.scope_bridge import ScopeBridgePlan


_BRIDGE_TIMEOUT_SECONDS = 6.5
_FORBIDDEN_REPLY = re.compile(
    r"수혜주|대장주|추천\s*종목|매수|매도|목표\s*주가|어떤\s*관점으로\s*살펴볼까요|"
    r"지원\s*범위\s*밖|(?<!\d)\d{6}(?!\d)"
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


def _subject_particle(word: str) -> str:
    if not word:
        return "이"
    code = ord(word[-1])
    if 0xAC00 <= code <= 0xD7A3:
        return "이" if (code - 0xAC00) % 28 != 0 else "가"
    return "이"


def _object_particle(word: str) -> str:
    if not word:
        return "을"
    code = ord(word[-1])
    if 0xAC00 <= code <= 0xD7A3:
        return "을" if (code - 0xAC00) % 28 != 0 else "를"
    return "을"


def _sanitize_topic(raw: str) -> str:
    cleaned = " ".join(str(raw or "").split()).strip()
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


def _with_resume_option(plan: ScopeBridgePlan, *, can_resume_analysis: bool) -> ScopeBridgePlan:
    if not can_resume_analysis:
        return plan
    resume_chip = {
        "id": "scope-resume",
        "label": "직전 분석 한 줄 요약",
        "text": "방금 분석한 내용을 한 줄로 요약해줘.",
        "intent": "summary",
    }
    return ScopeBridgePlan(
        text=plan.text + "\n\n원하시면 앞서 살펴보던 분석을 한 줄로 정리해 드릴 수도 있어요.",
        suggestions=[*plan.suggestions, resume_chip],
        pending_action=plan.pending_action,
        category=plan.category,
    )


def parse_casual_bridge_response(
    raw_text: str,
    *,
    can_resume_analysis: bool = False,
) -> ScopeBridgePlan | None:
    """Validate structured casual-bridge JSON; return None if unsafe or malformed."""
    payload = read_json(raw_text)
    if not isinstance(payload, dict):
        return None
    reply = _MARKDOWN_NOISE.sub("", str(payload.get("reply") or "")).strip()
    reply = re.sub(r"\n{3,}", "\n\n", reply)
    if not reply or len(reply) < 6 or len(reply) > 320 or _FORBIDDEN_REPLY.search(reply):
        return None

    raw_bridge = payload.get("bridge")
    if raw_bridge is None:
        return _with_resume_option(
            ScopeBridgePlan(text=reply, suggestions=[], pending_action=None, category="casual_chat"),
            can_resume_analysis=can_resume_analysis,
        )
    if not isinstance(raw_bridge, dict):
        return None

    topic = _sanitize_topic(raw_bridge.get("topic") or "")
    if not topic:
        return _with_resume_option(
            ScopeBridgePlan(text=reply, suggestions=[], pending_action=None, category="casual_chat"),
            can_resume_analysis=can_resume_analysis,
        )

    listed_only = bool(raw_bridge.get("listedOnly", True))
    hints = _sanitize_hints(raw_bridge.get("searchHints"), topic)
    raw_role = str(raw_bridge.get("role") or "direct").strip().lower()
    is_mfg = raw_role == "manufacturing"
    entity = "국내 상장사" if listed_only else "기업"
    effective_message = (
        f"{topic}{_object_particle(topic)} 만드는 {entity} 알려줘"
        if is_mfg
        else f"{topic} 관련 {entity} 알려줘"
    )

    raw_label = _MARKDOWN_NOISE.sub("", str(raw_bridge.get("label") or "")).strip()
    if not raw_label or len(raw_label) > 28 or _FORBIDDEN_TERM.search(raw_label):
        raw_label = f"{topic} 제조 상장사 보기" if (is_mfg and listed_only) else (
            f"{topic} 상장사 보기" if listed_only else f"{topic} 관련 기업 보기"
        )

    pending: dict[str, Any] = {
        "type": "discover_industry",
        "topic": topic,
        "listedOnly": listed_only,
        "role": "manufacturing" if is_mfg else "direct",
        "effectiveMessage": effective_message,
    }
    if is_mfg:
        pending["explicitRole"] = True
    if hints:
        pending["searchHints"] = hints

    chip = {
        "id": "scope-bridge-casual",
        "label": raw_label,
        "text": effective_message,
        "intent": "general",
    }
    return _with_resume_option(
        ScopeBridgePlan(text=reply, suggestions=[chip], pending_action=pending, category="casual_chat"),
        can_resume_analysis=can_resume_analysis,
    )


def fallback_casual_bridge(
    message: str,
    *,
    can_resume_analysis: bool = False,
) -> ScopeBridgePlan:
    """Grammar-based offline fallback when LLM is unavailable — warm tone and listed-company product scope."""
    text = (message or "").strip()
    if match := _CRAVING_PATTERN.search(text):
        item = match.group("item").strip()
        if item and item not in _CRAVING_STOP and len(item) >= 2:
            particle = _subject_particle(item)
            is_drink = "마시고" in match.group(0)
            if is_drink:
                topic = "음료"
                hints = ["음료", "커피", "유가공"]
                label = "음료·가공식품 상장사 보기"
                effective = "음료 관련 국내 상장사 알려줘"
                reply = (
                    f"가끔은 시원하거나 따뜻한 {item} 한 잔이 유독 생각나는 순간이 있죠. "
                    f"잠깐 여유 있게 챙겨 드시면 좋겠어요.\n\n"
                    f"혹시 이런 {item}·음료 제품을 선보이는 국내 상장사도 함께 살펴보실래요?"
                )
            else:
                topic = "가공식품"
                hints = ["면류", "라면", "간편식", "가공식품"]
                label = "간편식·가공식품 상장사 보기"
                effective = "간편식·가공식품 관련 국내 상장사 알려줘"
                reply = (
                    f"문득 {item}{particle} 떠오르면 다른 메뉴가 눈에 잘 안 들어오기도 하죠. "
                    f"오늘 한 끼는 먹고 싶은 메뉴로 든든하게 챙기시면 좋겠어요.\n\n"
                    f"혹시 집에서도 즐길 수 있는 간편식이나 가공식품 분야의 국내 상장사도 궁금하신가요?"
                )
            pending: dict[str, Any] = {
                "type": "discover_industry",
                "topic": topic,
                "listedOnly": True,
                "role": "direct",
                "searchHints": hints,
                "effectiveMessage": effective,
            }
            chip = {
                "id": "scope-bridge-casual",
                "label": label,
                "text": effective,
                "intent": "general",
            }
            return _with_resume_option(
                ScopeBridgePlan(text=reply, suggestions=[chip], pending_action=pending, category="casual_chat"),
                can_resume_analysis=can_resume_analysis,
            )

    if re.search(r"피곤|지쳤|지치|힘들|야근|졸려|졸리|스트레스|우울|아파|아프|버거", text):
        reply = (
            "오늘 많이 지치셨나 봐요. 무리하지 마시고 잠깐이라도 숨 돌리며 편하게 쉬어 가세요.\n\n"
            "나중에 궁금한 기업이나 산업이 떠오르실 때 언제든 편하게 말씀해 주세요."
        )
    else:
        reply = (
            "편하게 이야기 꺼내 주셔서 반가워요. 여유 있게 시간 보내시다가 "
            "궁금한 기업이나 산업 주제가 떠오르시면 언제든 물어봐 주세요."
        )
    return _with_resume_option(
        ScopeBridgePlan(text=reply, suggestions=[], pending_action=None, category="casual_chat"),
        can_resume_analysis=can_resume_analysis,
    )


async def build_casual_bridge(
    message: str,
    *,
    can_resume_analysis: bool = False,
) -> ScopeBridgePlan:
    """React naturally to casual everyday remarks and optionally offer one relevant industry bridge."""
    import time as _time
    from backend.core.execution_trace import record_trace_step

    t_start = _time.monotonic()
    evidence = {
        "casualBridge": {
            "utterance": (message or "").strip(),
            "canResumeAnalysis": bool(can_resume_analysis),
        }
    }
    error_reason = ""
    try:
        generated = await asyncio.wait_for(
            generate_response(message, "general", False, evidence),
            timeout=_BRIDGE_TIMEOUT_SECONDS,
        )
    except TimeoutError:
        generated = None
        error_reason = f"timeout({_BRIDGE_TIMEOUT_SECONDS}s)"
    except Exception as exc:
        generated = None
        error_reason = type(exc).__name__
    if generated and isinstance(generated.get("text"), str):
        parsed = parse_casual_bridge_response(generated["text"], can_resume_analysis=can_resume_analysis)
        if parsed is not None:
            record_trace_step(
                stage="casual_bridge",
                module="backend.services.chat.casual_bridge.build_casual_bridge",
                title="일상 대화 공감·연결 브릿지",
                status="ok",
                summary=(
                    f"LLM 브릿지 생성 완료 → 제안 주제: {parsed.pending_action['topic']} ({parsed.pending_action['role']})"
                    if parsed.pending_action
                    else "LLM 일상 공감 응답 완료 (탐색 제안 없음)"
                ),
                detail={"pendingAction": parsed.pending_action, "provider": generated.get("provider", "")},
                duration_ms=int((_time.monotonic() - t_start) * 1000),
            )
            return parsed
        error_reason = "bridge_json_rejected"
    elif not error_reason:
        error_reason = str((generated or {}).get("mode") or "unavailable")
    fallback = fallback_casual_bridge(message, can_resume_analysis=can_resume_analysis)
    record_trace_step(
        stage="casual_bridge",
        module="backend.services.chat.casual_bridge.fallback_casual_bridge",
        title="일상 대화 공감·연결 브릿지 (폴백)",
        status="warning",
        summary=(
            f"LLM 미응답({error_reason}) → 규칙 폴백 적용"
            + (f" (제안 주제: {fallback.pending_action['topic']})" if fallback.pending_action else "")
        ),
        detail={"pendingAction": fallback.pending_action, "fallbackReason": error_reason},
        error=error_reason,
        duration_ms=int((_time.monotonic() - t_start) * 1000),
    )
    return fallback
