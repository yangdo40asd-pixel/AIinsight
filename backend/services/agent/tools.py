"""Deterministic data tools for the conversational financial research agent.

All external data access (Naver Finance, OpenDART, KRX/two-track discovery, market brief)
happens strictly inside these Python tools so the LLM responder never fabricates numbers,
URLs, or unlisted companies.
"""
from __future__ import annotations

import asyncio
import re
import time
from typing import Any, Dict, List, Optional

from backend.adapters.catalog import COMPANIES, COMPANIES_LIST, THEMES
from backend.adapters.dart_business import BusinessDocument, fetch_business_document
from backend.adapters.listed_products import lookup_listed_company_by_name
from backend.adapters.market_client import (
    COMPANY_NAME_MAP,
    NAME_TO_TICKER,
    REAL_TICKER_MAP,
    fetch_company_news,
    search_krx_stock,
)
from backend.adapters.world_market import fetch_market_news
from backend.core.execution_trace import record_trace_step
from backend.services.agent.memory import merge_company_memory, record_discovery_memory
from backend.services.chat.industry_answer import write_industry_answer
from backend.services.chat.industry_discovery import discover_industry_companies
from backend.services.finance.financial_service import (
    analyze_company_financials,
    compare_two_companies,
)
from backend.services.market.market_brief import load_domestic_summary, load_market_brief


_COMPANY_KEY_RE = re.compile(r"\s+|㈜|\(주\)|주식회사")
_NOISE_PARAGRAPH_RE = re.compile(
    r"^(?:\(단위\s*:|단위\s*:|\d+\.\s*$|[-=~_*| ]+$|주\d*\)|※)",
)
_HIGH_SIGNAL_DART_RE = re.compile(
    r"사업의\s*개요|사업부문|주요\s*사업|주요\s*제품|주요\s*서비스|매출\s*비중|"
    r"부문별|영위하고|종속회사|지분|시공|제조|생산|판매|공급|플랫폼|반도체|건설|상사|패션|리조트|바이오"
)
_ALIAS_MAP: Dict[str, str] = {
    "삼전": "005930",
    "삼성전자": "005930",
    "하이닉스": "000660",
    "sk하이닉스": "000660",
    "한미반도체": "042700",
    "삼성물산": "028260",
    "엘지엔솔": "373220",
    "lg엔솔": "373220",
    "lg에너지솔루션": "373220",
    "엘지에너지솔루션": "373220",
    "현대차": "005380",
    "현대자동차": "005380",
    "네이버": "035420",
    "naver": "035420",
    "현대로템": "064350",
    "한화에어로": "012450",
    "한화에어로스페이스": "012450",
    "현대일렉트릭": "267260",
    "hd현대일렉트릭": "267260",
    "ls일렉트릭": "010120",
    "ls electric": "010120",
    "포스코퓨처엠": "003670",
    "퓨처엠": "003670",
    "두산로봇": "454910",
    "두산로보틱스": "454910",
    "레인보우로봇": "277810",
    "레인보우로보틱스": "277810",
}


def _company_key(text: str) -> str:
    return _COMPANY_KEY_RE.sub("", (text or "")).casefold()


def _clean_dart_paragraph(raw: str) -> str:
    text = " ".join(str(raw or "").split()).strip()
    if not text or len(text) < 20 or _NOISE_PARAGRAPH_RE.match(text):
        return ""
    if " | " in text:
        cells = [c.strip() for c in text.split(" | ") if c.strip()]
        if len(cells) < 2:
            return ""
        # Skip dense numeric-only accounting rows; keep compact segment/product summary rows.
        alpha_cells = [c for c in cells if re.search(r"[가-힣A-Za-z]{2,}", c)]
        if not alpha_cells:
            return ""
        if len(cells) > 8:
            cells = cells[:6]
        text = " · ".join(cells)
    return text[:520]


