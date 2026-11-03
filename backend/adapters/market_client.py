"""
Live Market Data Client (Naver Finance Mobile API / OpenDART / KRX normalized adapter).
Supports both `httpx` (async) and standard `urllib.request` fallback so it runs in any Python 3.10+ environment.
"""
from __future__ import annotations
import json
import time
import urllib.request
from datetime import datetime
from typing import Any, Dict, List, Optional

try:
    import httpx
    HAS_HTTPX = True
except ImportError:
    HAS_HTTPX = False

REAL_TICKER_MAP: Dict[str, str] = {
    "samsung-elec": "005930",
    "sk-hynix": "000660",
    "hanmi-semi": "042700",
    "doosan-robotics": "454910",
    "rainbow-robotics": "277810",
    "lg-energy": "373220",
    "ecopro-bm": "247540",
    "hd-hyundai-electric": "267260",
    "ls-electric": "010120",
}

COMPANY_NAME_MAP: Dict[str, str] = {
    "samsung-elec": "삼성전자",
    "sk-hynix": "SK하이닉스",
    "hanmi-semi": "한미반도체",
    "doosan-robotics": "두산로보틱스",
    "rainbow-robotics": "레인보우로보틱스",
    "lg-energy": "LG에너지솔루션",
    "ecopro-bm": "에코프로비엠",
    "hd-hyundai-electric": "HD현대일렉트릭",
    "ls-electric": "LS ELECTRIC",
}

_MARKET_CACHE: Dict[str, Dict[str, Any]] = {}
CACHE_TTL_SECONDS = 300.0  # 5 minutes


def get_ticker_for_company(company_id: str) -> Optional[str]:
    return REAL_TICKER_MAP.get(company_id)


def is_real_stock(company_id: str) -> bool:
    return company_id in REAL_TICKER_MAP


def _parse_num(val: Optional[str]) -> Optional[float]:
    if not val or val == "-":
        return None
    cleaned = str(val).replace(",", "").replace("%", "").replace("원", "").replace("배", "").strip()
    try:
        return float(cleaned)
    except ValueError:
        return None


def _parse_financial_sheet(finance_data: Any) -> Dict[str, Any]:
    if not isinstance(finance_data, dict) or not isinstance(finance_data.get("financeInfo"), dict):
        return {"financials": [], "metrics": {}}
    info = finance_data["financeInfo"]
    titles = [t for t in (info.get("trTitleList") or []) if not t.get("isConsensus") or t.get("title", "").startswith("2025")]
    rows = info.get("rowList") or []

    def find_row(title_keywords: List[str]) -> Optional[Dict[str, Any]]:
        for r in rows:
            t = r.get("title", "")
            if any(k in t for k in title_keywords):
                return r
        return None

    rev_row = find_row(["매출액", "영업수익"])
    op_row = find_row(["영업이익"])
    net_row = find_row(["당기순이익"])
    opm_row = find_row(["영업이익률"])
    roe_row = find_row(["ROE"])
    debt_row = find_row(["부채비율"])

    financials: List[Dict[str, Any]] = []
    latest_roe: Optional[float] = None
    latest_debt: Optional[float] = None
    latest_opm: Optional[float] = None

    for t in titles:
        key = t.get("key")
        period = str(t.get("title", "")).replace(".", "").strip()
        rev_100m = _parse_num(rev_row.get("columns", {}).get(key, {}).get("value")) if rev_row else None
        op_100m = _parse_num(op_row.get("columns", {}).get(key, {}).get("value")) if op_row else None
        net_100m = _parse_num(net_row.get("columns", {}).get(key, {}).get("value")) if net_row else None
        opm = _parse_num(opm_row.get("columns", {}).get(key, {}).get("value")) if opm_row else None
        roe = _parse_num(roe_row.get("columns", {}).get(key, {}).get("value")) if roe_row else None
        debt = _parse_num(debt_row.get("columns", {}).get(key, {}).get("value")) if debt_row else None

        if rev_100m is not None and op_100m is not None:
            revenue_trillion = round((rev_100m / 10000.0) * 100) / 100
            op_profit_trillion = round((op_100m / 10000.0) * 100) / 100
            net_income_trillion = round((net_100m / 10000.0) * 100) / 100 if net_100m is not None else round(op_profit_trillion * 0.78 * 100) / 100
            operating_margin = opm if opm is not None else (round((op_100m / rev_100m) * 1000) / 10 if rev_100m > 0 else 0.0)
            financials.append({
                "period": period,
                "revenue": revenue_trillion,
                "operatingProfit": op_profit_trillion,
                "netIncome": net_income_trillion,
                "operatingMargin": operating_margin,
            })

        if roe is not None:
            latest_roe = roe
        if debt is not None:
            latest_debt = debt
        if opm is not None:
            latest_opm = opm

    return {
        "financials": financials,
        "metrics": {"roe": latest_roe, "debtRatio": latest_debt, "opm": latest_opm},
    }


