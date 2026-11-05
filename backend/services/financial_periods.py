"""Shared, deterministic financial-period parsing and matching."""
from __future__ import annotations

import re
from typing import Any


PERIOD = re.compile(r'(20\d{2})(?:년|[.\-/\s])?\s*(?:([1-4])\s*(?:분기|Q)|Q\s*([1-4]))?', re.I)


def requested_periods(message: str) -> list[str]:
    matches = list(PERIOD.finditer(message))
    periods = [m[1] + ('Q' + (m[2] or m[3]) if m[2] or m[3] else '') for m in matches]
    if len(matches) == 2 and re.match(r'\s*(?:\d{1,2}월\s*)?(?:대비|보다|에\s*비해)', message[matches[-1].end():]):
        # "2025년 실적은 2024년 대비" names the target before its base.
        periods.reverse()
    return periods


def period_type(row: dict[str, Any]) -> str:
    declared = row.get('periodType') or row.get('period_type')
    if declared and declared != 'unknown':
        return str(declared).lower()
    period = str(row.get('period', ''))
    return 'annual' if re.fullmatch(r'\d{4}', period) else ('quarter' if 'Q' in period.upper() else 'unknown')


def period_order(row: dict[str, Any]) -> tuple:
    return tuple(int(part) for part in re.findall(r'\d+', str(row.get('period', ''))))


def row_matches_period(row: dict[str, Any], requested: str) -> bool:
    period = str(row.get('period', ''))
    parsed = requested_periods(period)
    if not parsed:
        return False
    if 'Q' not in requested:
        return parsed[0][:4] == requested
    if parsed[0] == requested:
        return True
    if period_type(row) == 'quarter':
        month = re.search(r'(20\d{2})[.\-/](03|06|09|12)', period)
        return bool(month and month[1] + 'Q' + str(int(month[2]) // 3) == requested)
    return False
