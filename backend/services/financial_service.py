"""
Financial Analysis, Fact Calculation & Evidence Planning Service.
- Prioritizes live Naver Finance / DART / KRX market data for all listed stocks.
- Formats monetary figures accurately in `조 원` (large-cap) or `억 원` (mid/small-cap), never `0.0조 원`.
- Pre-computes explicit period-to-period transitions (`periodTransitions`) so multi-year growth rates are never mixed up (L04 / Q02).
- Never masks live fetch failures with another company's financials or mock price histories (CT-02).
- Rejects direct peer comparison when accounting periods or consolidation bases (`CFS` vs `OFS`) do not match (CT-03, CT-04).
"""
from __future__ import annotations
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
    fetch_live_market_data,
    format_krw_100m,
    is_real_stock,
)


def _compute_pair_transition(p_from: Dict[str, Any], p_to: Dict[str, Any]) -> Dict[str, Any]:
    unit_from = p_from.get("unit", "조 원")
    unit_to = p_to.get("unit", "조 원")
    rev_from_100m = p_from.get(
        "revenue100M",
        float(p_from.get("revenue", 0.0)) * (10000.0 if unit_from == "조 원" else 1.0),
    )
    op_from_100m = p_from.get(
        "operatingProfit100M",
        float(p_from.get("operatingProfit", 0.0)) * (10000.0 if unit_from == "조 원" else 1.0),
    )
    rev_to_100m = p_to.get(
        "revenue100M",
        float(p_to.get("revenue", 0.0)) * (10000.0 if unit_to == "조 원" else 1.0),
    )
    op_to_100m = p_to.get(
        "operatingProfit100M",
        float(p_to.get("operatingProfit", 0.0)) * (10000.0 if unit_to == "조 원" else 1.0),
    )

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
        op_status = "적자 축소" if abs(op_to_100m) < abs(op_from_100m) else "적자 지속"
    else:
        op_growth = 0.0
        op_status = "-"

    m_from = float(p_from.get("operatingMargin", 0.0))
    m_to = float(p_to.get("operatingMargin", 0.0))
    m_diff_ppt = round(m_to - m_from, 1)
    rev_sign = "+" if rev_growth > 0 else ""
    m_sign = "+" if m_diff_ppt > 0 else ""

    summary_text = (
        f"{p_from['period']} → {p_to['period']}: "
        f"매출액 {rev_from_fmt} → {rev_to_fmt}({rev_sign}{rev_growth}%), "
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
            "opProfitGrowthRate": 0.0,
            "opProfitStatusText": "-",
            "marginChangeBps": 0,
            "unit": "조 원",
            "trendSummary": "데이터 없음",
            "periodTransitions": [],
            "multiYearTransition": None,
        }

    confirmed = [f for f in financials if not str(f.get("period", "")).endswith("(E)")]
    active_list = confirmed if len(confirmed) >= 2 else financials

    latest = active_list[-1]
    prev = active_list[-2] if len(active_list) >= 2 else active_list[0]
    first = active_list[0]

    unit = latest.get("unit", "조 원")
    rev_latest_100m = latest.get("revenue100M", latest.get("revenue", 0.0) * (10000.0 if unit == "조 원" else 1.0))
    op_latest_100m = latest.get("operatingProfit100M", latest.get("operatingProfit", 0.0) * (10000.0 if unit == "조 원" else 1.0))
    rev_prev_100m = prev.get("revenue100M", prev.get("revenue", 0.0) * (10000.0 if unit == "조 원" else 1.0))
    op_prev_100m = prev.get("operatingProfit100M", prev.get("operatingProfit", 0.0) * (10000.0 if unit == "조 원" else 1.0))

    rev_formatted = latest.get("revenueFormatted") or format_krw_100m(rev_latest_100m)
    op_formatted = latest.get("operatingProfitFormatted") or format_krw_100m(op_latest_100m)

    revenue_growth = (
        round(((rev_latest_100m - rev_prev_100m) / abs(rev_prev_100m)) * 1000) / 10
        if rev_prev_100m != 0
        else 0.0
    )

    op_growth = 0.0
    if op_prev_100m > 0 and op_latest_100m > 0:
        op_growth = round(((op_latest_100m - op_prev_100m) / abs(op_prev_100m)) * 1000) / 10
        op_status_text = f"{'+' if op_growth >= 0 else ''}{op_growth}%"
    elif op_prev_100m < 0 and op_latest_100m > 0:
        op_status_text = "흑자 전환"
    elif op_prev_100m > 0 and op_latest_100m < 0:
        op_status_text = "적자 전환"
    elif op_prev_100m < 0 and op_latest_100m < 0:
        op_status_text = "적자 축소" if abs(op_latest_100m) < abs(op_prev_100m) else "적자 지속"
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
    if op_latest_100m >= 0:
        trend_summary = (
            f"{latest['period']} 기준 매출액 {rev_formatted}({prev['period']} 대비 {rev_sign}{revenue_growth}%), "
            f"영업이익 {op_formatted}({prev['period']} 대비 {op_status_text}, 영업이익률 {latest['operatingMargin']}%)"
        )
    else:
        trend_summary = (
            f"{latest['period']} 기준 매출액 {rev_formatted}({prev['period']} 대비 {rev_sign}{revenue_growth}%), "
            f"영업손실 {format_krw_100m(abs(op_latest_100m))}({prev['period']} 대비 {op_status_text})"
        )

    return {
        "latestPeriod": latest["period"],
        "prevPeriod": prev["period"],
        "firstPeriod": first["period"],
        "latestRevenue": latest["revenue"],
        "latestOperatingProfit": latest["operatingProfit"],
        "latestRevenue100M": rev_latest_100m,
        "latestOperatingProfit100M": op_latest_100m,
        "latestRevenueFormatted": rev_formatted,
        "latestOperatingProfitFormatted": op_formatted,
        "latestOperatingMargin": latest["operatingMargin"],
        "revenueGrowthRate": revenue_growth,
        "opProfitGrowthRate": op_growth,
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


async def _load_company_bundle(company_id: str) -> Dict[str, Any]:
    company = COMPANIES.get(company_id) or next(
        (c for c in COMPANIES_LIST if c["id"] == company_id),
        None,
    )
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
    if not company.get("isVirtual") and (is_real_stock(company["id"]) or is_real_stock(company["name"])):
        live = await fetch_live_market_data(company["id"], company["name"])

    if live and live.get("financials"):
        enriched_comp = dict(company)
        if live.get("corporationSummary") and company["id"].startswith("krx-"):
            enriched_comp["summary"] = live["corporationSummary"]
            enriched_comp["SelectReason"] = f"{live['companyName']}({live['ticker']}) — {live['corporationSummary'][:60]}..."
        latest_f = live["financials"][-1]
        enriched_comp["financialHighlight"] = (
            f"현재가 {live['currentPrice']}원 ({live['changeRate']}) · "
            f"{latest_f['period']} 매출 {latest_f['revenueFormatted']}, 영업이익 {latest_f['operatingProfitFormatted']}"
        )
        return {
            "company": enriched_comp,
            "financials": live["financials"],
            "annualFinancials": live.get("annualFinancials") or live["financials"],
            "quarterlyFinancials": live.get("quarterlyFinancials") or [],
            "priceHistory": live.get("priceHistory") or [],
            "news": live.get("news") or [],
            "sources": live.get("sources") or [],
            "liveSnapshot": live,
            "isLive": True,
            "fetchFailed": False,
        }

    # CT-02: Never substitute another company's financials or generate mock prices when a real company has no fixture data
    fin = get_normalized_financials(company["id"])
    if not fin and not company.get("isVirtual"):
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
        }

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
    confirmed = [f for f in financials if not str(f.get("period", "")).endswith("(E)")]
    active = confirmed if confirmed else financials
    return active[-1] if active else None