def extract_dart_profile_passages(
    doc: Optional[BusinessDocument],
    *,
    max_passages: int = 8,
    max_chars: int = 3400,
) -> List[str]:
    """Extract clean, high-signal business overview & segment passages from OpenDART II. 사업의 내용."""
    if doc is None or not doc.paragraphs:
        return []

    prose_candidates: List[tuple[int, int, str]] = []
    table_candidates: List[tuple[int, int, str]] = []
    seen: set[str] = set()

    for idx, raw in enumerate(doc.paragraphs[:260]):
        is_table = " | " in raw
        cleaned = _clean_dart_paragraph(raw)
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        # Score paragraphs: favor readable overview prose & business-segment descriptions.
        signal_hits = len(_HIGH_SIGNAL_DART_RE.findall(cleaned))
        early_bonus = 4 if idx < 25 else (2 if idx < 70 else 0)
        length_bonus = 2 if 50 <= len(cleaned) <= 460 else (1 if len(cleaned) >= 30 else 0)
        score = signal_hits * 3 + early_bonus + length_bonus
        if is_table:
            if any(kw in cleaned for kw in ("부문", "주요 제품", "매출액", "비중", "사업")):
                table_candidates.append((score, idx, cleaned))
        else:
            prose_candidates.append((score, idx, cleaned))

    selected: List[tuple[int, str]] = []
    # Always preserve the opening 3 substantive prose paragraphs (core overview) in original order.
    opening_prose = [item for item in prose_candidates if len(item[2]) >= 45][:3]
    chosen_indices: set[int] = set()
    for _score, idx, text in opening_prose:
        selected.append((idx, text))
        chosen_indices.add(idx)

    # Add highest-signal remaining prose paragraphs.
    remaining_prose = sorted(
        (item for item in prose_candidates if item[1] not in chosen_indices),
        key=lambda x: (-x[0], x[1]),
    )
    for _score, idx, text in remaining_prose:
        if len(selected) >= max_passages - 2:
            break
        selected.append((idx, text))
        chosen_indices.add(idx)

    # Include up to 2 compact segment/product summary rows if space remains.
    remaining_tables = sorted(table_candidates, key=lambda x: (-x[0], x[1]))
    for _score, idx, text in remaining_tables[:2]:
        if len(selected) >= max_passages:
            break
        selected.append((idx, text))
        chosen_indices.add(idx)

    # Fill any leftover slots with next prose paragraphs.
    for _score, idx, text in remaining_prose:
        if len(selected) >= max_passages:
            break
        if idx not in chosen_indices:
            selected.append((idx, text))
            chosen_indices.add(idx)

    selected.sort(key=lambda pair: pair[0])
    passages: List[str] = []
    total_chars = 0
    for _idx, text in selected:
        remaining = max_chars - total_chars
        if remaining < 60:
            break
        clipped = text[:remaining]
        passages.append(clipped)
        total_chars += len(clipped)
    return passages


def _dart_source_entry(doc: BusinessDocument, company_id: str, snippet: str) -> Dict[str, Any]:
    return {
        "sourceId": f"dart-profile-{doc.receipt}",
        "companyId": company_id,
        "type": "official",
        "companyName": doc.company_name,
        "title": f"{doc.company_name} {doc.title}",
        "shortLabel": f"{doc.company_name} · {doc.title}",
        "date": doc.published_on.isoformat(),
        "publisher": "OpenDART",
        "url": doc.url,
        "snippet": snippet[:400],
    }


def _find_catalog_company(ticker: str) -> Optional[Dict[str, Any]]:
    for comp in COMPANIES_LIST:
        if comp.get("isVirtual"):
            continue
        if str(comp.get("ticker") or "") == ticker:
            return dict(comp)
    return None


