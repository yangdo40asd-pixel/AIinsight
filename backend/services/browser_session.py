"""Stable browser session id and signing key for conversation history.

The id lives in the browser (NiceGUI `app.storage.browser`, a signed cookie).
A page refresh in the same browser reuses it. Another browser does not. A stable
signing key lets the same browser cookie survive a server restart.
"""
from __future__ import annotations
import re
import secrets
from pathlib import Path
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


def resolve_storage_secret(configured: object, secret_path: Path) -> str:
    """Use the configured signing key or create a stable local key once."""
    if isinstance(configured, str) and configured.strip():
        return configured.strip()

    secret_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        existing = secret_path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        existing = ""
    if existing:
        return existing

    secret = secrets.token_urlsafe(32)
    secret_path.write_text(secret, encoding="utf-8")
    return secret
