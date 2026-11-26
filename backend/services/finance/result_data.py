"""Read snapshot fields without substituting a different reporting period, and normalize chart/export data."""
from __future__ import annotations
from math import isfinite
from typing import Any, Dict, List, Optional
import re
from urllib.parse import urlsplit


def source_type_label(value: Any) -> str:
    return {
        "financial_statement": "재무·시세 자료",
        "market_quote": "시세·지표 자료",
        "news": "언론사 보도",
        "app_catalog": "공개 앱 등록정보",
        "official": "공식 공시·자료",
        "attachment": "사용자 첨부 문서",
        "report": "리서치 리포트",
    }.get(str(value or "").strip().lower(), "참고 자료")


def source_http_url(value: Any) -> str | None:
    """Return a usable web link for a stored source, leaving other values as text."""
    if not isinstance(value, str) or not value.strip():
        return None
    url = value.strip()
    try:
        parsed = urlsplit(url)
        if parsed.scheme in {"http", "https"} and parsed.hostname and not parsed.username and not parsed.password:
            return url
    except ValueError:
        return None
    return None


def numeric_value(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(str(value).strip().replace(",", "").replace("−", "-"))
    except ValueError:
        return None
    return number if isfinite(number) else None


def percent_value(value: Any) -> float | None:
    return numeric_value(str(value).strip().removesuffix("%")) if value is not None else None


def annual_financial_rows(snapshot: dict[str, Any], legacy_key: str = 'financials') -> list[dict[str, Any]]:
    # An explicit empty annual array means annual data was not collected.
    rows = snapshot.get('annualFinancials') if 'annualFinancials' in snapshot else snapshot.get(legacy_key)
    return [row for row in rows or []
            if str(row.get('periodType', '')).lower() not in {'quarter', 'quarterly', '분기'}
            and not re.search(r'Q[1-4]|[1-4]Q|분기', str(row.get('period', '')), re.I)]


def is_forecast_row(row: dict[str, Any]) -> bool:
    """Return True if a financial row represents a consensus estimate / forecast (E)."""
    if not isinstance(row, dict):
        return False
    if row.get('isConsensus') in (True, 'Y', 'y', 'true', '1', 1):
        return True
    kind = str(row.get('kind') or '').strip().lower()
    if kind in {'consensus', 'forecast', 'estimate', 'estimated', '추정', '예상'}:
        return True
    period = str(row.get('period') or '')
    return bool(re.search(r'\(E\)|예상|추정|컨센서스', period, re.IGNORECASE))


_PRICE_PERIOD_COUNTS = {"1M": 22, "3M": 65, "1Y": 250}


def select_price_history(history: list[dict[str, Any]], period: str) -> list[dict[str, Any]]:
    count = _PRICE_PERIOD_COUNTS.get(period)
    return history[-count:] if count else history


def requested_price_history_period(message: str) -> str | None:
    if not re.search(r"주가|시세|주식.*차트", message):
        return None
    periods = (
        (r"1\s*년|12\s*개월|일\s*년", "1Y"),
        (r"3\s*개월|세\s*달", "3M"),
        (r"1\s*개월|한\s*달", "1M"),
        (r"전체\s*(?:기간|차트|주가|시세)", "ALL"),
    )
    return next((period for pattern, period in periods if re.search(pattern, message)), None)


def format_financial_period_label(row: dict[str, Any]) -> str:
    """Format period label so forecast rows explicitly show '(E) 예상'."""
    raw = str(row.get('period') or '-').strip()
    if not is_forecast_row(row):
        return raw
    base = re.sub(r'\s*\(E\)\s*(?:예상|추정)?|\s*(?:예상|추정)$', '', raw, flags=re.IGNORECASE).strip()
    return f"{base}(E) 예상"


def _to_100m(row: dict[str, Any], field: str) -> Optional[float]:
    raw_100m = numeric_value(row.get(f"{field}100M"))
    if raw_100m is not None:
        return raw_100m
    num = numeric_value(row.get(field))
    if num is None:
        return None
    unit = str(row.get('unit') or '조 원').strip()
    scale_map = {
        '조 원': 10000.0,
        '조원': 10000.0,
        '억 원': 1.0,
        '억원': 1.0,
        '백만 원': 0.01,
        '백만원': 0.01,
        '원': 1e-8,
    }
    return num * scale_map.get(unit, 1.0)


def normalize_financial_rows_unit(
    rows: list[dict[str, Any]],
    preferred_unit: Optional[str] = None,
) -> tuple[list[dict[str, Any]], str]:
    """Normalize all financial rows to a single consistent monetary unit ('조 원' or '억 원')."""
    if not rows:
        return [], preferred_unit or '조 원'

    rev_100m_values = [abs(v) for r in rows if (v := _to_100m(r, 'revenue')) is not None]
    if preferred_unit in {'조 원', '억 원'}:
        target_unit = preferred_unit
    elif rev_100m_values and max(rev_100m_values) >= 10000.0:
        target_unit = '조 원'
    elif rev_100m_values and max(rev_100m_values) > 0:
        target_unit = '억 원'
    else:
        first_unit = str(rows[0].get('unit') or '조 원').strip()
        target_unit = '억 원' if first_unit in {'억 원', '억원'} else '조 원'

    divisor = 10000.0 if target_unit == '조 원' else 1.0
    normalized: list[dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        rev_100m = _to_100m(r, 'revenue')
        op_100m = _to_100m(r, 'operatingProfit')
        net_100m = _to_100m(r, 'netIncome')

        rev_norm = round(rev_100m / divisor, 2) if rev_100m is not None else None
        op_norm = round(op_100m / divisor, 2) if op_100m is not None else None
        net_norm = round(net_100m / divisor, 2) if net_100m is not None else None

        item['normalizedUnit'] = target_unit
        item['normalizedRevenue'] = rev_norm
        item['normalizedOperatingProfit'] = op_norm
        item['normalizedNetIncome'] = net_norm
        item['isForecast'] = is_forecast_row(r)
        item['displayPeriod'] = format_financial_period_label(r)
        normalized.append(item)

    return normalized, target_unit


def select_chart_financial_rows(
    rows: list[dict[str, Any]],
    count: int = 4,
    include_forecast: bool = False,
) -> list[dict[str, Any]]:
    """Select financial rows for chart/table display; defaults to confirmed rows when available."""
    eligible = rows if include_forecast else [row for row in rows if not is_forecast_row(row)]
    return eligible[-count:]


def build_financial_chart_options(
    rows: list[dict[str, Any]],
    unit_label: Optional[str] = None,
) -> dict[str, Any]:
    """Build ECharts configuration separating confirmed actuals from (E) forecasts with interval=0."""
    norm_rows, resolved_unit = normalize_financial_rows_unit(rows, preferred_unit=unit_label)
    periods = [r['displayPeriod'] for r in norm_rows]
    has_forecast = any(r['isForecast'] for r in norm_rows)
    has_confirmed = any(not r['isForecast'] for r in norm_rows)

    series: list[dict[str, Any]] = []
    legend_names: list[str] = []

    if has_confirmed and has_forecast:
        rev_actual = [r['normalizedRevenue'] if not r['isForecast'] else None for r in norm_rows]
        op_actual = [r['normalizedOperatingProfit'] if not r['isForecast'] else None for r in norm_rows]
        rev_est = [r['normalizedRevenue'] if r['isForecast'] else None for r in norm_rows]
        op_est = [r['normalizedOperatingProfit'] if r['isForecast'] else None for r in norm_rows]

        legend_names = [
            f"매출액 확정({resolved_unit})",
            f"영업이익 확정({resolved_unit})",
            f"매출액 추정(E)({resolved_unit})",
            f"영업이익 추정(E)({resolved_unit})",
        ]
        series = [
            {
                "name": legend_names[0],
                "type": "bar",
                "data": rev_actual,
                "barMaxWidth": 30,
                "itemStyle": {"color": "#008e96", "borderRadius": [6, 6, 0, 0]},
                "label": {"show": True, "position": "top", "color": "#0f766e", "fontWeight": "bold", "fontSize": 10},
            },
            {
                "name": legend_names[1],
                "type": "bar",
                "data": op_actual,
                "barMaxWidth": 30,
                "itemStyle": {"color": "#1e293b", "borderRadius": [6, 6, 0, 0]},
                "label": {"show": True, "position": "top", "color": "#0f172a", "fontWeight": "bold", "fontSize": 10},
                "markLine": {
                    "silent": True,
                    "symbol": "none",
                    "lineStyle": {"color": "#64748b", "type": "solid", "width": 1},
                    "data": [{"yAxis": 0}],
                },
            },
            {
                "name": legend_names[2],
                "type": "bar",
                "data": rev_est,
                "barMaxWidth": 30,
                "itemStyle": {
                    "color": "rgba(20, 184, 166, 0.28)",
                    "borderColor": "#0f766e",
                    "borderWidth": 2,
                    "borderType": "dashed",
                    "borderRadius": [6, 6, 0, 0],
                },
                "label": {"show": True, "position": "top", "color": "#0f766e", "fontWeight": "bold", "fontSize": 10},
            },
            {
                "name": legend_names[3],
                "type": "bar",
                "data": op_est,
                "barMaxWidth": 30,
                "itemStyle": {
                    "color": "rgba(100, 116, 139, 0.28)",
                    "borderColor": "#334155",
                    "borderWidth": 2,
                    "borderType": "dashed",
                    "borderRadius": [6, 6, 0, 0],
                },
                "label": {"show": True, "position": "top", "color": "#334155", "fontWeight": "bold", "fontSize": 10},
            },
        ]
    else:
        rev_name = f"매출액 추정(E)({resolved_unit})" if has_forecast else f"매출액({resolved_unit})"
        op_name = f"영업이익 추정(E)({resolved_unit})" if has_forecast else f"영업이익({resolved_unit})"
        legend_names = [rev_name, op_name]
        revenues = [r['normalizedRevenue'] for r in norm_rows]
        op_profits = [r['normalizedOperatingProfit'] for r in norm_rows]
        series = [
            {
                "name": rev_name,
                "type": "bar",
                "data": revenues,
                "barMaxWidth": 34,
                "itemStyle": (
                    {
                        "color": "rgba(20, 184, 166, 0.28)",
                        "borderColor": "#0f766e",
                        "borderWidth": 2,
                        "borderType": "dashed",
                        "borderRadius": [6, 6, 0, 0],
                    }
                    if has_forecast
                    else {"color": "#008e96", "borderRadius": [6, 6, 0, 0]}
                ),
                "label": {"show": True, "position": "top", "color": "#0f766e", "fontWeight": "bold", "fontSize": 10},
            },
            {
                "name": op_name,
                "type": "bar",
                "data": op_profits,
                "barMaxWidth": 34,
                "itemStyle": (
                    {
                        "color": "rgba(100, 116, 139, 0.28)",
                        "borderColor": "#334155",
                        "borderWidth": 2,
                        "borderType": "dashed",
                        "borderRadius": [6, 6, 0, 0],
                    }
                    if has_forecast
                    else {"color": "#1e293b", "borderRadius": [6, 6, 0, 0]}
                ),
                "label": {"show": True, "position": "top", "color": "#0f172a", "fontWeight": "bold", "fontSize": 10},
                "markLine": {
                    "silent": True,
                    "symbol": "none",
                    "lineStyle": {"color": "#64748b", "type": "solid", "width": 1},
                    "data": [{"yAxis": 0}],
                },
            },
        ]

    return {
        "unitLabel": resolved_unit,
        "normalizedRows": norm_rows,
        "hasForecast": has_forecast,
        "echartOptions": {
            "tooltip": {
                "trigger": "axis",
                "axisPointer": {"type": "shadow"},
                "backgroundColor": "#0f172a",
                "borderColor": "#334155",
                "textStyle": {"color": "#f8fafc", "fontSize": 12},
            },
            "legend": {
                "data": legend_names,
                "bottom": 0,
                "textStyle": {"color": "#334155", "fontSize": 11, "fontWeight": "bold"},
            },
            "grid": {"left": "12%", "right": "6%", "top": "14%", "bottom": "20%"},
            "xAxis": {
                "type": "category",
                "data": periods,
                "axisLabel": {
                    "color": "#1e293b",
                    "fontWeight": "bold",
                    "fontSize": 11,
                    "interval": 0,
                    "hideOverlap": False,
                },
            },
            "yAxis": {
                "type": "value",
                "name": f"단위: {resolved_unit}",
                "nameTextStyle": {"color": "#64748b", "fontSize": 10},
                "axisLabel": {"color": "#475569", "fontSize": 10},
                "splitLine": {"lineStyle": {"color": "#cbd5e1", "type": "dashed"}},
            },
            "series": series,
            # In a narrow canvas four legend entries need their own area;
            # period labels must never be covered by a wrapped legend.
            "media": [{
                "query": {"maxWidth": 420},
                "option": {
                    "legend": {"orient": "vertical", "left": "center", "bottom": 0, "itemGap": 6},
                    "grid": {"left": "16%", "right": "6%", "top": "12%", "bottom": 150},
                    "xAxis": {"axisLabel": {"rotate": 25, "fontSize": 10, "interval": 0, "hideOverlap": False}},
                },
            }],
        },
    }


def resolve_company_view(
    result: dict[str, Any],
    company_id: Optional[str] = None,
    company_idx: Optional[int] = None,
) -> dict[str, Any]:
    """Resolve a specific company's data from a saved result snapshot without mutating it."""
    companies = result.get("companies") or []
    idx = 0

    if company_id is not None and str(company_id).strip():
        wanted = str(company_id).strip()
        matched_idx = next(
            (
                i
                for i, c in enumerate(companies)
                if str(c.get("id") or "").strip() == wanted
                or (c.get("ticker") and str(c.get("ticker")).strip() == wanted)
            ),
            None,
        )
        if matched_idx is None:
            raise ValueError(f"요청하신 종목({wanted})은 해당 분석 결과(resultId)에 포함되어 있지 않습니다.")
        idx = matched_idx
    elif company_idx is not None:
        idx = company_idx if 0 <= company_idx < len(companies) else 0

    target_comp = companies[idx] if companies else {"id": "-", "name": "분석 대상", "SelectReason": ""}
    comp_id = target_comp.get("id", "")
    live_quotes = result.get("liveQuotes") or {}
    quote = live_quotes.get(comp_id) if comp_id else None

    if idx == 1:
        peer_snapshot = (
            quote
            if (quote and ("annualFinancials" in quote or ("financials" in quote and not result.get("peerFinancials"))))
            else {"financials": result.get("peerFinancials", [])}
        )
        fin_annual = annual_financial_rows(peer_snapshot)
        fin_quarter = (
            quote.get("quarterlyFinancials")
            if (quote and quote.get("quarterlyFinancials"))
            else (result.get("peerQuarterlyFinancials") or [])
        )
        price_hist = result.get("peerPriceHistory") or (quote.get("priceHistory") if quote else []) or []
        comp_news = result.get("peerNews") or (quote.get("news") if quote else []) or []
    elif idx >= 2:
        selected = quote or {}
        fin_annual = annual_financial_rows(selected)
        fin_quarter = selected.get("quarterlyFinancials") or []
        price_hist = selected.get("priceHistory") or []
        comp_news = selected.get("news") or []
    else:
        fin_annual = annual_financial_rows(result)
        fin_quarter = result.get("quarterlyFinancials") or (quote.get("quarterlyFinancials") if quote else []) or []
        price_hist = result.get("priceHistory") or (quote.get("priceHistory") if quote else []) or []
        comp_news = (
            (result.get("primaryNews") or (quote or {}).get("news") or [])
            if len(companies) > 1
            else (result.get("news") or [])
        )

    all_sources = [source for source in result.get("sources") or [] if isinstance(source, dict)]
    own_sources = [source for source in (quote or {}).get("sources") or [] if isinstance(source, dict)]
    if len(companies) > 1 and comp_id and comp_id != "-":
        comp_name = str(target_comp.get("name") or "").strip()
        comp_ticker = str(target_comp.get("ticker") or (quote or {}).get("ticker") or "").strip()
        financial_rows = [row for row in fin_annual + fin_quarter if isinstance(row, dict)]
        references = comp_news + financial_rows + own_sources + [
            row["basisEvidence"] for row in financial_rows if isinstance(row.get("basisEvidence"), dict)
        ]
        reference_ids = {item["sourceId"] for item in references if isinstance(item, dict) and item.get("sourceId")}
        # Older snapshots sometimes encoded the company in the link ID only.
        legacy_tokens = [identity for identity in (str(comp_id), comp_ticker) if identity]

        def belongs_to_company(source: dict[str, Any]) -> bool:
            if owner_id := source.get("companyId"):
                return owner_id == comp_id
            if owner_name := source.get("companyName"):
                return owner_name == comp_name
            source_id = str(source.get("sourceId") or "")
            return source_id in reference_ids or source in own_sources or any(
                re.search(rf"(?<!\w){re.escape(identity)}(?!\w)", source_id) for identity in legacy_tokens
            )

        all_sources = [source for source in all_sources if belongs_to_company(source)]
        own_sources = [source for source in own_sources if belongs_to_company(source)]
    comp_sources = all_sources.copy()
    seen_sids = {source.get("sourceId") for source in all_sources if source.get("sourceId")}
    for source in own_sources:
        source_id = source.get("sourceId")
        if (source_id and source_id not in seen_sids) or (not source_id and source not in comp_sources):
            comp_sources.append(source)
            seen_sids.add(source_id)

    return {
        "company": target_comp,
        "companyIndex": idx,
        "quote": quote,
        "annualFinancials": fin_annual,
        "quarterlyFinancials": fin_quarter,
        "priceHistory": price_hist,
        "news": comp_news,
        "sources": comp_sources,
    }