async def resolve_listed_company(
    query: str,
    memory: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Resolve ANY Korean KRX listed company (KOSPI/KOSDAQ) by name, alias, or 6-digit ticker."""
    raw = str(query or "").strip()
    if not raw:
        return None
    norm = _company_key(raw)

    # 1. Exact 6-digit ticker lookup
    ticker_match = re.fullmatch(r"(?:krx-)?(\d{6})", raw.lower())
    if ticker_match:
        ticker = ticker_match.group(1)
        catalog_comp = _find_catalog_company(ticker)
        if catalog_comp:
            return catalog_comp
        for item in (memory or {}).get("activeCompanies") or []:
            if item.get("ticker") == ticker:
                return {
                    "id": item.get("id") or f"krx-{ticker}",
                    "name": item.get("name") or ticker,
                    "ticker": ticker,
                    "themeId": item.get("themeId"),
                    "isVirtual": False,
                    "roleTag": "상장사",
                }
        hit = await search_krx_stock(ticker)
        if hit:
            return {
                "id": hit["id"],
                "name": hit["name"],
                "ticker": hit["ticker"],
                "themeId": None,
                "isVirtual": False,
                "roleTag": hit.get("market") or "상장사",
            }
        return {
            "id": f"krx-{ticker}",
            "name": COMPANY_NAME_MAP.get(f"krx-{ticker}") or ticker,
            "ticker": ticker,
            "themeId": None,
            "isVirtual": False,
            "roleTag": "상장사",
        }

    # 2. Active session memory match (fast path for follow-up turns)
    for item in (memory or {}).get("activeCompanies") or []:
        if _company_key(str(item.get("name") or "")) == norm:
            ticker = str(item.get("ticker") or "")
            if ticker:
                catalog_comp = _find_catalog_company(ticker)
                if catalog_comp:
                    return catalog_comp
                return {
                    "id": item.get("id") or f"krx-{ticker}",
                    "name": item.get("name") or raw,
                    "ticker": ticker,
                    "themeId": item.get("themeId"),
                    "isVirtual": False,
                    "roleTag": "상장사",
                }

    # 3. Direct alias / catalog match (non-virtual only)
    alias_ticker = _ALIAS_MAP.get(norm) or NAME_TO_TICKER.get(raw.lower()) or NAME_TO_TICKER.get(norm)
    if alias_ticker:
        catalog_comp = _find_catalog_company(alias_ticker)
        if catalog_comp:
            return catalog_comp
        return {
            "id": f"krx-{alias_ticker}",
            "name": COMPANY_NAME_MAP.get(f"krx-{alias_ticker}") or raw,
            "ticker": alias_ticker,
            "themeId": None,
            "isVirtual": False,
            "roleTag": "상장사",
        }

    for comp in COMPANIES_LIST:
        if comp.get("isVirtual"):
            continue
        if _company_key(str(comp.get("name") or "")) == norm or comp.get("id") == raw.lower():
            return dict(comp)

    # 4. Cached KRX listed directory exact lookup
    krx_row = lookup_listed_company_by_name(raw)
    if krx_row and re.fullmatch(r"\d{6}", str(krx_row.get("ticker") or "")):
        ticker = str(krx_row["ticker"])
        name = str(krx_row["name"])
        REAL_TICKER_MAP[f"krx-{ticker}"] = ticker
        NAME_TO_TICKER[name.lower()] = ticker
        COMPANY_NAME_MAP[f"krx-{ticker}"] = name
        catalog_comp = _find_catalog_company(ticker)
        if catalog_comp:
            return catalog_comp
        return {
            "id": f"krx-{ticker}",
            "name": name,
            "ticker": ticker,
            "themeId": None,
            "isVirtual": False,
            "roleTag": krx_row.get("sector") or "상장사",
            "summary": krx_row.get("products") or "",
        }

    # 5. Live Naver Stock Autocomplete API (supports all ~2,500 KOSPI/KOSDAQ stocks)
    naver_hit = await search_krx_stock(raw)
    if naver_hit and re.fullmatch(r"\d{6}", str(naver_hit.get("ticker") or "")):
        ticker = naver_hit["ticker"]
        catalog_comp = _find_catalog_company(ticker)
        if catalog_comp:
            return catalog_comp
        return {
            "id": naver_hit["id"],
            "name": naver_hit["name"],
            "ticker": ticker,
            "themeId": None,
            "isVirtual": False,
            "roleTag": naver_hit.get("market") or "상장사",
        }

    return None


def _label_quarter_period(period: str) -> str:
    raw = str(period or "").strip()
    m = re.match(r"^(20\d{2})[./-](03|06|09|12)$", raw)
    if not m:
        return raw
    q_map = {"03": "1분기", "06": "2분기", "09": "3분기", "12": "4분기"}
    return f"{m.group(1)}년 {q_map[m.group(2)]} ({raw})"


def _compact_financial_rows(
    annual: List[Dict[str, Any]],
    quarterly: List[Dict[str, Any]],
    *,
    period_scope: str = "both",
    years: int = 4,
) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    if period_scope in ("annual", "both"):
        confirmed_annual = [r for r in annual if not r.get("isConsensus")]
        for r in confirmed_annual[-max(2, min(years, 5)):]:
            rows.append({
                "type": "연간",
                "period": r.get("period", ""),
                "revenue": r.get("revenueFormatted", "-"),
                "operatingProfit": r.get("operatingProfitFormatted", "-"),
                "netIncome": r.get("netIncomeFormatted", "-"),
                "operatingMargin": f"{r['operatingMargin']}%" if r.get("operatingMargin") is not None else "-",
                "basis": {"CFS": "연결", "OFS": "별도"}.get(r.get("basis", ""), "기준 미확인"),
            })
    if period_scope in ("quarter", "both"):
        confirmed_q = [r for r in quarterly if not r.get("isConsensus")]
        for r in confirmed_q[-4:]:
            rows.append({
                "type": "분기",
                "period": _label_quarter_period(str(r.get("period", ""))),
                "revenue": r.get("revenueFormatted", "-"),
                "operatingProfit": r.get("operatingProfitFormatted", "-"),
                "netIncome": r.get("netIncomeFormatted", "-"),
                "operatingMargin": f"{r['operatingMargin']}%" if r.get("operatingMargin") is not None else "-",
                "basis": {"CFS": "연결", "OFS": "별도"}.get(r.get("basis", ""), "기준 미확인"),
            })
    return rows


def _format_quote_summary(live: Optional[Dict[str, Any]]) -> tuple[str, str]:
    if not isinstance(live, dict):
        return "", ""
    q_label = live.get("quoteLabel") or "조회 시세"
    price = live.get("currentPrice", "-")
    change_rate = live.get("changeRate", "-")
    market_cap = live.get("marketCap", "-")
    quote_line = (
        f"{q_label} {price}원 ({change_rate}), 시가총액 {market_cap}"
        if live.get("quoteAvailable")
        else f"시가총액 {market_cap} (현재가 미확인)"
    )
    per_disp = live.get("perDisplay") or live.get("per", "-")
    val_parts = [
        f"PER {per_disp}",
        f"PBR {live.get('pbr', '-')}",
        f"ROE {live.get('roe', '-')}",
        f"부채비율 {live.get('debtRatio', '-')}",
    ]
    if live.get("dividendYield") not in (None, "", "-"):
        val_parts.append(f"배당수익률 {live['dividendYield']}")
    if live.get("foreignRate") not in (None, "", "-"):
        val_parts.append(f"외국인 지분율 {live['foreignRate']}")
    return quote_line, " · ".join(val_parts)


async def tool_get_company_profile(
    query: str,
    memory: Dict[str, Any],
) -> Dict[str, Any]:
    """Fetch OpenDART business overview (II. 사업의 내용) + Naver live quote/financial snapshot."""
    company = await resolve_listed_company(query, memory)
    if not company:
        return {
            "tool": "get_company_profile",
            "ok": False,
            "notListed": True,
            "query": query,
            "message": f"'{query}'에 해당하는 국내 KRX 상장사를 찾지 못했습니다.",
        }

    ticker = str(company["ticker"])
    dart_doc, fin_data = await asyncio.gather(
        fetch_business_document(ticker),
        analyze_company_financials(company["id"], company_override=company),
    )

    resolved_company = dict(fin_data.get("company") or company)
    passages = extract_dart_profile_passages(dart_doc)
    sources = list(fin_data.get("sources") or [])
    dart_source: Optional[Dict[str, Any]] = None
    if dart_doc and passages:
        dart_source = _dart_source_entry(dart_doc, resolved_company["id"], passages[0])
        sources.insert(0, dart_source)
        resolved_company["summary"] = passages[0][:240]
        resolved_company["businessSourceId"] = dart_source["sourceId"]

    live = fin_data.get("liveQuote")
    quote_summary, valuation_summary = _format_quote_summary(live)
    fin_summary = fin_data.get("financialSummary") or {}
    fin_table = _compact_financial_rows(
        fin_data.get("annualFinancials") or [],
        fin_data.get("quarterlyFinancials") or [],
        period_scope="both",
        years=3,
    )
    news_items = fin_data.get("news") or []
    news_titles = [str(n.get("title") or "").strip() for n in news_items[:5] if n.get("title")]

    merge_company_memory(memory, {
        "id": resolved_company["id"],
        "name": resolved_company["name"],
        "ticker": ticker,
        "themeId": resolved_company.get("themeId"),
        "quoteSummary": quote_summary,
        "valuationSummary": valuation_summary,
        "dartTitle": f"{dart_doc.company_name} {dart_doc.title}" if dart_doc else "",
        "dartDate": dart_doc.published_on.isoformat() if dart_doc else "",
        "dartUrl": dart_doc.url if dart_doc else "",
        "dartSourceId": dart_source["sourceId"] if dart_source else "",
        "dartPassages": passages,
        "financialSummary": str(fin_summary.get("trendSummary") or ""),
        "financialTable": fin_table,
        "newsTitles": news_titles,
        "sources": sources,
    })

    return {
        "tool": "get_company_profile",
        "ok": True,
        "company": resolved_company,
        "ticker": ticker,
        "quoteSummary": quote_summary,
        "valuationSummary": valuation_summary,
        "corporationSummary": (live or {}).get("corporationSummary") or "",
        "perWarning": (live or {}).get("perWarning") or "",
        "dartTitle": f"{dart_doc.company_name} {dart_doc.title}" if dart_doc else "",
        "dartDate": dart_doc.published_on.isoformat() if dart_doc else "",
        "dartPassages": passages,
        "financialSummary": fin_summary.get("trendSummary") or "",
        "financialTable": fin_table,
        "newsTitles": news_titles,
        "sources": sources,
        "canvasData": {
            "intent": "analyze",
            "preferredCanvasTab": "overview",
            "companies": [resolved_company],
            "financials": fin_data.get("financials") or [],
            "annualFinancials": fin_data.get("annualFinancials") or [],
            "quarterlyFinancials": fin_data.get("quarterlyFinancials") or [],
            "priceHistory": fin_data.get("priceHistory") or [],
            "financialSummary": fin_summary,
            "news": news_items,
            "liveQuotes": {resolved_company["id"]: live} if live else {},
            "sources": sources,
            "isLive": bool(fin_data.get("isLive")),
            "missingSections": fin_data.get("missingSections") or [],
            "collectionIssues": fin_data.get("collectionIssues") or [],
        },
    }


async def tool_get_company_financials(
    queries: List[str],
    *,
    period_scope: str = "both",
    years: int = 4,
    memory: Dict[str, Any],
    question: str = "",
) -> Dict[str, Any]:
    """Fetch confirmed annual/quarterly financials & valuation for 1 company or compare 2 companies."""
    resolved: List[Dict[str, Any]] = []
    unresolved: List[str] = []
    for q in (queries or [])[:2]:
        comp = await resolve_listed_company(str(q), memory)
        if comp:
            if not any(existing["ticker"] == comp["ticker"] for existing in resolved):
                resolved.append(comp)
        elif str(q).strip():
            unresolved.append(str(q).strip())

    if not resolved:
        return {
            "tool": "get_company_financials",
            "ok": False,
            "notListed": True,
            "unresolved": unresolved,
            "message": f"요청하신 기업({', '.join(unresolved) or '미지정'})을 국내 KRX 상장사에서 찾지 못했습니다.",
        }

    # Compare 2 companies
    if len(resolved) >= 2:
        c1, c2 = resolved[0], resolved[1]
        comp_data = await compare_two_companies(c1, c2, request_message=question)
        companies = comp_data.get("companies") or [c1, c2]
        live_quotes = comp_data.get("liveQuotes") or {}

        company_summaries = []
        for idx, comp in enumerate(companies[:2]):
            cid = comp["id"]
            live = live_quotes.get(cid)
            q_sum, v_sum = _format_quote_summary(live)
            annual = comp_data.get("annualFinancials") if idx == 0 else comp_data.get("peerAnnualFinancials")
            quarterly = comp_data.get("quarterlyFinancials") if idx == 0 else comp_data.get("peerQuarterlyFinancials")
            f_sum = comp_data.get("financialSummary") if idx == 0 else comp_data.get("peerFinancialSummary")
            f_table = _compact_financial_rows(annual or [], quarterly or [], period_scope=period_scope, years=years)
            comp_sources = [s for s in (comp_data.get("sources") or []) if s.get("companyId") in (None, cid)]
            merge_company_memory(memory, {
                "id": cid,
                "name": comp["name"],
                "ticker": comp["ticker"],
                "themeId": comp.get("themeId"),
                "quoteSummary": q_sum,
                "valuationSummary": v_sum,
                "financialSummary": str((f_sum or {}).get("trendSummary") or ""),
                "financialTable": f_table,
                "sources": comp_sources,
            })
            company_summaries.append({
                "name": comp["name"],
                "ticker": comp["ticker"],
                "quoteSummary": q_sum,
                "valuationSummary": v_sum,
                "perWarning": (live or {}).get("perWarning") or "",
                "financialSummary": (f_sum or {}).get("trendSummary") or "",
                "periodTransitions": (f_sum or {}).get("periodTransitions") or [],
                "financialTable": f_table,
            })

        return {
            "tool": "get_company_financials",
            "ok": True,
            "mode": "compare",
            "unresolved": unresolved,
            "companies": company_summaries,
            "comparison": comp_data.get("comparison"),
            "sources": comp_data.get("sources") or [],
            "canvasData": {
                "intent": "compare",
                "preferredCanvasTab": "financials",
                "theme": comp_data.get("theme"),
                "companies": companies,
                "financials": comp_data.get("financials") or [],
                "annualFinancials": comp_data.get("annualFinancials") or [],
                "quarterlyFinancials": comp_data.get("quarterlyFinancials") or [],
                "priceHistory": comp_data.get("priceHistory") or [],
                "financialSummary": comp_data.get("financialSummary"),
                "peerFinancials": comp_data.get("peerFinancials") or [],
                "peerFinancialSummary": comp_data.get("peerFinancialSummary"),
                "peerPriceHistory": comp_data.get("peerPriceHistory") or [],
                "primaryNews": comp_data.get("primaryNews") or [],
                "peerNews": comp_data.get("peerNews") or [],
                "news": comp_data.get("news") or [],
                "comparison": comp_data.get("comparison"),
                "liveQuotes": live_quotes,
                "sources": comp_data.get("sources") or [],
                "isLive": bool(comp_data.get("isLive")),
                "missingSections": comp_data.get("missingSections") or [],
                "collectionIssues": comp_data.get("collectionIssues") or [],
            },
        }

    # Single company financials
    c1 = resolved[0]
    fin_data = await analyze_company_financials(c1["id"], company_override=c1)
    comp = dict(fin_data.get("company") or c1)
    live = fin_data.get("liveQuote")
    q_sum, v_sum = _format_quote_summary(live)
    f_sum = fin_data.get("financialSummary") or {}
    f_table = _compact_financial_rows(
        fin_data.get("annualFinancials") or [],
        fin_data.get("quarterlyFinancials") or [],
        period_scope=period_scope,
        years=years,
    )
    sources = list(fin_data.get("sources") or [])
    merge_company_memory(memory, {
        "id": comp["id"],
        "name": comp["name"],
        "ticker": comp["ticker"],
        "themeId": comp.get("themeId"),
        "quoteSummary": q_sum,
        "valuationSummary": v_sum,
        "financialSummary": str(f_sum.get("trendSummary") or ""),
        "financialTable": f_table,
        "sources": sources,
    })

    return {
        "tool": "get_company_financials",
        "ok": True,
        "mode": "single",
        "unresolved": unresolved,
        "companies": [{
            "name": comp["name"],
            "ticker": comp["ticker"],
            "quoteSummary": q_sum,
            "valuationSummary": v_sum,
            "perWarning": (live or {}).get("perWarning") or "",
            "financialSummary": f_sum.get("trendSummary") or "",
            "periodTransitions": f_sum.get("periodTransitions") or [],
            "multiYearTransition": f_sum.get("multiYearTransition"),
            "financialTable": f_table,
        }],
        "sources": sources,
        "canvasData": {
            "intent": "analyze",
            "preferredCanvasTab": "financials",
            "companies": [comp],
            "financials": fin_data.get("financials") or [],
            "annualFinancials": fin_data.get("annualFinancials") or [],
            "quarterlyFinancials": fin_data.get("quarterlyFinancials") or [],
            "priceHistory": fin_data.get("priceHistory") or [],
            "financialSummary": f_sum,
            "news": fin_data.get("news") or [],
            "liveQuotes": {comp["id"]: live} if live else {},
            "sources": sources,
            "isLive": bool(fin_data.get("isLive")),
            "missingSections": fin_data.get("missingSections") or [],
            "collectionIssues": fin_data.get("collectionIssues") or [],
        },
    }


async def tool_get_company_news(
    query: str,
    *,
    limit: int = 5,
    memory: Dict[str, Any],
) -> Dict[str, Any]:
    """Fetch recent Naver Finance company news or topic market news."""
    capped_limit = max(2, min(int(limit or 5), 8))
    company = await resolve_listed_company(query, memory)
    news_items: List[Dict[str, Any]] = []
    sources: List[Dict[str, Any]] = []

    if company:
        news_items, sources = await fetch_company_news(company["id"], company["name"])
        news_items = news_items[:capped_limit]
        valid_ids = {n.get("sourceId") for n in news_items if n.get("sourceId")}
        sources = [s for s in sources if s.get("sourceId") in valid_ids][:capped_limit]
        if news_items:
            merge_company_memory(memory, {
                "id": company["id"],
                "name": company["name"],
                "ticker": company["ticker"],
                "themeId": company.get("themeId"),
                "newsTitles": [str(n.get("title") or "") for n in news_items],
                "sources": sources,
            })

    if not news_items:
        search_q = f"{company['name']} 실적 사업" if company else str(query or "").strip()
        raw_articles = await fetch_market_news(search_q, limit=capped_limit) if search_q else []
        for idx, art in enumerate(raw_articles[:capped_limit], 1):
            sid = f"src-agent-news-{idx}-{abs(hash(art.get('title', ''))) % 100000}"
            title = str(art.get("title") or "").strip()
            publisher = str(art.get("publisher") or art.get("source") or "언론사").strip()
            date_str = str(art.get("date") or art.get("publishedAt") or "").strip()[:10]
            summary = str(art.get("excerpt") or art.get("summary") or "").strip()
            url = art.get("url") or art.get("articleUrl")
            if not title:
                continue
            news_items.append({
                "id": sid,
                "title": title,
                "date": date_str or "최근",
                "publisher": publisher,
                "summary": summary[:320],
                "articleUrl": url,
                "sourceId": sid,
                "companyName": company["name"] if company else "",
            })
            sources.append({
                "sourceId": sid,
                "type": "news",
                "title": title,
                "shortLabel": f"{publisher} · {title[:22]}",
                "companyName": company["name"] if company else "",
                "publisher": f"{publisher} (뉴스 요약)",
                "date": date_str or "최근",
                "url": url,
                "snippet": summary[:320],
            })

    return {
        "tool": "get_company_news",
        "ok": bool(news_items),
        "company": company,
        "query": query,
        "articles": [
            {
                "title": n.get("title", ""),
                "publisher": n.get("publisher", ""),
                "date": n.get("date", ""),
                "summary": str(n.get("summary") or "")[:320],
                "sourceId": n.get("sourceId", ""),
            }
            for n in news_items
        ],
        "sources": sources,
        "canvasData": {
            "intent": "analyze",
            "preferredCanvasTab": "news",
            "companies": [company] if company else [],
            "news": news_items,
            "sources": sources,
        } if company else None,
    }


async def tool_discover_companies(
    args: Dict[str, Any],
    memory: Dict[str, Any],
    question: str,
) -> Dict[str, Any]:
    """Run Plan 16/17 verified two-track + OpenDART 8-slot + Stage 2 Blind Selection discovery."""
    topic = str(args.get("topic") or "").strip()
    if not topic:
        return {"tool": "discover_companies", "ok": False, "message": "탐색 주제가 비어 있습니다."}

    role = str(args.get("role") or "direct").strip()
    if role not in {"direct", "manufacturing", "supply", "development", "event"}:
        role = "direct"

    raw_domains = args.get("domains") if isinstance(args.get("domains"), list) else []
    domains: List[Dict[str, Any]] = []
    for dom in raw_domains[:3]:
        if isinstance(dom, str) and dom.strip():
            domains.append({"topic": dom.strip(), "searchHints": [], "candidateSeeds": []})
        elif isinstance(dom, dict) and str(dom.get("topic") or "").strip():
            domains.append({
                "topic": str(dom["topic"]).strip(),
                "searchHints": [str(h).strip() for h in (dom.get("searchHints") or []) if str(h).strip()][:5],
                "candidateSeeds": [str(s).strip() for s in (dom.get("candidateSeeds") or []) if str(s).strip()][:5],
            })

    search_hints = [str(h).strip() for h in (args.get("searchHints") or []) if str(h).strip()][:6]
    candidate_seeds = [str(s).strip() for s in (args.get("candidateSeeds") or []) if str(s).strip()][:8]
    alt_axes = [
        {
            "label": str(ax.get("label") or "").strip(),
            "topic": str(ax.get("topic") or "").strip(),
            "role": str(ax.get("role") or "direct").strip(),
        }
        for ax in (args.get("altAxes") or [])
        if isinstance(ax, dict) and str(ax.get("topic") or "").strip()
    ][:3]

    prior_disc = memory.get("activeDiscovery") if isinstance(memory.get("activeDiscovery"), dict) else {}
    prior_focus = prior_disc.get("industryFocus") if isinstance(prior_disc.get("industryFocus"), dict) else None
    want_more = bool(args.get("excludeShown")) or bool(args.get("excludeNames"))
    if want_more and prior_focus:
        prior_focus = dict(prior_focus)
    elif args.get("excludeNames"):
        prior_focus = {
            "topic": topic,
            "shown": [str(n).strip() for n in args["excludeNames"] if str(n).strip()],
        }

    request: Dict[str, Any] = {
        "topic": topic,
        "role": role,
        "listedOnly": True,
        "inferredByLlm": True,
        "searchHints": search_hints,
        "candidateSeeds": candidate_seeds,
        "domains": domains,
        "alternativeAxes": alt_axes,
        "action": "more_companies" if want_more else "",
    }

    evidence = await discover_industry_companies(question, request, prior=prior_focus)
    await write_industry_answer(question, evidence)

    presentation = evidence.get("industryPresentation") or {}
    items = presentation.get("items") or []
    shown_entries: List[Dict[str, str]] = []
    for item in items:
        listing = item.get("listing") if isinstance(item.get("listing"), dict) else {}
        cname = str(listing.get("name") or item.get("company") or "").strip()
        cticker = str(listing.get("ticker") or "").strip()
        if cname:
            shown_entries.append({"name": cname, "ticker": cticker})
            if re.fullmatch(r"\d{6}", cticker):
                REAL_TICKER_MAP[f"krx-{cticker}"] = cticker
                NAME_TO_TICKER[cname.lower()] = cticker
                COMPANY_NAME_MAP[f"krx-{cticker}"] = cname
                merge_company_memory(memory, {
                    "id": _find_catalog_company(cticker)["id"] if _find_catalog_company(cticker) else f"krx-{cticker}",
                    "name": cname,
                    "ticker": cticker,
                    "dartPassages": [str(item.get("text") or "")] if item.get("text") else [],
                    "sources": [
                        s for s in (evidence.get("sources") or [])
                        if s.get("sourceId") in (item.get("sourceIds") or [])
                    ],
                })

    pending_axes = list(evidence.get("pendingAxisChoices") or alt_axes)
    record_discovery_memory(
        memory,
        topic=topic,
        shown_companies=shown_entries,
        domains=[d["topic"] for d in domains],
        pending_alt_axes=pending_axes,
        industry_focus=evidence.get("industryFocus"),
    )

    return {
        "tool": "discover_companies",
        "ok": bool(items),
        "topic": topic,
        "companiesFound": shown_entries,
        "industryAnswer": str(evidence.get("industryAnswer") or ""),
        "industryPresentation": presentation,
        "industryFocus": evidence.get("industryFocus"),
        "pendingAxisChoices": pending_axes,
        "sources": list(evidence.get("sources") or []),
        "suggestions": list(evidence.get("suggestions") or []),
        "generationMeta": evidence.get("generationMeta"),
    }


async def tool_get_market_brief(scope: str, memory: Dict[str, Any]) -> Dict[str, Any]:
    """Fetch domestic and/or global market indices and key issue cards."""
    normalized = str(scope or "both").strip().lower()
    if normalized == "domestic":
        report = await load_domestic_summary()
        summary_lines = [str(report.get("headline") or report.get("summary") or "")]
        for idx_card in (report.get("indices") or [])[:4]:
            if isinstance(idx_card, dict):
                summary_lines.append(
                    f"{idx_card.get('name', '')}: {idx_card.get('value', '')} ({idx_card.get('changeRate', '')})"
                )
        memory["lastMarketBriefSummary"] = " / ".join(line for line in summary_lines if line)[:700]
        return {
            "tool": "get_market_brief",
            "ok": True,
            "scope": "domestic",
            "marketSummary": report,
            "sources": list(report.get("sources") or []),
        }

    report = await load_market_brief()
    summary_lines = [str(report.get("headline") or report.get("summary") or "")]
    for card in (report.get("cards") or [])[:5]:
        if isinstance(card, dict) and card.get("title"):
            summary_lines.append(str(card["title"]))
    memory["lastMarketBriefSummary"] = " / ".join(line for line in summary_lines if line)[:700]
    return {
        "tool": "get_market_brief",
        "ok": True,
        "scope": normalized,
        "marketBrief": report,
        "sources": list(report.get("sources") or []),
    }


async def execute_tool_calls(
    tool_calls: List[Dict[str, Any]],
    memory: Dict[str, Any],
    question: str,
) -> Dict[str, Any]:
    """Execute planned tools in parallel, update session memory, and assemble canvas bundle."""
    t0 = time.monotonic()
    bounded_calls = [call for call in (tool_calls or []) if isinstance(call, dict) and call.get("name")][:3]
    if not bounded_calls:
        return {
            "toolResults": [],
            "sources": [],
            "canvasBundle": None,
            "discoveryResult": None,
            "marketResult": None,
        }

    async def _run_one(call: Dict[str, Any]) -> Dict[str, Any]:
        name = str(call.get("name") or "").strip()
        args = call.get("args") if isinstance(call.get("args"), dict) else {}
        try:
            if name in {"get_company_profile", "resolve_and_get_company_profile"}:
                return await tool_get_company_profile(str(args.get("query") or ""), memory)
            if name == "get_company_financials":
                queries = args.get("queries")
                if isinstance(queries, str):
                    queries = [queries]
                elif not isinstance(queries, list):
                    q_single = str(args.get("query") or "").strip()
                    queries = [q_single] if q_single else []
                return await tool_get_company_financials(
                    queries,
                    period_scope=str(args.get("periodScope") or "both"),
                    years=int(args.get("years") or 4),
                    memory=memory,
                    question=question,
                )
            if name == "get_company_news":
                return await tool_get_company_news(
                    str(args.get("query") or ""),
                    limit=int(args.get("limit") or 5),
                    memory=memory,
                )
            if name == "discover_companies":
                return await tool_discover_companies(args, memory, question)
            if name == "get_market_brief":
                return await tool_get_market_brief(str(args.get("scope") or "both"), memory)
            return {"tool": name, "ok": False, "message": f"알 수 없는 도구: {name}"}
        except Exception as exc:
            return {"tool": name, "ok": False, "error": type(exc).__name__, "message": str(exc)[:200]}

    results = list(await asyncio.gather(*(_run_one(call) for call in bounded_calls)))
    elapsed_ms = int((time.monotonic() - t0) * 1000)

    merged_sources: List[Dict[str, Any]] = []
    seen_sids: set[str] = set()
    canvas_bundle: Optional[Dict[str, Any]] = None
    discovery_result: Optional[Dict[str, Any]] = None
    market_result: Optional[Dict[str, Any]] = None

    # Merge sources and select the richest canvas payload (financials/compare > profile > news).
    for res in results:
        for src in res.get("sources") or []:
            if not isinstance(src, dict):
                continue
            sid = str(src.get("sourceId") or src.get("url") or "")
            if sid and sid not in seen_sids:
                seen_sids.add(sid)
                merged_sources.append(src)

        if res.get("tool") == "discover_companies":
            discovery_result = res
        elif res.get("tool") == "get_market_brief" and res.get("ok"):
            market_result = res

        cd = res.get("canvasData")
        if isinstance(cd, dict) and cd.get("companies"):
            if canvas_bundle is None:
                canvas_bundle = dict(cd)
            elif cd.get("comparison") and not canvas_bundle.get("comparison"):
                canvas_bundle = dict(cd)
            elif cd.get("financials") and not canvas_bundle.get("financials"):
                canvas_bundle = dict(cd)
            else:
                # Merge additional news/sources into existing canvas bundle
                if cd.get("news") and not canvas_bundle.get("news"):
                    canvas_bundle["news"] = cd["news"]

    if canvas_bundle is not None:
        canvas_bundle["sources"] = merged_sources

    ok_count = sum(1 for r in results if r.get("ok"))
    failed_tools = [f"{r.get('tool')}: {r.get('error') or r.get('message', '')}" for r in results if not r.get("ok")]
    tool_names = [str(c.get("name")) for c in bounded_calls]
    record_trace_step(
        stage="agent_tools",
        module="backend.services.agent.tools.execute_tool_calls",
        title="에이전트 도구 실행 (공식 데이터 수집)",
        status="ok" if ok_count == len(results) else ("warning" if ok_count > 0 else "error"),
        summary=f"도구 {len(results)}건 실행 ({', '.join(tool_names)}) → 성공 {ok_count}건",
        detail={
            "calls": bounded_calls,
            "okCount": ok_count,
            "totalSources": len(merged_sources),
            "hasCanvasBundle": canvas_bundle is not None,
            "failed": failed_tools,
        },
        error="; ".join(failed_tools) if ok_count == 0 and failed_tools else "",
        duration_ms=elapsed_ms,
    )

    return {
        "toolResults": results,
        "sources": merged_sources,
        "canvasBundle": canvas_bundle,
        "discoveryResult": discovery_result,
        "marketResult": market_result,
    }
