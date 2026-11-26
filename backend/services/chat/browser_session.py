"""Stable browser session id for in-memory conversation history.

The id lives in the browser (NiceGUI `app.storage.browser`, a signed cookie).
A page refresh in the same browser reuses it. Another browser does not.
Conversation rows themselves stay in process memory and disappear on restart.
"""
from __future__ import annotations
import re
from typing import MutableMapping
from uuid import uuid4

SESSION_STORAGE_KEY = "conversation_session_id"
_SESSION_ID_RE = re.compile(r"^sess-[a-f0-9]{16,64}$")


def is_browser_session_id(value: object) -> bool:
    return isinstance(value, str) and bool(_SESSION_ID_RE.match(value))


def resolve_browser_session_id(storage: MutableMapping[str, object]) -> str:
    """Return the stored session id, or mint one and write it back."""
    current = storage.get(SESSION_STORAGE_KEY)
    if is_browser_session_id(current):
        return str(current)
    new_id = f"sess-{uuid4().hex}"
    storage[SESSION_STORAGE_KEY] = new_id
    return new_id
