"""Shared, deterministic financial-period parsing and matching."""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from typing import Any

from backend.core.time import KST


PERIOD = re.compile(r'(?<!\d)(20\d{2})(?!\d)(?:년|[.\-/\s])?\s*(?:([1-4])\s*(?:분기|Q)|Q\s*([1-4]))?', re.I)


def requested_periods(message: str) -> list[str]:
    message = unicodedata.normalize("NFKC", message)
    matches = list(PERIOD.finditer(message))
    periods = [m[1] + ('Q' + (m[2] or m[3]) if m[2] or m[3] else '') for m in matches]
    if len(matches) == 2 and re.match(r'\s*(?:\d{1,2}월\s*)?(?:대비|보다|에\s*비해)', message[matches[-1].end():]):
        # "2025년 실적은 2024년 대비" names the target before its base.
        periods.reverse()
    return periods


def wants_annual_financials(message: str) -> bool:
    """Recognize a financial-only request with an explicit annual scope."""
    return bool(
        re.search(r"연간|연도\s*별|연\s*실적|결산", message)
        and re.search(r"실적|재무|매출|이익|손익|손실|수익성", message)
        and not re.search(r"주가|시세|뉴스|기사|소식|밸류|벨류|분기|반기|왜|원인|이유|추정|전망|PER|PBR|ROE", message, re.I)
    )


def asks_for_performance_comparison(message: str) -> bool:
    """A comparison of reported performance without a separate analysis request."""
    return bool(
        re.search(r"실적|재무|매출|영업\s*(?:이익|손익|손실)|수익성|이익률", message)
        and not re.search(
            r"주가|시세|뉴스|기사|소식|밸류|벨류|시가총액|전망|추정|왜|이유|원인|투자|PER|PBR|ROE", message, re.I,
        )
    )


def company_performance_scope(message: str) -> str | None:
    """Infer the reporting period for a question focused on one company's performance."""
    if wants_annual_financials(message):
        return "annual"
    if not re.search(r"실적|매출|영업이익|영업손익|영업손실|이익률", message):
        return None
    if re.search(
        r"주가|시세|뉴스|기사|소식|밸류|벨류|반기|누적|왜|원인|이유|추정|전망|PER|PBR|ROE",
        message, re.I,
    ):
        return None
    explicit = requested_periods(message)
    quarter_named = re.search(r"분기|(?<![a-z])Q\s*[1-4]", message, re.I)
    if quarter_named or any("Q" in period for period in explicit):
        return "quarter"
    years = requested_annual_years(message)
    if len(years) > 1 or (years and int(years[0]) < datetime.now(KST).year and not re.search(r"최근|최신", message)):
        # An explicit year-to-year analysis keeps the existing, richer analysis
        # path. The focused table handles annual reads and short scoped questions.
        return None if "분석" in message else "annual"
    return "quarter"


def quarter_period(row: dict[str, Any]) -> str | None:
    parsed = requested_periods(str(row.get("period") or ""))
    if parsed and "Q" in parsed[0]:
        return parsed[0]
    match = re.search(r"(20\d{2})[.\-/](03|06|09|12)", str(row.get("period") or ""))
    return f"{match[1]}Q{int(match[2]) // 3}" if match else None


def preceding_quarter(period: str | None = None) -> str:
    if period and re.fullmatch(r"20\d{2}Q[1-4]", period):
        year, quarter = int(period[:4]), int(period[-1])
    else:
        now = datetime.now(KST)
        year, quarter = now.year, (now.month - 1) // 3 + 1
    return f"{year}Q{quarter - 1}" if quarter > 1 else f"{year - 1}Q4"


def requested_annual_years(message: str) -> list[str]:
    years = requested_periods(message)
    if years:
        return list(dict.fromkeys(years))
    relative = {"올해": 0, "금년": 0, "작년": -1, "지난해": -1, "내년": 1}
    current_year = datetime.now(KST).year
    return list(dict.fromkeys(
        str(current_year + relative[match[0]])
        for match in re.finditer("|".join(relative), message)
    ))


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
