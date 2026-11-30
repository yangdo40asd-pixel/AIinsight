"""
Financial Analysis, Fact Calculation & Evidence Planning Service.
- Collects Naver Finance aggregated market data for listed stocks.
- Formats monetary figures accurately in `조 원` (large-cap) or `억 원` (mid/small-cap), never `0.0조 원`.
- Pre-computes explicit period-to-period transitions (`periodTransitions`) so multi-year growth rates are never mixed up (L04 / Q02).
- Never masks live fetch failures with another company's financials or mock price histories (CT-02).
- Rejects direct peer comparison when accounting periods or consolidation bases (`CFS` vs `OFS`) do not match (CT-03, CT-04).
"""
from __future__ import annotations
import asyncio
from decimal import Decimal
import re
from typing import Any, Dict, List, Optional
from backend.adapters.catalog import (
    THEMES,
    COMPANIES,
    COMPANIES_LIST,
    get_normalized_financials,
    get_normalized_news,
    get_normalized_source,
)
from backend.adapters.market_client import (
    fetch_company_news,
    fetch_company_quote,
    fetch_live_market_data,
    format_krw_100m,
    is_real_stock,
)
from backend.services.finance.company_roles import describe_company_role
from backend.services.finance.business_evidence import load_business_documents, summarize_company_business
from backend.services.finance.financial_periods import (
    period_type as _period_type, period_order as _period_order,
    asks_for_performance_comparison, requested_periods, row_matches_period,
)


def _is_confirmed(row: Dict[str, Any]) -> bool:
    consensus = row.get("isConsensus")
    return not (
        consensus is True
        or str(consensus).upper() in {"Y", "TRUE", "1"}
        or str(row.get("kind", "")).lower() in {"estimate", "estimated", "consensus", "forecast"}
        or str(row.get("period", "")).upper().endswith("(E)")
    )


def _row_amount(row: Dict[str, Any], raw_key: str, display_key: str) -> float:
    raw = row.get(raw_key)
    if raw is not None:
        return float(raw)
    units = {"조 원": 10000.0, "억원": 1.0, "억 원": 1.0, "원": 0.00000001}
    return float(row.get(display_key) or 0.0) * units.get(row.get("unit", "조 원"), 1.0)


def _basis(row: Dict[str, Any]) -> str:
    value = str(row.get("basis") or "UNKNOWN").upper().strip()
    return value if value in {"CFS", "OFS"} else "UNKNOWN"


def _compute_pair_transition(p_from: Dict[str, Any], p_to: Dict[str, Any]) -> Dict[str, Any]:
    rev_from_100m = _row_amount(p_from, "revenue100M", "revenue")
    op_from_100m = _row_amount(p_from, "operatingProfit100M", "operatingProfit")
    rev_to_100m = _row_amount(p_to, "revenue100M", "revenue")
    op_to_100m = _row_amount(p_to, "operatingProfit100M", "operatingProfit")

    rev_from_fmt = p_from.get("revenueFormatted") or format_krw_100m(rev_from_100m)
    rev_to_fmt = p_to.get("revenueFormatted") or format_krw_100m(rev_to_100m)
    op_from_fmt = p_from.get("operatingProfitFormatted") or format_krw_100m(op_from_100m)
    op_to_fmt = p_to.get("operatingProfitFormatted") or format_krw_100m(op_to_100m)

    rev_growth = (
        round(((rev_to_100m - rev_from_100m) / abs(rev_from_100m)) * 1000) / 10
        if rev_from_100m != 0
        else 0.0
    )

    op_growth: Optional[float] = 0.0
    if op_from_100m > 0 and op_to_100m > 0:
        op_growth = round(((op_to_100m - op_from_100m) / abs(op_from_100m)) * 1000) / 10
        op_status = f"{'+' if op_growth >= 0 else ''}{op_growth}%"
    elif op_from_100m < 0 and op_to_100m > 0:
        op_growth = None
        op_status = "흑자 전환"
    elif op_from_100m > 0 and op_to_100m < 0:
        op_growth = None
        op_status = "적자 전환"
    elif op_from_100m < 0 and op_to_100m < 0:
        op_growth = None
        op_status = "적자 축소" if abs(op_to_100m) < abs(op_from_100m) else ("적자 확대" if abs(op_to_100m) > abs(op_from_100m) else "적자 규모 동일")
    else:
        op_growth = 0.0
        op_status = "-"

    m_from = float(p_from.get("operatingMargin", 0.0))
    m_to = float(p_to.get("operatingMargin", 0.0))
    m_diff_ppt = round(m_to - m_from, 1)
    rev_sign = "+" if rev_growth > 0 else ""
    rev_growth_text = f"{rev_sign}{rev_growth}%" if rev_from_100m else "비교 기준값이 0이므로 증감률 산출 불가"
    m_sign = "+" if m_diff_ppt > 0 else ""

    summary_text = (
        f"{p_from['period']} → {p_to['period']}: "
        f"매출액 {rev_from_fmt} → {rev_to_fmt}({rev_growth_text}), "
        f"영업이익 {op_from_fmt} → {op_to_fmt}({op_status}), "
        f"영업이익률 {m_from}% → {m_to}%({m_sign}{m_diff_ppt}%p)"
    )

    return {
        "fromPeriod": str(p_from["period"]),
        "toPeriod": str(p_to["period"]),
        "label": f"{p_from['period']} → {p_to['period']}",
        "revenueFromFormatted": rev_from_fmt,
        "revenueToFormatted": rev_to_fmt,
        "revenueGrowthRate": rev_growth,
        "revenueGrowthAvailable": rev_from_100m != 0,
        "opProfitFromFormatted": op_from_fmt,
        "opProfitToFormatted": op_to_fmt,
        "opProfitGrowthRate": op_growth,
        "opProfitStatusText": op_status,
        "marginFrom": m_from,
        "marginTo": m_to,
        "marginChangePpt": m_diff_ppt,
        "summaryText": summary_text,
    }