def _build_dynamic_comparison(
    bundle1: Dict[str, Any],
    bundle2: Dict[str, Any],
    sum1: Dict[str, Any],
    sum2: Dict[str, Any],
    theme_name: str,
) -> Dict[str, Any]:
    c1, c2 = bundle1["company"], bundle2["company"]
    live1, live2 = bundle1.get("liveSnapshot"), bundle2.get("liveSnapshot")

    f1_latest = _get_latest_confirmed_row(bundle1.get("financials") or [])
    f2_latest = _get_latest_confirmed_row(bundle2.get("financials") or [])

    # CT-03 & CT-04: Validate period & accounting basis compatibility before judging winners
    if not f1_latest or not f2_latest:
        return {
            "themeId": c1.get("themeId"),
            "company1Id": c1["id"],
            "company2Id": c2["id"],
            "company1Name": c1["name"],
            "company2Name": c2["name"],
            "comparable": False,
            "status": "incompatible",
            "mismatchReason": "비교 대상 재무 데이터 누락",
            "summary": f"{c1['name']} 또는 {c2['name']}의 결산 재무 데이터를 확인할 수 없어 직접 비교 판정을 보류합니다.",
            "metrics": [],
            "sourceIds": [s["sourceId"] for s in (bundle1.get("sources", []) + bundle2.get("sources", []))],
        }

    period1 = str(f1_latest.get("period", "")).replace("(E)", "").strip()
    period2 = str(f2_latest.get("period", "")).replace("(E)", "").strip()
    basis1 = str(f1_latest.get("basis", "CFS")).upper().strip()
    basis2 = str(f2_latest.get("basis", "CFS")).upper().strip()

    mismatch_reasons: List[str] = []
    if period1 != period2:
        mismatch_reasons.append(f"결산 기준 기간 불일치({c1['name']} {period1} vs {c2['name']} {period2})")
    if basis1 != basis2:
        basis_label = {"CFS": "연결(CFS)", "OFS": "별도(OFS)"}
        b1_str = basis_label.get(basis1, basis1)
        b2_str = basis_label.get(basis2, basis2)
        mismatch_reasons.append(f"회계 기준 불일치({c1['name']} {b1_str} vs {c2['name']} {b2_str})")

    if mismatch_reasons:
        reason_str = ", ".join(mismatch_reasons)
        return {
            "themeId": c1.get("themeId"),
            "company1Id": c1["id"],
            "company2Id": c2["id"],
            "company1Name": c1["name"],
            "company2Name": c2["name"],
            "comparable": False,
            "status": "incompatible",
            "mismatchReason": reason_str,
            "summary": (
                f"{c1['name']}와 {c2['name']}는 {reason_str}로 인해 동일 기준상의 직접 우열 비교가 부적합합니다. "
                f"동일 결산 기간 및 회계 기준(연결/별도) 충족 시에만 직접 비교 판정을 수행합니다."
            ),
            "metrics": [],
            "sourceIds": [s["sourceId"] for s in (bundle1.get("sources", []) + bundle2.get("sources", []))],
        }

    metrics: List[Dict[str, str]] = []
    if live1 and live2:
        metrics.append({
            "metricName": "현재 주가 (등락률)",
            "comp1Value": f"{live1['currentPrice']}원 ({live1['changeRate']})",
            "comp2Value": f"{live2['currentPrice']}원 ({live2['changeRate']})",
            "winner": c1["id"],
        })
        metrics.append({
            "metricName": "시가총액 · 외국인 지분율",
            "comp1Value": f"{live1['marketCap']} (외인 {live1['foreignRate']})",
            "comp2Value": f"{live2['marketCap']} (외인 {live2['foreignRate']})",
            "winner": c1["id"],
        })
        metrics.append({
            "metricName": "밸류에이션 (PER / PBR / ROE)",
            "comp1Value": f"PER {live1['per']} / PBR {live1['pbr']} / ROE {live1['roe']}",
            "comp2Value": f"PER {live2['per']} / PBR {live2['pbr']} / ROE {live2['roe']}",
            "winner": c1["id"],
        })

    metrics.extend([
        {
            "metricName": f"최근 매출액 ({sum1['latestPeriod']} 기준)",
            "comp1Value": sum1["latestRevenueFormatted"],
            "comp2Value": sum2["latestRevenueFormatted"],
            "winner": c1["id"] if sum1.get("latestRevenue100M", 0) >= sum2.get("latestRevenue100M", 0) else c2["id"],
        },
        {
            "metricName": f"최근 영업이익 ({sum1.get('prevPeriod', '전기')} 대비)",
            "comp1Value": f"{sum1['latestOperatingProfitFormatted']} ({sum1['opProfitStatusText']})",
            "comp2Value": f"{sum2['latestOperatingProfitFormatted']} ({sum2['opProfitStatusText']})",
            "winner": c1["id"] if sum1.get("latestOperatingProfit100M", 0) >= sum2.get("latestOperatingProfit100M", 0) else c2["id"],
        },
        {
            "metricName": "영업이익률 (수익성)",
            "comp1Value": f"{sum1['latestOperatingMargin']}%",
            "comp2Value": f"{sum2['latestOperatingMargin']}%",
            "winner": c1["id"] if sum1["latestOperatingMargin"] >= sum2["latestOperatingMargin"] else c2["id"],
        },
        {
            "metricName": f"매출 성장률 ({sum1.get('prevPeriod', '전기')} → {sum1['latestPeriod']})",
            "comp1Value": f"{'+' if sum1['revenueGrowthRate'] > 0 else ''}{sum1['revenueGrowthRate']}%",
            "comp2Value": f"{'+' if sum2['revenueGrowthRate'] > 0 else ''}{sum2['revenueGrowthRate']}%",
            "winner": c1["id"] if sum1["revenueGrowthRate"] >= sum2["revenueGrowthRate"] else c2["id"],
        },
    ])

    scale_winner = c1["name"] if sum1.get("latestRevenue100M", 0) >= sum2.get("latestRevenue100M", 0) else c2["name"]
    margin_winner = c1["name"] if sum1["latestOperatingMargin"] >= sum2["latestOperatingMargin"] else c2["name"]

    return {
        "themeId": c1.get("themeId"),
        "company1Id": c1["id"],
        "company2Id": c2["id"],
        "company1Name": c1["name"],
        "company2Name": c2["name"],
        "comparable": True,
        "status": "ok",
        "summary": (
            f"{theme_name} 대표 종목인 {c1['name']}와 {c2['name']}의 {sum1['latestPeriod']} 동일 결산 기준 비교 결과, "
            f"매출 외형 규모에서는 {scale_winner}({sum1['latestRevenueFormatted'] if scale_winner == c1['name'] else sum2['latestRevenueFormatted']})가 앞서며, "
            f"영업이익률(수익성) 측면에서는 {margin_winner}({sum1['latestOperatingMargin'] if margin_winner == c1['name'] else sum2['latestOperatingMargin']}%)가 우위를 보이고 있습니다."
        ),
        "metrics": metrics,
        "sourceIds": [s["sourceId"] for s in (bundle1["sources"] + bundle2["sources"])],
    }