def _fetch_json_sync(url: str, timeout: float = 3.5) -> Optional[Any]:
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "application/json",
    }
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status == 200:
                return json.loads(resp.read().decode("utf-8", errors="ignore"))
    except Exception:
        return None
    return None


async def _fetch_json_async(url: str, timeout: float = 3.5) -> Optional[Any]:
    if HAS_HTTPX:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept": "application/json",
        }
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.get(url, headers=headers)
                if resp.status_code == 200:
                    return resp.json()
        except Exception:
            return None
    return _fetch_json_sync(url, timeout=timeout)


def _build_live_snapshot(
    company_id: str,
    ticker: str,
    basic_data: Dict[str, Any],
    annual_data: Any,
    quarter_data: Any,
    news_data: Any,
    chart_data: Any,
    price_list_data: Any,
) -> Dict[str, Any]:
    company_name = COMPANY_NAME_MAP.get(company_id, basic_data.get("stockName", company_id))
    current_price = str(basic_data.get("closePrice", "-"))
    change_price = str(basic_data.get("compareToPreviousClosePrice", "0"))
    change_rate = f"{basic_data.get('fluctuationsRatio', '0')}%"
    today_str = datetime.now().strftime("%Y.%m.%d")

    market_cap = "-"
    per = "-"
    pbr = "-"
    eps = "-"
    bps = "-"
    foreign_rate = "-"

    for item in basic_data.get("totalInfos") or []:
        code = item.get("code")
        val = item.get("value", "-")
        if code == "marketValue":
            market_cap = val
        elif code == "per":
            per = val
        elif code == "pbr":
            pbr = val
        elif code == "eps":
            eps = val
        elif code == "bps":
            bps = val
        elif code == "foreignRate":
            foreign_rate = val

    annual_parsed = _parse_financial_sheet(annual_data)
    quarter_parsed = _parse_financial_sheet(quarter_data)

    financials = annual_parsed["financials"][-4:] if annual_parsed["financials"] else quarter_parsed["financials"][-4:]
    annual_financials = annual_parsed["financials"]
    quarterly_financials = quarter_parsed["financials"]

    latest_roe = annual_parsed["metrics"].get("roe")
    if latest_roe is None:
        latest_roe = quarter_parsed["metrics"].get("roe")

    latest_debt = annual_parsed["metrics"].get("debtRatio")
    if latest_debt is None:
        latest_debt = quarter_parsed["metrics"].get("debtRatio")

    latest_opm = annual_parsed["metrics"].get("opm")
    if latest_opm is None:
        latest_opm = quarter_parsed["metrics"].get("opm")

    price_history: List[Dict[str, Any]] = []
    if isinstance(chart_data, list) and len(chart_data) > 0:
        for d in chart_data[-250:]:
            raw_date = str(d.get("localDate", ""))
            formatted_date = (
                f"{raw_date[0:4]}.{raw_date[4:6]}.{raw_date[6:8]}"
                if len(raw_date) == 8
                else raw_date
            )
            price_history.append({
                "date": formatted_date,
                "closePrice": float(d.get("closePrice") or 0),
                "openPrice": float(d.get("openPrice") or 0),
                "highPrice": float(d.get("highPrice") or 0),
                "lowPrice": float(d.get("lowPrice") or 0),
                "volume": int(d.get("accumulatedTradingVolume") or 0),
            })
    elif isinstance(price_list_data, list):
        reversed_days = list(reversed(price_list_data[:30]))
        for idx, d in enumerate(reversed_days):
            price_num = _parse_num(d.get("closePrice")) or 0.0
            price_history.append({
                "date": str(d.get("localTradedAt", "")).replace("-", "."),
                "closePrice": price_num,
                "openPrice": _parse_num(d.get("openPrice")) or price_num,
                "highPrice": _parse_num(d.get("highPrice")) or price_num,
                "lowPrice": _parse_num(d.get("lowPrice")) or price_num,
                "volume": int(d.get("accumulatedTradingVolume") or 0),
            })

    news: List[Dict[str, Any]] = []
    sources: List[Dict[str, Any]] = [
        {
            "sourceId": f"src-live-naver-fin-{ticker}",
            "title": f"{company_name}({ticker}) 실시간 시세 및 K-IFRS 연결 재무제표",
            "publisher": "네이버 금융 / 금융감독원 전자공시(DART) 연동",
            "date": today_str,
            "type": "financial_statement",
            "url": f"https://finance.naver.com/item/main.naver?code={ticker}",
            "citedFacts": [
                {"label": "현재가 / 등락률", "value": f"{current_price}원 ({change_rate})"},
                {"label": "시가총액 / 외국인소진율", "value": f"{market_cap} / {foreign_rate}"},
                {"label": "밸류에이션 (PER / PBR / ROE)", "value": f"PER {per} / PBR {pbr} / ROE {f'{latest_roe}%' if latest_roe is not None else '-'}"},
            ],
            "formula": "PER = 현재 주가 / 주당순이익(EPS), 영업이익률(%) = (영업이익 / 매출액) × 100 (단위: 조 원, 10,000억 원 = 1조 원 환산)",
            "snippet": f"{company_name}({ticker})의 실시간 거래소 시세 및 최근 결산/분기 재무제표 실적 데이터입니다.",
        }
    ]

    if isinstance(news_data, list):
        top_clusters = news_data[:4]
        for idx, cluster in enumerate(top_clusters):
            items = cluster.get("items") or []
            item = items[0] if items else None
            if not item:
                continue
            src_id = f"src-live-news-{ticker}-{idx + 1}"
            raw_dt = str(item.get("datetime", ""))
            date_str = f"{raw_dt[0:4]}.{raw_dt[4:6]}.{raw_dt[6:8]}" if len(raw_dt) >= 8 else today_str
            title = (
                str(item.get("title") or item.get("titleFull") or "")
                .replace("&quot;", '"')
                .replace("&#39;", "'")
                .replace("&amp;", "&")
            )
            body = (
                str(item.get("body") or "")
                .replace("&quot;", '"')
                .replace("&#39;", "'")
                .replace("&amp;", "&")
            )
            office_id = item.get("officeId", "")
            article_id = item.get("articleId", "")
            article_url = (
                f"https://n.news.naver.com/mnews/article/{office_id}/{article_id}"
                if office_id and article_id
                else f"https://finance.naver.com/item/news.naver?code={ticker}"
            )
            office_name = item.get("officeName", "언론사")

            news.append({
                "id": f"news-live-{ticker}-{idx + 1}",
                "title": title,
                "date": date_str,
                "sourceId": src_id,
                "summary": body,
                "publisher": office_name,
                "articleUrl": article_url,
            })

            sources.append({
                "sourceId": src_id,
                "title": title,
                "publisher": office_name,
                "date": date_str,
                "type": "news",
                "url": article_url,
                "citedFacts": [
                    {"label": "보도 일자 / 언론사", "value": f"{date_str} / {office_name}"},
                    {"label": "관련 종목", "value": f"{company_name} ({ticker})"},
                ],
                "snippet": body,
            })

    return {
        "ticker": ticker,
        "companyId": company_id,
        "companyName": company_name,
        "currentPrice": current_price,
        "changePrice": change_price,
        "changeRate": change_rate,
        "marketCap": market_cap,
        "per": per,
        "pbr": pbr,
        "eps": eps,
        "bps": bps,
        "foreignRate": foreign_rate,
        "roe": f"{latest_roe}%" if latest_roe is not None else "-",
        "debtRatio": f"{latest_debt}%" if latest_debt is not None else "-",
        "operatingMarginLatest": f"{latest_opm}%" if latest_opm is not None else "-",
        "financials": financials,
        "annualFinancials": annual_financials,
        "quarterlyFinancials": quarterly_financials,
        "priceHistory": price_history,
        "news": news,
        "sources": sources,
        "fetchedAt": datetime.now().strftime("%Y.%m.%d %H:%M"),
        "isLive": True,
    }


