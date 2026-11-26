"""Shared Korean market time helpers."""
from datetime import datetime, timedelta, timezone
from typing import Optional

KST = timezone(timedelta(hours=9))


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