def calculate_financial_summary(financials: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not financials:
        return {
            "latestPeriod": "-",
            "prevPeriod": "-",
            "firstPeriod": "-",
            "latestRevenue": 0.0,
            "latestOperatingProfit": 0.0,
            "latestRevenueFormatted": "-",
            "latestOperatingProfitFormatted": "-",
            "latestOperatingMargin": 0.0,
            "revenueGrowthRate": 0.0,
            "revenueGrowthAvailable": False,
            "opProfitGrowthRate": None,
            "opProfitStatusText": "-",
            "marginChangeBps": 0,
            "unit": "조 원",
            "trendSummary": "데이터 없음",
            "periodTransitions": [],
            "multiYearTransition": None,
        }

    active_list = sorted((f for f in financials if _is_confirmed(f)), key=_period_order)
    if not active_list:
        empty = calculate_financial_summary([])
        empty["trendSummary"] = "확정 재무 자료 없음"
        return empty

    latest = active_list[-1]
    active_list = [
        row for row in active_list
        if _basis(row) == _basis(latest)
        and _period_type(row) == _period_type(latest)
        and row.get("currency", "KRW") == latest.get("currency", "KRW")
    ]
    prev = active_list[-2] if len(active_list) >= 2 else active_list[0]
    first = active_list[0]

    unit = latest.get("unit", "조 원")
    rev_latest_100m = _row_amount(latest, "revenue100M", "revenue")
    op_latest_100m = _row_amount(latest, "operatingProfit100M", "operatingProfit")
    rev_prev_100m = _row_amount(prev, "revenue100M", "revenue")
    op_prev_100m = _row_amount(prev, "operatingProfit100M", "operatingProfit")

    rev_formatted = latest.get("revenueFormatted") or format_krw_100m(rev_latest_100m)
    op_formatted = latest.get("operatingProfitFormatted") or format_krw_100m(op_latest_100m)

    revenue_growth = (
        round(((rev_latest_100m - rev_prev_100m) / abs(rev_prev_100m)) * 1000) / 10
        if rev_prev_100m != 0
        else 0.0
    )

    op_growth = None
    if op_prev_100m > 0 and op_latest_100m > 0:
        op_growth = round(((op_latest_100m - op_prev_100m) / abs(op_prev_100m)) * 1000) / 10
        op_status_text = f"{'+' if op_growth >= 0 else ''}{op_growth}%"
    elif op_prev_100m < 0 and op_latest_100m > 0:
        op_status_text = "흑자 전환"
    elif op_prev_100m > 0 and op_latest_100m < 0:
        op_status_text = "적자 전환"
    elif op_prev_100m < 0 and op_latest_100m < 0:
        op_status_text = "적자 축소" if abs(op_latest_100m) < abs(op_prev_100m) else ("적자 확대" if abs(op_latest_100m) > abs(op_prev_100m) else "적자 규모 동일")
    else:
        op_status_text = "-"

    margin_change_bps = round((latest["operatingMargin"] - prev["operatingMargin"]) * 100)

    # Pre-compute explicit period-by-period transitions (2023->2024, 2024->2025) and cumulative span (2023->2025)
    transitions: List[Dict[str, Any]] = []
    for idx in range(1, len(active_list)):
        transitions.append(_compute_pair_transition(active_list[idx - 1], active_list[idx]))

    multi_year_transition = (
        _compute_pair_transition(active_list[0], active_list[-1])
        if len(active_list) >= 3
        else None
    )

    rev_sign = "+" if revenue_growth > 0 else ""
    revenue_change_text = f"{rev_sign}{revenue_growth}%" if rev_prev_100m else "증감률 산출 불가"
    if len(active_list) == 1:
        trend_summary = (
            f"{latest['period']} 기준 매출액 {rev_formatted}, 영업손익 {op_formatted}. "
            "비교할 이전 확정 기간 자료 없음"
        )
    elif op_latest_100m >= 0:
        trend_summary = (
            f"{latest['period']} 기준 매출액 {rev_formatted}({prev['period']} 대비 {revenue_change_text}), "
            f"영업이익 {op_formatted}({prev['period']} 대비 {op_status_text}, 영업이익률 {latest['operatingMargin']}%)"
        )
    else:
        trend_summary = (
            f"{latest['period']} 기준 매출액 {rev_formatted}({prev['period']} 대비 {revenue_change_text}), "
            f"영업손실 {format_krw_100m(abs(op_latest_100m))}({prev['period']} 대비 {op_status_text})"
        )

    return {
        "latestPeriod": latest["period"],
        "prevPeriod": prev["period"] if len(active_list) > 1 else "-",
        "firstPeriod": first["period"],
        "latestRevenue": latest["revenue"],
        "latestOperatingProfit": latest["operatingProfit"],
        "latestRevenue100M": rev_latest_100m,
        "latestOperatingProfit100M": op_latest_100m,
        "latestRevenueFormatted": rev_formatted,
        "latestOperatingProfitFormatted": op_formatted,
        "latestOperatingMargin": latest["operatingMargin"],
        "revenueGrowthRate": revenue_growth,
        "revenueGrowthAvailable": len(active_list) > 1 and rev_prev_100m != 0,
        "opProfitGrowthRate": op_growth if len(active_list) > 1 else None,
        "opProfitStatusText": op_status_text,
        "marginChangeBps": margin_change_bps,
        "unit": unit,
        "trendSummary": trend_summary,
        "periodTransitions": transitions,
        "multiYearTransition": multi_year_transition,
    }


def _generate_mock_price_history(company_id: str) -> List[Dict[str, Any]]:
    base_map: Dict[str, int] = {
        "hanbit-semi": 25000,
        "saerom-equip": 18500,
        "jungwoo-sub": 32000,
        "saerom-memo": 45000,
    }
    base = base_map.get(company_id, 65000)
    points: List[Dict[str, Any]] = []
    current = float(base * 0.88)
    for i in range(60, -1, -1):
        day = max(1, 28 - (i % 28))
        month = max(1, 3 - (i // 28))
        date_str = f"2026.0{month}.{day:02d}"
        wave = ((i * 7) % 11 - 5) * (base * 0.004)
        current = max(base * 0.7, round(current + wave + (base * 0.002)))
        points.append({
            "date": date_str,
            "closePrice": current,
            "openPrice": round(current * 0.99),
            "highPrice": round(current * 1.015),
            "lowPrice": round(current * 0.985),
            "volume": 120000 + (i * 4321) % 180000,
        })
    return points


async def _load_company_bundle(
    company_id: str,
    *,
    refresh: bool = False,
    company_override: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    company = COMPANIES.get(company_id) or next(
        (c for c in COMPANIES_LIST if c["id"] == company_id),
        None,
    )
    if company is None and isinstance(company_override, dict) and company_override.get("ticker"):
        company = {
            "id": str(company_override.get("id") or company_id),
            "name": str(company_override.get("name") or company_override["ticker"]),
            "ticker": str(company_override["ticker"]),
            "themeId": company_override.get("themeId"),
            "isVirtual": False,
            "roleTag": str(company_override.get("roleTag") or "상장사"),
            "summary": str(company_override.get("summary") or ""),
        }
    elif company is None:
        resolved_ticker = get_ticker_for_company(company_id)
        if resolved_ticker:
            from backend.adapters.market_client import COMPANY_NAME_MAP
            company = {
                "id": company_id if company_id.startswith("krx-") else f"krx-{resolved_ticker}",
                "name": COMPANY_NAME_MAP.get(f"krx-{resolved_ticker}") or COMPANY_NAME_MAP.get(company_id) or resolved_ticker,
                "ticker": resolved_ticker,
                "themeId": None,
                "isVirtual": False,
                "roleTag": "상장사",
                "summary": "",
            }
    if company is None:
        return {
            "company": {"id": company_id, "name": company_id, "ticker": "-", "isVirtual": False},
            "financials": [],
            "annualFinancials": [],
            "quarterlyFinancials": [],
            "priceHistory": [],
            "news": [],
            "sources": [],
            "liveSnapshot": None,
            "isLive": False,
            "fetchFailed": True,
        }

    live = None
    if not company.get("isVirtual") and (
        is_real_stock(company["id"]) or is_real_stock(company["name"]) or is_real_stock(str(company.get("ticker") or ""))
    ):
        lookup_key = company["id"] if is_real_stock(company["id"]) else str(company.get("ticker") or company["id"])
        if refresh:
            live = await fetch_live_market_data(lookup_key, company["name"], refresh=True)
        else:
            live = await fetch_live_market_data(lookup_key, company["name"])

    if live is not None:
        enriched_comp = dict(company)
        if live.get("companyName") and (not enriched_comp.get("name") or enriched_comp["name"] == enriched_comp.get("ticker")):
            enriched_comp["name"] = str(live["companyName"])
        if live.get("corporationSummary") and (company["id"].startswith("krx-") or not enriched_comp.get("summary")):
            enriched_comp["summary"] = live["corporationSummary"]
            enriched_comp["SelectReason"] = f"{live['companyName']}({live['ticker']}) — {live['corporationSummary'][:80]}"
        latest_f = _get_latest_confirmed_row(live.get("financials") or [])
        if latest_f:
            quote_text = (
                f"현재가 {live['currentPrice']}원 ({live.get('changeRate', '-')})"
                if live.get("quoteAvailable", live.get("currentPrice") not in (None, "", "-"))
                else "현재가 미확인"
            )
            enriched_comp["financialHighlight"] = (
                f"{quote_text} · "
                f"{latest_f['period']} 매출 {latest_f['revenueFormatted']}, 영업이익 {latest_f['operatingProfitFormatted']}"
            )
        else:
            enriched_comp["financialHighlight"] = (
                "시세 조회됨 · 확정 재무 자료 확인 필요"
                if live.get("quoteAvailable", live.get("currentPrice") not in (None, "", "-"))
                else "일부 자료 조회됨 · 현재가 및 확정 재무 자료 확인 필요"
            )
        missing = list(live.get("missingSections") or [])
        if not live.get("financials") and "financials" not in missing:
            missing.append("financials")
        return {
            "company": enriched_comp,
            "financials": live.get("financials") or [],
            "annualFinancials": live.get("annualFinancials") or [],
            "quarterlyFinancials": live.get("quarterlyFinancials") or [],
            "priceHistory": live.get("priceHistory") or [],
            "news": live.get("news") or [],
            "sources": live.get("sources") or [],
            "liveSnapshot": live,
            "isLive": True,
            "fetchFailed": False,
            "missingSections": missing,
            "collectionIssues": missing,
        }

    # Real-company requests never substitute fixtures, even for a catalog company.
    if not company.get("isVirtual"):
        return {
            "company": company,
            "financials": [],
            "annualFinancials": [],
            "quarterlyFinancials": [],
            "priceHistory": [],
            "news": [],
            "sources": [],
            "liveSnapshot": None,
            "isLive": False,
            "fetchFailed": True,
            "missingSections": ["quote", "financials", "news", "priceHistory"],
            "collectionIssues": ["market_fetch_failed"],
        }

    fin = get_normalized_financials(company["id"])
    news = get_normalized_news(company["id"])
    src_ids = list(company.get("sourceIds") or [])
    for n in news:
        if n.get("sourceId") and n["sourceId"] not in src_ids:
            src_ids.append(n["sourceId"])
    sources = [get_normalized_source(sid) for sid in src_ids] if src_ids else []

    return {
        "company": company,
        "financials": fin,
        "annualFinancials": fin,
        "quarterlyFinancials": [],
        "priceHistory": _generate_mock_price_history(company["id"]) if company.get("isVirtual") else [],
        "news": news,
        "sources": sources,
        "liveSnapshot": live,
        "isLive": False,
        "fetchFailed": False,
    }


def _get_latest_confirmed_row(financials: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not financials:
        return None
    confirmed = sorted((f for f in financials if _is_confirmed(f)), key=_period_order)
    return confirmed[-1] if confirmed else None


def calculate_interval_summary(before: Dict[str, Any], after: Dict[str, Any]) -> Dict[str, Any]:
    """Summarise an explicit interval without sorting away the user's direction."""
    transition = _compute_pair_transition(before, after)
    result = calculate_financial_summary([after])
    result.update(prevPeriod=before['period'], firstPeriod=before['period'],
                  revenueGrowthRate=transition['revenueGrowthRate'],
                  revenueGrowthAvailable=transition['revenueGrowthAvailable'],
                  opProfitGrowthRate=transition['opProfitGrowthRate'],
                  opProfitStatusText=transition['opProfitStatusText'],
                  marginChangeBps=round(transition['marginChangePpt'] * 100),
                  trendSummary=transition['summaryText'], periodTransitions=[transition], multiYearTransition=None)
    return result


def _comparison_key(row: Dict[str, Any]) -> tuple:
    return (str(row.get('period', '')).strip(), _basis(row), _period_type(row), row.get('currency', 'KRW'))


def _comparison_values(row: Dict[str, Any]) -> tuple:
    """Exact comparable values; source IDs/display units do not identify facts."""
    scale = {'조 원': Decimal(10000), '억원': Decimal(1), '억 원': Decimal(1), '원': Decimal('0.00000001')}
    amounts = []
    for field in ('revenue', 'operatingProfit', 'netIncome'):
        raw, displayed = row.get(field + '100M'), row.get(field)
        if raw is not None:
            amounts.append(Decimal(str(raw).replace(',', '')))
        elif displayed is not None:
            amounts.append(Decimal(str(displayed).replace(',', '')) * scale.get(row.get('unit', '조 원'), Decimal(1)))
        else:
            amounts.append(None)
    margin = row.get('operatingMargin')
    return (*amounts, Decimal(str(margin)) if margin is not None else None)


def _comparison_ratio_facts(bundle1: Dict[str, Any], bundle2: Dict[str, Any],
                            row1: Dict[str, Any], row2: Dict[str, Any], selection: Dict[str, Any]) -> list[dict]:
    """Derive positive monetary ratios from the selected, identical report basis."""
    required = (selection.get('toPeriod'), selection.get('basis'), selection.get('periodType'), selection.get('currency'))
    if (required[1] not in {'CFS', 'OFS'} or required[2] not in {'annual', 'quarter'}
            or not re.fullmatch(r'[A-Z]{3}', str(required[3]))
            or any(_comparison_key(row) != required or not _is_confirmed(row) for row in (row1, row2))):
        return []
    entries = []
    for index, (bundle, row) in enumerate(((bundle1, row1), (bundle2, row2))):
        company_id = bundle['company']['id']
        if row.get('companyId') not in (None, '', company_id):
            return []
        entries.append((company_id, row, bundle.get('financials') or [], 'financials' if index == 0 else 'peerFinancials'))
    facts = []
    for position, metric in enumerate(('revenue', 'operatingProfit')):
        amounts = [_comparison_values(entry[1])[position] for entry in entries]
        if any(amount is None or not amount.is_finite() or amount <= 0 for amount in amounts):
            continue
        sources = []
        for entry, amount in zip(entries, amounts):
            _, row, rows, field = entry
            column = metric + '100M' if row.get(metric + '100M') is not None else metric
            sources.append(dict(amount100M=str(amount), sourceId=row.get('sourceId'),
                                fieldPath=f'$.{field}[{rows.index(row)}].{column}',
                                basisSourceId=(row.get('basisEvidence') or {}).get('sourceId')))
        for numerator, denominator in ((0, 1), (1, 0)):
            facts.append(dict(kind='company_amount_ratio', numeratorCompanyId=entries[numerator][0],
                              denominatorCompanyId=entries[denominator][0], metric=metric,
                              period=required[0], basis=required[1], periodType=required[2], currency=required[3],
                              value=str(amounts[numerator] / amounts[denominator]),
                              numerator=sources[numerator], denominator=sources[denominator]))
    return facts


def _select_comparison_periods(rows1: List[Dict[str, Any]], rows2: List[Dict[str, Any]],
                               request_message: str, allow_basis_fallback: bool = False) -> tuple:
    requested = requested_periods(request_message)
    selection = dict(fromPeriod=None, toPeriod=None, basis=None, periodType=None, currency=None,
                     requested=requested, requestMessage=request_message)
    confirmed1 = [row for row in rows1 if _is_confirmed(row)]
    confirmed2 = [row for row in rows2 if _is_confirmed(row)]
    def eligible(row):
        return (_basis(row) != 'UNKNOWN' and _period_type(row) in {'annual', 'quarter'}
                and bool(requested_periods(str(row.get('period', ''))))
                and bool(re.fullmatch(r'[A-Z]{3}', str(row.get('currency', 'KRW')))))

    pairs = [(a, b) for a in confirmed1 for b in confirmed2
             if _comparison_key(a) == _comparison_key(b) and eligible(a) and eligible(b)]

    def matches(row, requested_period):
        # A requested year is an annual request, not permission to substitute
        # one of that year's quarters when the annual report is unavailable.
        return row_matches_period(row, requested_period) and ('Q' in requested_period or _period_type(row) == 'annual')

    candidates = [pair for pair in pairs if not requested or matches(pair[0], requested[-1])]
    # 계획04: When comparing live KRX snapshots where DART basis is unconfirmed or CFS/OFS differs,
    # allow pairing confirmed rows of the same period/periodType/currency with transparent basis labeling.
    used_basis_fallback = False
    if not candidates and allow_basis_fallback:
        def eligible_relaxed(row):
            return (_period_type(row) in {'annual', 'quarter'}
                    and bool(requested_periods(str(row.get('period', ''))))
                    and bool(re.fullmatch(r'[A-Z]{3}', str(row.get('currency', 'KRW')))))
        relaxed_pairs = [
            (a, b) for a in confirmed1 for b in confirmed2
            if str(a.get('period', '')).strip() == str(b.get('period', '')).strip()
            and _period_type(a) == _period_type(b)
            and a.get('currency', 'KRW') == b.get('currency', 'KRW')
            and eligible_relaxed(a) and eligible_relaxed(b)
        ]
        candidates = [pair for pair in relaxed_pairs if not requested or matches(pair[0], requested[-1])]
        if candidates:
            pairs = relaxed_pairs
            used_basis_fallback = True
    if not candidates:
        reasons = []
        if requested:
            reasons.append(f"요청 기간({' → '.join(requested[-2:])})의 공통 확정 재무 자료 또는 동일 비교 기준 미확보")
        latest1, latest2 = _get_latest_confirmed_row(confirmed1), _get_latest_confirmed_row(confirmed2)
        if not latest1 or not latest2:
            reasons.append('비교 대상 확정 재무 데이터 누락')
        else:
            if latest1.get('period') != latest2.get('period'):
                reasons.append('공통으로 비교 가능한 결산 기준 기간 없음')
            if 'UNKNOWN' in (_basis(latest1), _basis(latest2)):
                reasons.append('연결/별도 회계 기준 미확인')
            elif _basis(latest1) != _basis(latest2):
                reasons.append('연결/별도 회계 기준 불일치')
            if _period_type(latest1) != _period_type(latest2) or 'unknown' in (_period_type(latest1), _period_type(latest2)):
                reasons.append('연간/분기 자료 구분 불일치 또는 미확인')
            if latest1.get('currency', 'KRW') != latest2.get('currency', 'KRW'):
                reasons.append('통화 기준 불일치')
        return [], [], selection, ', '.join(reasons) or '공통 확정 기간 및 동일 비교 기준 자료 없음'
    target = max(candidates, key=lambda pair: _period_order(pair[0]))
    target_key = _comparison_key(target[0])
    # Do not choose CFS over OFS (or annual over quarterly) by list position.
    if not used_basis_fallback and len({_comparison_key(pair[0]) for pair in candidates if pair[0]['period'] == target[0]['period']}) > 1:
        return [], [], selection, '동일 기간에 여러 비교 기준이 있어 연결/별도·기간 종류 선택 필요'
    def conflicting_values(repeated):
        return any(len({_comparison_values(pair[index]) for pair in repeated}) > 1 for index in (0, 1))

    repeated_targets = [pair for pair in candidates if _comparison_key(pair[0]) == target_key]
    if not used_basis_fallback and conflicting_values(repeated_targets):
        return [], [], selection, f"종료 기간({target_key[0]})의 동일 기준 중복 재무 값 불일치"
    resolved_basis = _basis(target[0]) if _basis(target[0]) == _basis(target[1]) else 'UNKNOWN'
    selection.update(
        toPeriod=target_key[0],
        basis=resolved_basis,
        periodType=target_key[2],
        currency=target_key[3],
    )
    if used_basis_fallback:
        starts = [
            pair for pair in pairs
            if _period_type(pair[0]) == target_key[2] and pair[0].get('currency', 'KRW') == target_key[3]
            and ((len(requested) >= 2 and matches(pair[0], requested[-2]))
                 or (not requested and _period_order(pair[0]) < _period_order(target[0])))
        ]
    else:
        starts = [pair for pair in pairs if _comparison_key(pair[0])[1:] == target_key[1:]
                  and ((len(requested) >= 2 and matches(pair[0], requested[-2]))
                       or (not requested and _period_order(pair[0]) < _period_order(target[0])))]
    if len(requested) >= 2 and not starts:
        return [], [], selection, f"요청 시작 기간({requested[-2]})의 동일 기준 공통 확정 자료 미확보"
    if starts:
        before = max(starts, key=lambda pair: _period_order(pair[0]))
        repeated_starts = [pair for pair in starts if _comparison_key(pair[0]) == _comparison_key(before[0])]
        if not used_basis_fallback and conflicting_values(repeated_starts):
            return [], [], selection, f"시작 기간({before[0]['period']})의 동일 기준 중복 재무 값 불일치"
        selection['fromPeriod'] = before[0]['period']
        return [before[0], target[0]], [before[1], target[1]], selection, None
    return [target[0]], [target[1]], selection, None


def _build_dynamic_comparison(
    bundle1: Dict[str, Any],
    bundle2: Dict[str, Any],
    sum1: Dict[str, Any],
    sum2: Dict[str, Any],
    theme_name: str,
    request_message: str = '',
) -> Dict[str, Any]:
    c1, c2 = bundle1["company"], bundle2["company"]
    live1, live2 = bundle1.get("liveSnapshot"), bundle2.get("liveSnapshot")
    is_live_comparison = bool(bundle1.get("isLive") or bundle2.get("isLive") or (live1 and live2))

    selected1, selected2, selection, selection_error = _select_comparison_periods(
        bundle1.get('financials') or [], bundle2.get('financials') or [],
        request_message, allow_basis_fallback=is_live_comparison)
    if selection_error:
        return {
            "themeId": c1.get("themeId"), "company1Id": c1['id'], "company2Id": c2['id'],
            "company1Name": c1['name'], "company2Name": c2['name'],
            "comparable": False, "growthComparable": False, "status": "incompatible",
            "selection": selection, "mismatchReason": selection_error,
            "summary": f"{c1['name']}와 {c2['name']}는 {selection_error}로 해당 기간의 직접 비교를 보류합니다.",
            "metrics": [],
            "sourceIds": [s['sourceId'] for s in bundle1.get('sources', []) + bundle2.get('sources', [])],
        }
    # Comparison quantities must be calculated from the selected common rows,
    # never the independent latest summaries supplied by older callers.
    sum1 = calculate_interval_summary(*selected1) if len(selected1) == 2 else calculate_financial_summary(selected1)
    sum2 = calculate_interval_summary(*selected2) if len(selected2) == 2 else calculate_financial_summary(selected2)

    metrics: List[Dict[str, str]] = []
    if live1 and live2:
        q1_avail = bool(live1.get("quoteAvailable", live1.get("currentPrice") not in (None, "", "-", "0")))
        q2_avail = bool(live2.get("quoteAvailable", live2.get("currentPrice") not in (None, "", "-", "0")))
        per1_str = live1.get("perDisplay") or live1.get("per", "-")
        per2_str = live2.get("perDisplay") or live2.get("per", "-")
        metrics.append({
            "metricName": "현재 주가 (등락률)",
            "comp1Value": f"{live1['currentPrice']}원 ({live1['changeRate']})" if q1_avail else "현재가 미확인",
            "comp2Value": f"{live2['currentPrice']}원 ({live2['changeRate']})" if q2_avail else "현재가 미확인",
        })
        metrics.append({
            "metricName": "시가총액 · 외국인 지분율",
            "comp1Value": f"{live1.get('marketCap', '-')} / 외국인 {live1.get('foreignRate', '-')}",
            "comp2Value": f"{live2.get('marketCap', '-')} / 외국인 {live2.get('foreignRate', '-')}",
        })
        metrics.append({
            "metricName": "PER / PBR / ROE",
            "comp1Value": f"PER {per1_str} / PBR {live1.get('pbr', '-')} / ROE {live1.get('roe', '-')}",
            "comp2Value": f"PER {per2_str} / PBR {live2.get('pbr', '-')} / ROE {live2.get('roe', '-')}",
        })

    op_period_label = f"최근 영업이익 ({sum1['latestPeriod']} 기준)"
    metrics.extend([
        {
            "metricName": f"최근 매출액 ({sum1['latestPeriod']} 기준)",
            "comp1Value": sum1["latestRevenueFormatted"],
            "comp2Value": sum2["latestRevenueFormatted"],
            "winner": c1["id"] if sum1.get("latestRevenue100M", 0) >= sum2.get("latestRevenue100M", 0) else c2["id"],
        },
        {
            "metricName": op_period_label,
            "comp1Value": (f"{sum1['latestOperatingProfitFormatted']} ({sum1['prevPeriod']} 대비 {sum1['opProfitStatusText']})"
                           if selection['fromPeriod'] else sum1['latestOperatingProfitFormatted']),
            "comp2Value": (f"{sum2['latestOperatingProfitFormatted']} ({sum2['prevPeriod']} 대비 {sum2['opProfitStatusText']})"
                           if selection['fromPeriod'] else sum2['latestOperatingProfitFormatted']),
            "winner": c1["id"] if sum1.get("latestOperatingProfit100M", 0) >= sum2.get("latestOperatingProfit100M", 0) else c2["id"],
        },
        {
            "metricName": "영업이익률 (수익성)",
            "comp1Value": f"{sum1['latestOperatingMargin']}%",
            "comp2Value": f"{sum2['latestOperatingMargin']}%",
            "winner": c1["id"] if sum1["latestOperatingMargin"] >= sum2["latestOperatingMargin"] else c2["id"],
        },
    ])
    growth_comparable = (
        sum1.get("prevPeriod") == sum2.get("prevPeriod")
        and sum1.get("revenueGrowthAvailable", False)
        and sum2.get("revenueGrowthAvailable", False)
    )
    if growth_comparable:
        metrics.append({
            "metricName": f"매출 성장률 ({sum1.get('prevPeriod', '전기')} → {sum1['latestPeriod']})",
            "comp1Value": f"{'+' if sum1['revenueGrowthRate'] > 0 else ''}{sum1['revenueGrowthRate']}%",
            "comp2Value": f"{'+' if sum2['revenueGrowthRate'] > 0 else ''}{sum2['revenueGrowthRate']}%",
            "winner": c1["id"] if sum1["revenueGrowthRate"] >= sum2["revenueGrowthRate"] else c2["id"],
        })

    scale_winner = c1["name"] if sum1.get("latestRevenue100M", 0) >= sum2.get("latestRevenue100M", 0) else c2["name"]
    margin_winner = c1["name"] if sum1["latestOperatingMargin"] >= sum2["latestOperatingMargin"] else c2["name"]

    performance_only = asks_for_performance_comparison(request_message)
    basis = {"CFS": "연결", "OFS": "별도"}.get(selection["basis"], "회계 기준 미확인")
    period_type = "분기" if selection["periodType"] == "quarter" else "연간"
    shared_theme = c1.get("themeId") and c1.get("themeId") == c2.get("themeId")
    theme_intro = f"{theme_name} 대표 종목인 " if shared_theme else ""
    base_summary = (
        f"{theme_intro}{c1['name']}와 {c2['name']}의 {sum1['latestPeriod']} 동일 결산 기준 비교 결과, "
        f"매출 외형 규모에서는 {scale_winner}({sum1['latestRevenueFormatted'] if scale_winner == c1['name'] else sum2['latestRevenueFormatted']})가 앞서며, "
        f"영업이익률(수익성) 측면에서는 {margin_winner}({sum1['latestOperatingMargin'] if margin_winner == c1['name'] else sum2['latestOperatingMargin']}%)가 우위를 보이고 있습니다."
    )
    if performance_only:
        sales = (f"매출 규모는 {scale_winner}가 더 큽니다" if sum1.get("latestRevenue100M") != sum2.get("latestRevenue100M")
                 else "두 기업의 매출 규모는 같습니다")
        margins = (f"영업이익률은 {margin_winner}가 더 높습니다" if sum1["latestOperatingMargin"] != sum2["latestOperatingMargin"]
                   else "영업이익률은 같습니다")
        base_summary = f"{selection['toPeriod']} {period_type} 실적({basis})을 비교하면 {sales}. {margins}."
    explicit_interval = len(selection['requested']) >= 2 and bool(selection['fromPeriod'])
    if explicit_interval:
        full_summary = (
            f"{c1['name']}와 {c2['name']}의 {selection['fromPeriod']}부터 {selection['toPeriod']}까지 "
            f"{period_type} 실적을 비교했습니다. ({basis})"
            f"\n\n실적 흐름\n• {c1['name']} · {sum1['trendSummary']}\n• {c2['name']} · {sum2['trendSummary']}"
        )
    elif performance_only or (live1 and live2):
        full_summary = (
            f"{base_summary}\n\n실적 흐름:\n"
            f"• {c1['name']}: {sum1['latestPeriod']} 매출액 {sum1['latestRevenueFormatted']}, 영업손익 {sum1['latestOperatingProfitFormatted']} (영업이익률 {sum1['latestOperatingMargin']}%)\n"
            f"• {c2['name']}: {sum2['latestPeriod']} 매출액 {sum2['latestRevenueFormatted']}, 영업손익 {sum2['latestOperatingProfitFormatted']} (영업이익률 {sum2['latestOperatingMargin']}%)"
        )
    else:
        full_summary = base_summary
    if live1 and live2 and not performance_only and (not explicit_interval or re.search(r"밸류|기업가치|시가총액|(?<![A-Z])(?:PER|PBR|ROE)(?![A-Z])", request_message, re.I)):
        p1_str = live1.get("perDisplay") or live1.get("per", "-")
        p2_str = live2.get("perDisplay") or live2.get("per", "-")
        full_summary += (
            f"\n\n밸류에이션:\n"
            f"• {c1['name']}: 시가총액 {live1.get('marketCap', '-')}, PER {p1_str}, PBR {live1.get('pbr', '-')}, ROE {live1.get('roe', '-')}\n"
            f"• {c2['name']}: 시가총액 {live2.get('marketCap', '-')}, PER {p2_str}, PBR {live2.get('pbr', '-')}, ROE {live2.get('roe', '-')}"
        )

    return {
        "themeId": c1.get("themeId"),
        "company1Id": c1["id"],
        "company2Id": c2["id"],
        "company1Name": c1["name"],
        "company2Name": c2["name"],
        "comparable": True,
        "selection": selection,
        "financialSummaries": {c1['id']: sum1, c2['id']: sum2},
        "derivedFacts": _comparison_ratio_facts(bundle1, bundle2, selected1[-1], selected2[-1], selection),
        "growthComparable": growth_comparable,
        "growthMismatchReason": None if growth_comparable else ("단일 요청 기간이므로 증감률 비교 미요청" if len(selection['requested']) == 1
                                                                else "동일한 시작 기간의 공통 확정 자료 또는 비교 기준값 부족"),
        "status": "ok",
        "summary": full_summary,
        "metrics": metrics,
        "sourceIds": [s["sourceId"] for s in (bundle1["sources"] + bundle2["sources"])],
    }


async def plan_evidence(
    intent: str,
    target_theme_id: Optional[str] = None,
    target_company_ids: Optional[List[str]] = None,
    candidate_company_ids: Optional[List[str]] = None,
    request_message: str = '',
    previous_company_ids: Optional[List[str]] = None,
    is_follow_up_explore: bool = False,
    candidate_exhausted: bool = False,
    refresh: bool = False,
    explore_role_filter: Optional[List[str]] = None,
    news_only: bool = False,
    quote_scope: dict[str, Any] | None = None,
) -> Dict[str, Any]:
    if quote_scope and target_company_ids and len(target_company_ids) == 1:
        company = COMPANIES.get(target_company_ids[0])
        companies = [dict(company)] if company and not company.get("isVirtual") else []
        quote = await fetch_company_quote(
            company["id"], company["name"], quote_scope["quoteFields"], basis=quote_scope["quoteBasis"]
        ) if companies else None
        theme = next((theme for theme in THEMES if company and theme["id"] == company.get("themeId")), None)
        return {
            "theme": theme,
            "companies": companies,
            "sources": quote["sources"] if quote else [],
            "liveQuotes": {company["id"]: quote} if quote else {},
            "isLive": bool(quote),
            "fetchFailed": quote is None,
        }

    if news_only:
        companies = [dict(COMPANIES[key]) for key in (target_company_ids or [])
                     if key in COMPANIES and not COMPANIES[key].get("isVirtual")]
        batches = await asyncio.gather(*(fetch_company_news(company["id"], company["name"], refresh=refresh)
                                         for company in companies))
        return {
            "theme": next((theme for theme in THEMES if theme["id"] == target_theme_id), None),
            "companies": companies,
            "news": [dict(item, companyId=company["id"]) for company, (articles, _) in zip(companies, batches) for item in articles],
            "sources": [source for _, sources in batches for source in sources],
            "isLive": any(articles for articles, _ in batches),
            "_focusedNews": True,
        }

    # 1. General chat, Concept explanation, Broad theme overview, or Clarification -> Do NOT attach virtual/mock companies
    if intent in ("general", "concept", "broad_theme", "clarify"):
        theme = next((t for t in THEMES if t["id"] == target_theme_id), None) if target_theme_id else None
        candidate_companies = [
            COMPANIES[cid] for cid in (candidate_company_ids or []) if cid in COMPANIES
        ]
        return {
            "theme": theme,
            "companies": [],
            "candidateCompanies": candidate_companies,
            "financials": [],
            "annualFinancials": [],
            "quarterlyFinancials": [],
            "priceHistory": [],
            "news": [],
            "sources": [],
            "liveQuotes": {},
            "isLive": True,
        }

    theme = next((t for t in THEMES if t["id"] == target_theme_id), THEMES[0])
    company_ids = target_company_ids or []
    excluded_set = set(previous_company_ids or [])

    # 2. Theme Exploration -> Show ONLY Real KRX Listed Companies with Live Market Snapshots
    if intent == "explore":
        real_theme_companies = [
            dict(c) for c in COMPANIES_LIST
            if c.get("themeId") == theme["id"] and not c.get("isVirtual")
        ]
        previous_companies = [
            dict(COMPANIES[cid])
            for cid in (previous_company_ids or [])
            if cid in COMPANIES and not COMPANIES[cid].get("isVirtual")
        ]

        if candidate_exhausted:
            return {
                "intent": "explore",
                "theme": theme,
                "companies": [],
                "previousCompanies": previous_companies if explore_role_filter else (previous_companies or real_theme_companies),
                "isFollowUpExplore": True,
                "candidateExhausted": True,
                "financials": [],
                "annualFinancials": [],
                "quarterlyFinancials": [],
                "priceHistory": [],
                "financialSummary": None,
                "news": [],
                "sources": [],
                "liveQuotes": {},
                "isLive": True,
                "fetchFailed": False,
                "collectionIssues": [],
            }

        if company_ids:
            selected_companies = [
                dict(COMPANIES[cid])
                for cid in company_ids
                if cid in COMPANIES
                and not COMPANIES[cid].get("isVirtual")
                and cid not in excluded_set
            ]
        else:
            unseen_companies = [c for c in real_theme_companies if c["id"] not in excluded_set]
            batch_limit = 2 if (is_follow_up_explore or excluded_set) else 4
            selected_companies = [dict(c) for c in unseen_companies[:batch_limit]]

        if (is_follow_up_explore or excluded_set) and not selected_companies:
            return {
                "intent": "explore",
                "theme": theme,
                "companies": [],
                "previousCompanies": previous_companies or real_theme_companies,
                "isFollowUpExplore": True,
                "candidateExhausted": True,
                "financials": [],
                "annualFinancials": [],
                "quarterlyFinancials": [],
                "priceHistory": [],
                "financialSummary": None,
                "news": [],
                "sources": [],
                "liveQuotes": {},
                "isLive": True,
                "fetchFailed": False,
                "collectionIssues": [],
            }

        live_quotes: Dict[str, Any] = {}
        sources: List[Dict[str, Any]] = []
        all_news: List[Dict[str, Any]] = []

        business_task = asyncio.create_task(load_business_documents(
            str(company["ticker"]) for company in selected_companies if company.get("ticker")
        ))
        for rc in selected_companies:
            role = str(rc.get("roleTag") or "").replace(" 선도", "").strip()
            rc["roleTag"] = role
            rc["summary"] = describe_company_role(rc)
            rc["description"] = rc["summary"]
            rc["SelectReason"] = rc["summary"]
            live = await fetch_live_market_data(rc["id"], rc["name"])
            if live:
                live_quotes[rc["id"]] = live
                lf = _get_latest_confirmed_row(live.get("financials") or [])
                if lf:
                    quote_text = (
                        f"현재가 {live['currentPrice']}원 ({live.get('changeRate', '-')})"
                        if live.get("quoteAvailable", live.get("currentPrice") not in (None, "", "-"))
                        else "현재가 미확인"
                    )
                    rc["financialHighlight"] = (
                        f"{quote_text} · "
                        f"시총 {live['marketCap']} · {lf['period']} 매출 {lf['revenueFormatted']}"
                    )
                if live.get("sources"):
                    explore_src = dict(live["sources"][0])
                    explore_src["shortLabel"] = f"{rc['name']} · 재무/시세 ({explore_src.get('date', '-')})"
                    sources.append(explore_src)
                if live.get("news"):
                    all_news.extend(live["news"][:2])
            else:
                rc["collectionFailed"] = True

        business_documents = await business_task
        for company in selected_companies:
            document = business_documents.get(company.get("ticker"))
            if not document:
                continue
            terms = re.findall(r"[가-힣A-Za-z0-9]+", f"{theme['name']} {company.get('roleTag') or ''}")
            if business := summarize_company_business(document, terms):
                company.update(summary=business["businessSummary"], description=business["businessSummary"],
                               SelectReason=business["businessSummary"], businessSourceId=business["evidence"]["sourceId"])
                sources.append({**business["evidence"], "companyId": company["id"]})

        lead_bundle = await _load_company_bundle(selected_companies[0]["id"]) if selected_companies else None
        second_live = live_quotes.get(selected_companies[1]["id"]) if len(selected_companies) > 1 else None
        return {
            "intent": "explore",
            "theme": theme,
            "companies": selected_companies,
            "previousCompanies": previous_companies,
            "isFollowUpExplore": bool(is_follow_up_explore or excluded_set),
            "candidateExhausted": False,
            "financials": lead_bundle["financials"] if lead_bundle else [],
            "annualFinancials": lead_bundle["annualFinancials"] if lead_bundle else [],
            "quarterlyFinancials": lead_bundle["quarterlyFinancials"] if lead_bundle else [],
            "priceHistory": lead_bundle["priceHistory"] if lead_bundle else [],
            "peerFinancials": (second_live.get("financials") or []) if second_live else [],
            "peerQuarterlyFinancials": (second_live.get("quarterlyFinancials") or []) if second_live else [],
            "peerPriceHistory": (second_live.get("priceHistory") or []) if second_live else [],
            "peerNews": (second_live.get("news") or []) if second_live else [],
            "financialSummary": calculate_financial_summary(lead_bundle["financials"]) if lead_bundle else None,
            "news": all_news,
            "sources": sources,
            "liveQuotes": live_quotes,
            "isLive": bool(live_quotes),
            "fetchFailed": not live_quotes and (not lead_bundle or lead_bundle.get("fetchFailed", False)),
            "collectionIssues": [c["id"] for c in selected_companies if c["id"] not in live_quotes],
        }

    # 3. Compare two companies (or summary of 2 compared companies)
    if intent == "compare" or (intent == "summary" and len(company_ids) >= 2):
        id1 = company_ids[0] if len(company_ids) > 0 else "samsung-elec"
        id2 = company_ids[1] if len(company_ids) > 1 else "sk-hynix"
        b1 = await _load_company_bundle(id1, refresh=True) if refresh else await _load_company_bundle(id1)
        b2 = await _load_company_bundle(id2, refresh=True) if refresh else await _load_company_bundle(id2)
        sum1 = calculate_financial_summary(b1["financials"])
        sum2 = calculate_financial_summary(b2["financials"])
        comp_theme = next((t for t in THEMES if t["id"] == b1["company"].get("themeId")), theme)
        comparison = _build_dynamic_comparison(b1, b2, sum1, sum2, comp_theme["name"], request_message=request_message)

        seen_src = set()
        merged_sources = []
        for s in b1["sources"] + b2["sources"]:
            if s["sourceId"] not in seen_src:
                seen_src.add(s["sourceId"])
                merged_sources.append(s)

        return {
            "theme": comp_theme,
            "companies": [b1["company"], b2["company"]],
            "financials": b1["financials"],
            "annualFinancials": b1["annualFinancials"],
            "quarterlyFinancials": b1["quarterlyFinancials"],
            "priceHistory": b1["priceHistory"],
            "financialSummary": sum1,
            "peerFinancials": b2["financials"],
            "peerFinancialSummary": sum2,
            "peerPriceHistory": b2["priceHistory"],
            "primaryNews": b1["news"],
            "peerNews": b2["news"],
            "news": b1["news"] + b2["news"],
            "comparison": comparison,
            "sources": merged_sources,
            "liveQuotes": {
                k: v
                for k, v in [(b1["company"]["id"], b1["liveSnapshot"]), (b2["company"]["id"], b2["liveSnapshot"])]
                if v
            },
            "isLive": bool(b1.get("isLive") or b2.get("isLive")),
            "fetchFailed": bool(b1.get("fetchFailed") and b2.get("fetchFailed")),
            "collectionIssues": [c["company"]["id"] for c in (b1, b2) if c.get("fetchFailed") or c.get("collectionIssues")],
            "missingSections": list(dict.fromkeys((b1.get("missingSections") or []) + (b2.get("missingSections") or []))),
        }

    # 4. Analyze, Evaluate, or Summarize a specific company
    target_id = company_ids[0] if company_ids else "samsung-elec"
    bundle = await _load_company_bundle(target_id, refresh=True) if refresh else await _load_company_bundle(target_id)
    fin_summary = calculate_financial_summary(bundle["financials"])
    comp_theme = next((t for t in THEMES if t["id"] == bundle["company"].get("themeId")), None) if bundle["company"].get("themeId") else None

    return {
        "theme": comp_theme,
        "companies": [bundle["company"]],
        "financials": bundle["financials"],
        "annualFinancials": bundle["annualFinancials"],
        "quarterlyFinancials": bundle["quarterlyFinancials"],
        "priceHistory": bundle["priceHistory"],
        "financialSummary": fin_summary,
        "news": bundle["news"],
        "sources": bundle["sources"],
        "liveQuotes": {bundle["company"]["id"]: bundle["liveSnapshot"]} if bundle["liveSnapshot"] else {},
        "isLive": bool(bundle.get("isLive")),
        "fetchFailed": bool(bundle.get("fetchFailed")),
        "collectionIssues": bundle.get("collectionIssues") or [],
        "missingSections": bundle.get("missingSections") or [],
    }


async def analyze_company_financials(
    company_id: str,
    *,
    company_override: Optional[Dict[str, Any]] = None,
    refresh: bool = False,
) -> Dict[str, Any]:
    bundle = await _load_company_bundle(company_id, refresh=refresh, company_override=company_override)
    summary = calculate_financial_summary(bundle["financials"])
    return {
        "company": bundle["company"],
        "financials": bundle["financials"],
        "annualFinancials": bundle["annualFinancials"],
        "quarterlyFinancials": bundle["quarterlyFinancials"],
        "priceHistory": bundle["priceHistory"],
        "financialSummary": summary,
        "news": bundle["news"],
        "sources": bundle["sources"],
        "liveQuote": bundle["liveSnapshot"],
        "isLive": bool(bundle.get("isLive")),
        "fetchFailed": bool(bundle.get("fetchFailed")),
        "collectionIssues": bundle.get("collectionIssues") or [],
        "missingSections": bundle.get("missingSections") or [],
    }


async def compare_two_companies(
    company1: Dict[str, Any],
    company2: Dict[str, Any],
    *,
    request_message: str = "",
    refresh: bool = False,
) -> Dict[str, Any]:
    """Compare any two listed KRX companies (catalog or dynamic) with full canvas/export payload."""
    b1, b2 = await asyncio.gather(
        _load_company_bundle(str(company1["id"]), refresh=refresh, company_override=company1),
        _load_company_bundle(str(company2["id"]), refresh=refresh, company_override=company2),
    )
    sum1 = calculate_financial_summary(b1["financials"])
    sum2 = calculate_financial_summary(b2["financials"])
    comp_theme = next((t for t in THEMES if t["id"] == b1["company"].get("themeId")), None)
    theme_name = comp_theme["name"] if comp_theme else "국내 상장사"
    comparison = _build_dynamic_comparison(b1, b2, sum1, sum2, theme_name, request_message=request_message)

    seen_src: set[str] = set()
    merged_sources: List[Dict[str, Any]] = []
    for s in b1["sources"] + b2["sources"]:
        sid = s.get("sourceId")
        if sid and sid not in seen_src:
            seen_src.add(sid)
            merged_sources.append(s)

    return {
        "theme": comp_theme,
        "companies": [b1["company"], b2["company"]],
        "financials": b1["financials"],
        "annualFinancials": b1["annualFinancials"],
        "quarterlyFinancials": b1["quarterlyFinancials"],
        "priceHistory": b1["priceHistory"],
        "financialSummary": sum1,
        "peerFinancials": b2["financials"],
        "peerAnnualFinancials": b2["annualFinancials"],
        "peerQuarterlyFinancials": b2["quarterlyFinancials"],
        "peerFinancialSummary": sum2,
        "peerPriceHistory": b2["priceHistory"],
        "primaryNews": b1["news"],
        "peerNews": b2["news"],
        "news": b1["news"] + b2["news"],
        "comparison": comparison,
        "sources": merged_sources,
        "liveQuotes": {
            k: v
            for k, v in [(b1["company"]["id"], b1["liveSnapshot"]), (b2["company"]["id"], b2["liveSnapshot"])]
            if v
        },
        "isLive": bool(b1.get("isLive") or b2.get("isLive")),
        "fetchFailed": bool(b1.get("fetchFailed") and b2.get("fetchFailed")),
        "collectionIssues": [c["company"]["id"] for c in (b1, b2) if c.get("fetchFailed") or c.get("collectionIssues")],
        "missingSections": list(dict.fromkeys((b1.get("missingSections") or []) + (b2.get("missingSections") or []))),
    }
