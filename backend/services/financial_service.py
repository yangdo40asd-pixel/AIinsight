"""
Financial Analysis, Fact Calculation & Evidence Planning Service.
- Prioritizes live Naver Finance / DART / KRX market data for all listed stocks.
- Formats monetary figures accurately in `조 원` (large-cap) or `억 원` (mid/small-cap), never `0.0조 원`.
- Handles profit turnaround (`흑자 전환`), deficit narrowing (`적자 축소`), and YoY growth cleanly.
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


def calculate_financial_summary(financials: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not financials:
        return {
            "latestPeriod": "-",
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
        }

    # Prefer latest confirmed period if last item is consensus with 0 value, otherwise take last two periods for YoY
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

    rev_sign = "+" if revenue_growth > 0 else ""
    if op_latest_100m >= 0:
        trend_summary = (
            f"{latest['period']} 기준 매출액 {rev_formatted}(전기 대비 {rev_sign}{revenue_growth}%), "
            f"영업이익 {op_formatted}({op_status_text}, 영업이익률 {latest['operatingMargin']}%)"
        )
    else:
        trend_summary = (
            f"{latest['period']} 기준 매출액 {rev_formatted}(전기 대비 {rev_sign}{revenue_growth}%), "
            f"영업손실 {format_krw_100m(abs(op_latest_100m))}({op_status_text})"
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
        COMPANIES["samsung-elec"],
    )
    live = None
    if not company.get("isVirtual") and (is_real_stock(company["id"]) or is_real_stock(company["name"])):
        live = await fetch_live_market_data(company["id"], company["name"])

    if live and live.get("financials"):
        # Enrich company summary with live corporationSummary and latest highlight if available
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
        "priceHistory": _generate_mock_price_history(company["id"]),
        "news": news,
        "sources": sources,
        "liveSnapshot": live,
        "isLive": False,
    }


def _build_dynamic_comparison(
    bundle1: Dict[str, Any],
    bundle2: Dict[str, Any],
    sum1: Dict[str, Any],
    sum2: Dict[str, Any],
    theme_name: str,
) -> Dict[str, Any]:
    c1, c2 = bundle1["company"], bundle2["company"]
    live1, live2 = bundle1.get("liveSnapshot"), bundle2.get("liveSnapshot")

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
            "metricName": f"최근 매출액 ({sum1['latestPeriod']} / {sum2['latestPeriod']})",
            "comp1Value": sum1["latestRevenueFormatted"],
            "comp2Value": sum2["latestRevenueFormatted"],
            "winner": c1["id"] if sum1.get("latestRevenue100M", 0) >= sum2.get("latestRevenue100M", 0) else c2["id"],
        },
        {
            "metricName": "최근 영업이익 (전기 대비)",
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
            "metricName": "매출 성장률 (YoY)",
            "comp1Value": f"{'+' if sum1['revenueGrowthRate'] > 0 else ''}{sum1['revenueGrowthRate']}%",
            "comp2Value": f"{'+' if sum2['revenueGrowthRate'] > 0 else ''}{sum2['revenueGrowthRate']}%",
            "winner": c1["id"] if sum1["revenueGrowthRate"] >= sum2["revenueGrowthRate"] else c2["id"],
        },
    ])

    scale_winner = c1["name"] if sum1.get("latestRevenue100M", 0) >= sum2.get("latestRevenue100M", 0) else c2["name"]
    margin_winner = c1["name"] if sum1["latestOperatingMargin"] >= sum2["latestOperatingMargin"] else c2["name"]

    return {
        "themeId": c1["themeId"],
        "company1Id": c1["id"],
        "company2Id": c2["id"],
        "company1Name": c1["name"],
        "company2Name": c2["name"],
        "summary": (
            f"{theme_name} 대표 종목인 {c1['name']}와 {c2['name']} 비교 결과, "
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
) -> Dict[str, Any]:
    # 1. General chat, Concept explanation, or Broad theme overview -> Do NOT attach virtual/mock companies
    if intent in ("general", "concept", "broad_theme"):
        theme = next((t for t in THEMES if t["id"] == target_theme_id), None) if target_theme_id else None
        return {
            "theme": theme,
            "companies": [],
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
            if c["themeId"] == theme["id"] and not c.get("isVirtual")
        ]
        live_quotes: Dict[str, Any] = {}
        sources: List[Dict[str, Any]] = []
        all_news: List[Dict[str, Any]] = []

        # Fetch live snapshots for the top 4 real companies in the theme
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

    # 3. Compare two companies
    if intent == "compare":
        id1 = company_ids[0] if len(company_ids) > 0 else "samsung-elec"
        id2 = company_ids[1] if len(company_ids) > 1 else "sk-hynix"
        b1 = await _load_company_bundle(id1)
        b2 = await _load_company_bundle(id2)
        sum1 = calculate_financial_summary(b1["financials"])
        sum2 = calculate_financial_summary(b2["financials"])
        comp_theme = next((t for t in THEMES if t["id"] == b1["company"]["themeId"]), theme)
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
            "news": b1["news"] + b2["news"],
            "comparison": comparison,
            "sources": merged_sources,
            "liveQuotes": {
                k: v
                for k, v in [(b1["company"]["id"], b1["liveSnapshot"]), (b2["company"]["id"], b2["liveSnapshot"])]
                if v
            },
            "isLive": bool(b1.get("isLive") or b2.get("isLive")),
        }

    # 4. Analyze or Evaluate a specific company (default to samsung-elec if empty)
    target_id = company_ids[0] if company_ids else "samsung-elec"
    bundle = await _load_company_bundle(target_id)
    fin_summary = calculate_financial_summary(bundle["financials"])
    comp_theme = next((t for t in THEMES if t["id"] == bundle["company"]["themeId"]), theme)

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
    }
