"""
Financial Analysis, Fact Calculation & Evidence Planning Service.
Ports `server/evidence/factCalculator.ts` and `server/evidence/evidencePlanner.ts` to Python.
"""
from __future__ import annotations
from datetime import datetime
from typing import Any, Dict, List, Optional
from backend.adapters.catalog import (
    THEMES,
    COMPANIES_LIST as COMPANIES,
    get_normalized_financials,
    get_normalized_news,
    get_normalized_source,
)
from backend.adapters.market_client import fetch_live_market_data, get_ticker_for_company


def calculate_financial_summary(financials: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not financials:
        return {
            "latestPeriod": "-",
            "latestRevenue": 0.0,
            "latestOperatingProfit": 0.0,
            "latestOperatingMargin": 0.0,
            "revenueGrowthRate": 0.0,
            "opProfitGrowthRate": 0.0,
            "marginChangeBps": 0,
            "trendSummary": "데이터 없음",
        }

    latest = financials[-1]
    first = financials[0]

    revenue_growth = (
        round(((latest["revenue"] - first["revenue"]) / abs(first["revenue"])) * 1000) / 10
        if first.get("revenue", 0) != 0
        else 0.0
    )
    op_growth = (
        round(((latest["operatingProfit"] - first["operatingProfit"]) / abs(first["operatingProfit"])) * 1000) / 10
        if first.get("operatingProfit", 0) != 0
        else 0.0
    )
    margin_change_bps = round((latest["operatingMargin"] - first["operatingMargin"]) * 100)

    is_growing = revenue_growth > 0 and op_growth > 0
    is_profitable = latest["operatingProfit"] > 0

    if is_growing and is_profitable:
        trend_summary = (
            f"{first['period']} 대비 {latest['period']} 매출 +{revenue_growth}%, "
            f"영업이익 +{op_growth}% 동반 성장 (영업이익률 {latest['operatingMargin']}%)"
        )
    elif is_profitable:
        trend_summary = (
            f"{latest['period']} 기준 매출 {latest['revenue']}조 원, "
            f"영업이익 {latest['operatingProfit']}조 원 (영업이익률 {latest['operatingMargin']}%)"
        )
    else:
        trend_summary = (
            f"{latest['period']} 기준 매출 {latest['revenue']}조 원, "
            f"영업손실 {abs(latest['operatingProfit'])}조 원 기록"
        )

    return {
        "latestPeriod": latest["period"],
        "latestRevenue": latest["revenue"],
        "latestOperatingProfit": latest["operatingProfit"],
        "latestOperatingMargin": latest["operatingMargin"],
        "revenueGrowthRate": revenue_growth,
        "opProfitGrowthRate": op_growth,
        "marginChangeBps": margin_change_bps,
        "trendSummary": trend_summary,
    }


def _generate_mock_price_history(company_id: str) -> List[Dict[str, Any]]:
    base_map: Dict[str, int] = {
        "hanbit-semi": 84500,
        "saerom-equip": 62300,
        "jungwoo-sub": 148000,
        "saerom-memo": 91200,
    }
    base = base_map.get(company_id, 95000)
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
    company = next((c for c in COMPANIES if c["id"] == company_id), COMPANIES[0])
    live = await fetch_live_market_data(company["id"])

    if live and live.get("financials"):
        return {
            "company": company,
            "financials": live["financials"],
            "annualFinancials": live.get("annualFinancials") or live["financials"],
            "quarterlyFinancials": live.get("quarterlyFinancials") or [],
            "priceHistory": live.get("priceHistory") or [],
            "news": live.get("news") or [],
            "sources": live.get("sources") or [],
            "liveSnapshot": live,
        }

    fin = get_normalized_financials(company["id"])
    news = get_normalized_news(company["id"])
    src_ids = list(company.get("sourceIds") or [])
    for n in news:
        if n.get("sourceId") and n["sourceId"] not in src_ids:
            src_ids.append(n["sourceId"])
    sources = [get_normalized_source(sid) for sid in src_ids]

    return {
        "company": company,
        "financials": fin,
        "annualFinancials": fin,
        "quarterlyFinancials": [],
        "priceHistory": _generate_mock_price_history(company["id"]),
        "news": news,
        "sources": sources,
        "liveSnapshot": live,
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

    metrics: List[Dict[str, str]] = [
        {
            "metricName": f"최근 매출액 ({sum1['latestPeriod']} / {sum2['latestPeriod']})",
            "comp1Value": f"{sum1['latestRevenue']}조 원",
            "comp2Value": f"{sum2['latestRevenue']}조 원",
            "winner": c1["id"] if sum1["latestRevenue"] >= sum2["latestRevenue"] else c2["id"],
        },
        {
            "metricName": "최근 영업이익",
            "comp1Value": f"{sum1['latestOperatingProfit']}조 원",
            "comp2Value": f"{sum2['latestOperatingProfit']}조 원",
            "winner": c1["id"] if sum1["latestOperatingProfit"] >= sum2["latestOperatingProfit"] else c2["id"],
        },
        {
            "metricName": "영업이익률 (수익성)",
            "comp1Value": f"{sum1['latestOperatingMargin']}%",
            "comp2Value": f"{sum2['latestOperatingMargin']}%",
            "winner": c1["id"] if sum1["latestOperatingMargin"] >= sum2["latestOperatingMargin"] else c2["id"],
        },
        {
            "metricName": "기간 매출 성장률",
            "comp1Value": f"{'+' if sum1['revenueGrowthRate'] > 0 else ''}{sum1['revenueGrowthRate']}%",
            "comp2Value": f"{'+' if sum2['revenueGrowthRate'] > 0 else ''}{sum2['revenueGrowthRate']}%",
            "winner": c1["id"] if sum1["revenueGrowthRate"] >= sum2["revenueGrowthRate"] else c2["id"],
        },
    ]

    if live1 and live2:
        metrics.append({
            "metricName": "현재 주가 (등락률)",
            "comp1Value": f"{live1['currentPrice']}원 ({live1['changeRate']})",
            "comp2Value": f"{live2['currentPrice']}원 ({live2['changeRate']})",
            "winner": c1["id"],
        })
        metrics.append({
            "metricName": "시가총액 / PER / PBR",
            "comp1Value": f"{live1['marketCap']} / PER {live1['per']} / PBR {live1['pbr']}",
            "comp2Value": f"{live2['marketCap']} / PER {live2['per']} / PBR {live2['pbr']}",
            "winner": c1["id"],
        })

    scale_winner = c1["name"] if sum1["latestRevenue"] >= sum2["latestRevenue"] else c2["name"]
    margin_winner = c1["name"] if sum1["latestOperatingMargin"] >= sum2["latestOperatingMargin"] else c2["name"]

    return {
        "themeId": c1["themeId"],
        "company1Id": c1["id"],
        "company2Id": c2["id"],
        "company1Name": c1["name"],
        "company2Name": c2["name"],
        "summary": (
            f"{theme_name} 내 {c1['name']}와 {c2['name']} 비교 결과, "
            f"외형 규모에서는 {scale_winner}가 우위이며 수익성(영업이익률) 측면에서는 {margin_winner}가 강점을 보입니다."
        ),
        "metrics": metrics,
        "sourceIds": [s["sourceId"] for s in (bundle1["sources"] + bundle2["sources"])],
    }


async def plan_evidence(
    intent: str,
    target_theme_id: Optional[str] = None,
    target_company_ids: Optional[List[str]] = None,
) -> Dict[str, Any]:
    theme = next((t for t in THEMES if t["id"] == target_theme_id), THEMES[0])
    company_ids = target_company_ids or []

    if intent == "explore":
        theme_companies = [c for c in COMPANIES if c["themeId"] == theme["id"]]
        src_ids = []
        for c in theme_companies:
            for sid in c.get("sourceIds") or []:
                if sid not in src_ids:
                    src_ids.append(sid)

        sources: List[Dict[str, Any]] = [
            get_normalized_source(sid) for sid in src_ids
        ]

        real_stocks = [c for c in theme_companies if not c["id"].startswith("comp-")][:2]
        for rc in real_stocks:
            live = await fetch_live_market_data(rc["id"])
            if live and live.get("sources"):
                sources.extend(live["sources"][:2])

        all_fin: List[Dict[str, Any]] = []
        all_news: List[Dict[str, Any]] = []
        for c in theme_companies:
            all_fin.extend(get_normalized_financials(c["id"]))
            all_news.extend(get_normalized_news(c["id"]))

        return {
            "theme": theme,
            "companies": theme_companies,
            "financials": all_fin,
            "news": all_news,
            "sources": sources,
        }

    if intent == "compare":
        id1 = company_ids[0] if len(company_ids) > 0 else "samsung-elec"
        id2 = company_ids[1] if len(company_ids) > 1 else "sk-hynix"
        b1 = await _load_company_bundle(id1)
        b2 = await _load_company_bundle(id2)
        sum1 = calculate_financial_summary(b1["financials"])
        sum2 = calculate_financial_summary(b2["financials"])
        comparison = _build_dynamic_comparison(b1, b2, sum1, sum2, theme["name"])

        seen_src = set()
        merged_sources = []
        for s in b1["sources"] + b2["sources"]:
            if s["sourceId"] not in seen_src:
                seen_src.add(s["sourceId"])
                merged_sources.append(s)

        return {
            "theme": theme,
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
        }

    # analyze or evaluate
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
    }
