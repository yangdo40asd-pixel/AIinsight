"""Thin public entrypoint for chat orchestration (Plan 18).

Delegates all conversational turns directly to the tool-using financial research
agent (`backend.services.agent.engine.run_conversational_turn`).

The retired 2,110-line legacy rule-bot orchestrator has been archived at:
`archive/legacy_rule_bot/modules/orchestrator_legacy.py`
(see `archive/legacy_rule_bot/README.md` for the complete manifest).
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from backend.services.agent.engine import run_conversational_turn
from backend.services.agent.guard import sanitize_answer_text


async def process_chat_message(
    message: str,
    conversation_id: Optional[str] = None,
    client_context: Optional[Dict[str, Any]] = None,
    session_id: Optional[str] = None,
    attachments: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Run one conversational agent turn via the Plan 18 engine."""
    return await run_conversational_turn(
        message=message,
        conversation_id=conversation_id,
        client_context=client_context,
        session_id=session_id,
        attachments=attachments,
    )


__all__ = ["process_chat_message", "sanitize_answer_text"]
