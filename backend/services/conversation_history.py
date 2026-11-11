"""
Conversation History, Title Locking & KST Date Formatting Service (`backend/services/conversation_history.py`).
- Implements Plan 08 Step 3 (D01, D02, P08-08 ~ P08-11, P08-19, P08-22):
  - Computes conversation title once from the first question's resolution result:
    - `explore`: short theme name (e.g. `반도체`, `2차전지`, `로봇·자동화`, `전력 인프라`)
    - `analyze` / `evaluate`: single company name (e.g. `삼성전자`)
    - `compare`: two company names joined by middle dot (e.g. `삼성전자·SK하이닉스`)
    - other intents: first 12 characters of the first question
  - Formats timestamps in Korea Standard Time (`Asia/Seoul`, UTC+9) as `MM.DD`.
"""
from __future__ import annotations
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

KST = timezone(timedelta(hours=9))

SHORT_THEME_TITLES: Dict[str, str] = {
    "semiconductor": "반도체",
    "secondary-battery": "2차전지",
    "robotics": "로봇·자동화",
    "power-infra": "전력 인프라",
}


def now_kst_iso() -> str:
    """Returns current timestamp in ISO-8601 format with KST (+09:00) timezone offset."""
    return datetime.now(KST).isoformat(timespec="milliseconds")


def format_kst_mmdd(iso_timestamp: Optional[str]) -> str:
    """Formats an ISO-8601 timestamp string into KST `MM.DD` (e.g. `11.08`)."""
    if not iso_timestamp:
        return datetime.now(KST).strftime("%m.%d")
    raw = str(iso_timestamp).strip()
    try:
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc).astimezone(KST)
        else:
            dt = dt.astimezone(KST)
        return dt.strftime("%m.%d")
    except Exception:
        return datetime.now(KST).strftime("%m.%d")


def compute_conversation_title(
    intent: str,
    first_question: str,
    theme: Optional[Dict[str, Any]] = None,
    companies: Optional[List[Dict[str, Any]]] = None,
) -> str:
    """
    Computes the conversation title from the first question's resolution:
    - `explore`: theme name (e.g., `반도체`, `2차전지`)
    - `analyze` / `evaluate`: company name (e.g., `삼성전자`)
    - `compare`: two company names (e.g., `삼성전자·SK하이닉스`)
    - other: first 12 chars of `first_question`
    """
    comp_list = companies or []
    if intent == "explore" and theme:
        tid = str(theme.get("id") or "")
        if tid in SHORT_THEME_TITLES:
            return SHORT_THEME_TITLES[tid]
        tname = str(theme.get("name") or "").strip()
        if tname:
            return tname[:12]

    if intent in ("analyze", "evaluate") and comp_list:
        cname = str(comp_list[0].get("name") or "").strip()
        if cname:
            return cname

    if intent == "compare" and len(comp_list) >= 2:
        c1 = str(comp_list[0].get("name") or "").strip()
        c2 = str(comp_list[1].get("name") or "").strip()
        if c1 and c2:
            return f"{c1}·{c2}"

    clean_q = re.sub(r"\s+", " ", (first_question or "").strip())
    return clean_q[:12] if clean_q else "새 대화"