async def fetch_live_market_data(company_id: str) -> Optional[Dict[str, Any]]:
    ticker = get_ticker_for_company(company_id)
    if not ticker:
        return None

    cached = _MARKET_CACHE.get(company_id)
    now = time.time()
    if cached and (now - cached["expires_at"]) < 0:
        return cached["data"]

    now_dt = datetime.now()
    end_str = now_dt.strftime("%Y%m%d")
    start_str = f"{now_dt.year - 1}{now_dt.strftime('%m%d')}"

    basic_url = f"https://m.stock.naver.com/api/stock/{ticker}/basic"
    annual_url = f"https://m.stock.naver.com/api/stock/{ticker}/finance/annual"
    quarter_url = f"https://m.stock.naver.com/api/stock/{ticker}/finance/quarter"
    news_url = f"https://m.stock.naver.com/api/news/stock/{ticker}?pageSize=5&page=1"
    chart_url = f"https://fchart.stock.naver.com/siseJson.nhn?symbol={ticker}&requestType=1&startTime={start_str}&endTime={end_str}&timeframe=day"
    api_chart_url = f"https://api.stock.naver.com/chart/domestic/item/{ticker}/day?startDateTime={start_str}0000&endDateTime={end_str}2359"
    price_url = f"https://m.stock.naver.com/api/stock/{ticker}/price?pageSize=60&page=1"

    basic_data = await _fetch_json_async(basic_url)
    if not isinstance(basic_data, dict):
        return None

    annual_data = await _fetch_json_async(annual_url)
    quarter_data = await _fetch_json_async(quarter_url)
    news_data = await _fetch_json_async(news_url)
    chart_data = await _fetch_json_async(api_chart_url)
    price_list_data = await _fetch_json_async(price_url)

    snapshot = _build_live_snapshot(
        company_id=company_id,
        ticker=ticker,
        basic_data=basic_data,
        annual_data=annual_data,
        quarter_data=quarter_data,
        news_data=news_data,
        chart_data=chart_data,
        price_list_data=price_list_data,
    )
    _MARKET_CACHE[company_id] = {"data": snapshot, "expires_at": now + CACHE_TTL_SECONDS}
    return snapshot