async def plan_evidence(
    intent: str,
    target_theme_id: Optional[str] = None,
    target_company_ids: Optional[List[str]] = None,
    candidate_company_ids: Optional[List[str]] = None,
) -> Dict[str, Any]:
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

    # 2. Theme Exploration -> Show ONLY Real KRX Listed Companies with Live Market Snapshots
    if intent == "explore":
        real_theme_companies = [
            dict(c) for c in COMPANIES_LIST
            if c.get("themeId") == theme["id"] and not c.get("isVirtual")
        ]
        live_quotes: Dict[str, Any] = {}
        sources: List[Dict[str, Any]] = []
        all_news: List[Dict[str, Any]] = []

        for rc in real_theme_companies[:4]:
            live = await fetch_live_market_data(rc["id"], rc["name"])
            if live:
                live_quotes[rc["id"]] = live
                if live.get("financials"):
                    lf = live["financials"][-1]
                    rc["financialHighlight"] = (
                        f"현재가 {live['currentPrice']}원 ({live['changeRate']}) · "
                        f"시총 {live['marketCap']} · {lf['period']} 매출 {lf['revenueFormatted']}"
                    )
                if live.get("sources"):
                    sources.extend(live["sources"][:1])
                if live.get("news"):
                    all_news.extend(live["news"][:2])

        lead_bundle = await _load_company_bundle(real_theme_companies[0]["id"]) if real_theme_companies else None
        return {
            "theme": theme,
            "companies": real_theme_companies,
            "financials": lead_bundle["financials"] if lead_bundle else [],
            "annualFinancials": lead_bundle["annualFinancials"] if lead_bundle else [],
            "quarterlyFinancials": lead_bundle["quarterlyFinancials"] if lead_bundle else [],
            "priceHistory": lead_bundle["priceHistory"] if lead_bundle else [],
            "financialSummary": calculate_financial_summary(lead_bundle["financials"]) if lead_bundle else None,
            "news": all_news,
            "sources": sources,
            "liveQuotes": live_quotes,
            "isLive": True,
        }

    # 3. Compare two companies (or summary of 2 compared companies)
    if intent == "compare" or (intent == "summary" and len(company_ids) >= 2):
        id1 = company_ids[0] if len(company_ids) > 0 else "samsung-elec"
        id2 = company_ids[1] if len(company_ids) > 1 else "sk-hynix"
        b1 = await _load_company_bundle(id1)
        b2 = await _load_company_bundle(id2)
        sum1 = calculate_financial_summary(b1["financials"])
        sum2 = calculate_financial_summary(b2["financials"])
        comp_theme = next((t for t in THEMES if t["id"] == b1["company"].get("themeId")), theme)
        comparison = _build_dynamic_comparison(b1, b2, sum1, sum2, comp_theme["name"])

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
            "fetchFailed": bool(b1.get("fetchFailed") or b2.get("fetchFailed")),
        }

    # 4. Analyze, Evaluate, or Summarize a specific company
    target_id = company_ids[0] if company_ids else "samsung-elec"
    bundle = await _load_company_bundle(target_id)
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
    }


async def analyze_company_financials(company_id: str) -> Dict[str, Any]:
    bundle = await _load_company_bundle(company_id)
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
    }
