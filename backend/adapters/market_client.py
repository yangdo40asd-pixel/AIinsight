"""
Live Market Data Client (Naver Finance Mobile API / KRX / DART aggregated adapter).
- Fixes CT-01: When net income (`당기순이익`) is missing in source data, preserves `netIncome: None`
  instead of fabricating `operatingProfit * 0.78`.
- Fixes L03 (News Relevance Filter): Filters out unrelated real-estate/apartment advertisements
  ("아파트 공급", "분양", "견본주택" 등) and tags news relevance so irrelevant articles are not
  misinterpreted as corporate facility expansion.
- Clearly labels source provenance ("네이버 금융 집계 시세·K-IFRS 재무" vs "언론사 뉴스 요약").
"""
from __future__ import annotations
import json
import re
import time
import urllib.parse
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
    "samsung-cnt": "028260",
    "doosan-robotics": "454910",
    "rainbow-robotics": "277810",
    "spg": "058610",
    "robotis": "108490",
    "sfa": "056190",
    "lg-energy": "373220",
    "lg-energy-solution": "373220",
    "samsung-sdi": "006400",
    "posco-future-m": "003670",
    "posco-futurem": "003670",
    "ecopro-bm": "247540",
    "hd-hyundai-electric": "267260",
    "ls-electric": "010120",
    "hyosung-heavy": "298040",
    "cheryong-electric": "033100",
    "hyundai-motor": "005380",
    "kia": "000270",
    "naver": "035420",
    "kakao": "035720",
    "celltrion": "068270",
    "hanwha-aerospace": "012450",
    "hyundai-rotem": "064350",
    "kb-financial": "105560",
    "shinhan-fg": "055550",
}

NAME_TO_TICKER: Dict[str, str] = {
    "삼성전자": "005930",
    "sk하이닉스": "000660",
    "하이닉스": "000660",
    "한미반도체": "042700",
    "삼성물산": "028260",
    "두산로보틱스": "454910",
    "레인보우로보틱스": "277810",
    "에스피지": "058610",
    "로보티즈": "108490",
    "에스에프에이": "056190",
    "lg에너지솔루션": "373220",
    "엘지에너지솔루션": "373220",
    "lg엔솔": "373220",
    "엘지엔솔": "373220",
    "삼성sdi": "006400",
    "포스코퓨처엠": "003670",
    "에코프로비엠": "247540",
    "에코프로": "086520",
    "엘앤에프": "066970",
    "hd현대일렉트릭": "267260",
    "현대일렉트릭": "267260",
    "ls electric": "010120",
    "ls일렉트릭": "010120",
    "효성중공업": "298040",
    "제룡전기": "033100",
    "일진전기": "103590",
    "현대차": "005380",
    "현대자동차": "005380",
    "기아": "000270",
    "네이버": "035420",
    "naver": "035420",
    "카카오": "035720",
    "셀트리온": "068270",
    "한화에어로스페이스": "012450",
    "현대로템": "064350",
    "kb금융": "105560",
    "신한지주": "055550",
    "리노공업": "058470",
    "이오테크닉스": "039030",
}

COMPANY_NAME_MAP: Dict[str, str] = {
    "samsung-elec": "삼성전자",
    "sk-hynix": "SK하이닉스",
    "hanmi-semi": "한미반도체",
    "samsung-cnt": "삼성물산",
    "doosan-robotics": "두산로보틱스",
    "rainbow-robotics": "레인보우로보틱스",
    "spg": "에스피지",
    "robotis": "로보티즈",
    "sfa": "에스에프에이",
    "lg-energy": "LG에너지솔루션",
    "lg-energy-solution": "LG에너지솔루션",
    "samsung-sdi": "삼성SDI",
    "posco-future-m": "포스코퓨처엠",
    "ecopro-bm": "에코프로비엠",
    "hd-hyundai-electric": "HD현대일렉트릭",
    "ls-electric": "LS ELECTRIC",
    "hyosung-heavy": "효성중공업",
    "cheryong-electric": "제룡전기",
    "hyundai-motor": "현대차",
    "kia": "기아",
    "naver": "NAVER",
    "kakao": "카카오",
    "celltrion": "셀트리온",
    "hanwha-aerospace": "한화에어로스페이스",
    "hyundai-rotem": "현대로템",
}

# Noise keywords to filter out real-estate ads or unrelated articles that merely mention a campus/brand name
IRRELEVANT_NEWS_KEYWORDS: List[str] = [
    "아파트", "분양", "견본주택", "모델하우스", "오피스텔", "청약", "입주자",
    "전세", "월세", "재건축", "재개발", "주상복합", "생활형숙박시설", "타운하우스",
    "부고", "인사", "오늘의 운세", "로또",
]

_MARKET_CACHE: Dict[str, Dict[str, Any]] = {}
CACHE_TTL_SECONDS = 300.0  # 5 minutes


def format_krw_100m(val_100m: Optional[float]) -> str:
    """Formats a value in 100M KRW (억 원) into a human-friendly Korean financial string."""
    if val_100m is None:
        return "-"
    abs_val = abs(val_100m)
    sign = "-" if val_100m < 0 else ""
    if abs_val >= 10000:
        trillion = abs_val / 10000.0
        return f"{sign}{trillion:,.2f}조 원" if trillion < 100 else f"{sign}{trillion:,.1f}조 원"
    return f"{sign}{round(abs_val):,}억 원"


def get_ticker_for_company(company_id_or_name: str) -> Optional[str]:
    if not company_id_or_name:
        return None
    norm = company_id_or_name.strip().lower()
    if norm in REAL_TICKER_MAP:
        return REAL_TICKER_MAP[norm]
    if norm in NAME_TO_TICKER:
        return NAME_TO_TICKER[norm]
    for name, ticker in NAME_TO_TICKER.items():
        if name in norm or norm in name:
            return ticker
    if re.match(r"^\d{6}$", norm):
        return norm
    return None


def is_real_stock(company_id_or_name: str) -> bool:
    return get_ticker_for_company(company_id_or_name) is not None


def _parse_num(val: Optional[str]) -> Optional[float]:
    if val is None or val == "-" or val == "" or val == "N/A":
        return None
    cleaned = str(val).replace(",", "").replace("%", "").replace("원", "").replace("배", "").strip()
    try:
        return float(cleaned)
    except ValueError:
        return None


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


def search_krx_stock_sync(keyword: str) -> Optional[Dict[str, str]]:
    """Searches Naver Stock Autocomplete API for a Korean listed company by name."""
    cleaned = (keyword or "").strip()
    if len(cleaned) < 2:
        return None
    url = f"https://ac.stock.naver.com/ac?q={urllib.parse.quote(cleaned)}&target=stock"
    data = _fetch_json_sync(url, timeout=2.5)
    if not isinstance(data, dict):
        return None
    for item in data.get("items") or []:
        if item.get("nationCode") == "KOR" and item.get("category") == "stock":
            code = item.get("code", "")
            name = item.get("name", "")
            market = item.get("typeCode", "KOSPI")
            if re.match(r"^\d{6}$", code) and name:
                REAL_TICKER_MAP[f"krx-{code}"] = code
                NAME_TO_TICKER[name.lower()] = code
                COMPANY_NAME_MAP[f"krx-{code}"] = name
                return {"id": f"krx-{code}", "ticker": code, "name": name, "market": market}
    return None


def is_relevant_company_news(title: str, body: str, company_name: str) -> bool:
    """Filters out unrelated real estate ads or generic noise that only tangentially mention a brand/campus."""
    combined = f"{title} {body}".lower()
    if any(noise in combined for noise in IRRELEVANT_NEWS_KEYWORDS):
        return False
    # Prefer articles that mention the company name or core corporate/financial events
    cname_lower = (company_name or "").lower()
    business_Terms = [
        "실적", "매출", "영업이익", "영업손실", "수주", "공시", "계약", "투자", "개발",
        "양산", "공급", "점유율", "목표가", "투자의견", "주가", "배당", "자사주", "합병",
        "HBM", "반도체", "배터리", "로봇", "변압기", "전력", "수출",
    ]
    if cname_lower and cname_lower in combined:
        return True
    return any(term.lower() in combined for term in business_Terms)


def _parse_financial_sheet(finance_data: Any) -> Dict[str, Any]:
    if not isinstance(finance_data, dict) or not isinstance(finance_data.get("financeInfo"), dict):
        return {"financials": [], "metrics": {}, "unitLabel": "조 원"}
    info = finance_data["financeInfo"]
    raw_titles = info.get("trTitleList") or []
    titles = [t for t in raw_titles if t.get("isConsensus") != "Y"]
    if len(titles) < 3 and raw_titles:
        titles = raw_titles

    rows = info.get("rowList") or []

    def find_row(title_keywords: List[str]) -> Optional[Dict[str, Any]]:
        for r in rows:
            t = r.get("title", "")
            if any(k == t or k in t for k in title_keywords):
                return r
        return None

    rev_row = find_row(["매출액", "영업수익"])
    op_row = find_row(["영업이익"])
    net_row = find_row(["당기순이익", "지배주주순이익"])
    opm_row = find_row(["영업이익률"])
    roe_row = find_row(["ROE"])
    debt_row = find_row(["부채비율"])

    raw_items: List[Dict[str, Any]] = []
    latest_roe: Optional[float] = None
    latest_debt: Optional[float] = None
    latest_opm: Optional[float] = None

    for t in titles:
        key = t.get("key")
        is_cons = t.get("isConsensus") == "Y"
        raw_period = str(t.get("title", "")).strip().rstrip(".")
        period = f"{raw_period}(E)" if is_cons and not raw_period.endswith("(E)") else raw_period

        rev_100m = _parse_num(rev_row.get("columns", {}).get(key, {}).get("value")) if rev_row else None
        op_100m = _parse_num(op_row.get("columns", {}).get(key, {}).get("value")) if op_row else None
        net_100m = _parse_num(net_row.get("columns", {}).get(key, {}).get("value")) if net_row else None
        opm = _parse_num(opm_row.get("columns", {}).get(key, {}).get("value")) if opm_row else None
        roe = _parse_num(roe_row.get("columns", {}).get(key, {}).get("value")) if roe_row else None
        debt = _parse_num(debt_row.get("columns", {}).get(key, {}).get("value")) if debt_row else None

        if rev_100m is not None and op_100m is not None:
            operating_margin = (
                opm
                if opm is not None
                else (round((op_100m / rev_100m) * 1000) / 10 if rev_100m != 0 else 0.0)
            )
            # CT-01 Fix: Never fabricate netIncome when net_100m is None! Keep None explicitly.
            raw_items.append({
                "period": period,
                "rev100M": rev_100m,
                "op100M": op_100m,
                "net100M": net_100m,
                "operatingMargin": operating_margin,
                "isConsensus": is_cons,
                "basis": "CFS",
            })

        if not is_cons:
            if roe is not None:
                latest_roe = roe
            if debt is not None:
                latest_debt = debt
            if opm is not None:
                latest_opm = opm

    max_rev_100m = max((abs(x["rev100M"]) for x in raw_items), default=0.0)
    use_trillion = max_rev_100m >= 5000.0
    unit_label = "조 원" if use_trillion else "억 원"

    financials: List[Dict[str, Any]] = []
    for item in raw_items:
        rev_100m = item["rev100M"]
        op_100m = item["op100M"]
        net_100m = item["net100M"]
        if use_trillion:
            rev_val = round((rev_100m / 10000.0) * 100) / 100
            op_val = round((op_100m / 10000.0) * 100) / 100
            net_val = round((net_100m / 10000.0) * 100) / 100 if net_100m is not None else None
        else:
            rev_val = round(rev_100m, 1)
            op_val = round(op_100m, 1)
            net_val = round(net_100m, 1) if net_100m is not None else None

        financials.append({
            "period": item["period"],
            "revenue": rev_val,
            "operatingProfit": op_val,
            "netIncome": net_val,
            "operatingMargin": item["operatingMargin"],
            "revenue100M": rev_100m,
            "operatingProfit100M": op_100m,
            "netIncome100M": net_100m,
            "revenueFormatted": format_krw_100m(rev_100m),
            "operatingProfitFormatted": format_krw_100m(op_100m),
            "netIncomeFormatted": format_krw_100m(net_100m) if net_100m is not None else "미공시",
            "unit": unit_label,
            "basis": item.get("basis", "CFS"),
            "isConsensus": item.get("isConsensus", False),
        })

    return {
        "financials": financials,
        "unitLabel": unit_label,
        "metrics": {"roe": latest_roe, "debtRatio": latest_debt, "opm": latest_opm},
    }


def _build_live_snapshot(
    company_id: str,
    ticker: str,
    basic_data: Dict[str, Any],
    integration_data: Any,
    annual_data: Any,
    quarter_data: Any,
    news_data: Any,
    chart_data: Any,
    price_list_data: Any,
) -> Dict[str, Any]:
    company_name = basic_data.get("stockName") or COMPANY_NAME_MAP.get(company_id, company_id)
    current_price = str(basic_data.get("closePrice", "-"))
    change_price = str(basic_data.get("compareToPreviousClosePrice", "0"))
    raw_ratio = str(basic_data.get("fluctuationsRatio", "0"))
    change_rate = (
        f"+{raw_ratio}%"
        if not raw_ratio.startswith("-") and raw_ratio != "0" and not raw_ratio.startswith("+")
        else f"{raw_ratio}%"
    )
    today_str = datetime.now().strftime("%Y.%m.%d")

    market_cap = "-"
    per = "-"
    pbr = "-"
    eps = "-"
    bps = "-"
    foreign_rate = "-"
    dividend_yield = "-"

    total_infos = []
    if isinstance(integration_data, dict) and isinstance(integration_data.get("totalInfos"), list):
        total_infos = integration_data["totalInfos"]
    elif isinstance(basic_data.get("totalInfos"), list):
        total_infos = basic_data["totalInfos"]

    for item in total_infos:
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
        elif code == "dividendYieldRatio":
            dividend_yield = val

    corp_summary = ""
    if isinstance(annual_data, dict) and isinstance(annual_data.get("corporationSummary"), dict):
        cs = annual_data["corporationSummary"]
        corp_summary = " ".join(
            str(cs.get(k, "")).strip() for k in ("comment1", "comment2", "comment3") if cs.get(k)
        ).strip()

    annual_parsed = _parse_financial_sheet(annual_data)
    quarter_parsed = _parse_financial_sheet(quarter_data)

    financials = annual_parsed["financials"][-4:] if annual_parsed["financials"] else quarter_parsed["financials"][-4:]
    annual_financials = annual_parsed["financials"]
    quarterly_financials = quarter_parsed["financials"]
    unit_label = annual_parsed.get("unitLabel") or quarter_parsed.get("unitLabel") or "조 원"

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
        for d in reversed_days:
            price_num = _parse_num(d.get("closePrice")) or 0.0
            price_history.append({
                "date": str(d.get("localTradedAt", "")).replace("-", "."),
                "closePrice": price_num,
                "openPrice": _parse_num(d.get("openPrice")) or price_num,
                "highPrice": _parse_num(d.get("highPrice")) or price_num,
                "lowPrice": _parse_num(d.get("lowPrice")) or price_num,
                "volume": int(d.get("accumulatedTradingVolume") or 0),
            })

    cited_facts = [
        {"label": "현재가 / 등락률", "value": f"{current_price}원 ({change_rate})"},
        {"label": "시가총액 / 외국인소진율", "value": f"{market_cap} / {foreign_rate}"},
        {
            "label": "밸류에이션 (PER / PBR / ROE)",
            "value": f"PER {per} / PBR {pbr} / ROE {f'{latest_roe}%' if latest_roe is not None else '-'}",
        },
    ]
    if financials:
        for f_row in financials[-3:]:
            cited_facts.append({
                "label": f"{f_row['period']} 연결 실적",
                "value": f"매출 {f_row['revenueFormatted']}, 영업손익 {f_row['operatingProfitFormatted']} (이익률 {f_row['operatingMargin']}%)",
            })

    news: List[Dict[str, Any]] = []
    sources: List[Dict[str, Any]] = [
        {
            "sourceId": f"src-live-naver-fin-{ticker}",
            "title": f"{company_name}({ticker}) K-IFRS 재무제표 및 시세",
            "shortLabel": f"{company_name} · 재무/시세 ({today_str})",
            "companyName": company_name,
            "publisher": "네이버 금융 집계 (KRX 시세 · FnGuide/DART 연결재무)",
            "date": today_str,
            "type": "financial_statement",
            "url": f"https://finance.naver.com/item/main.naver?code={ticker}",
            "citedFacts": cited_facts,
            "formula": "매출·영업이익 증감률(%) = ((당기 - 전기) ÷ |전기|) × 100, 영업이익률(%) = (영업이익 ÷ 매출액) × 100",
            "snippet": corp_summary or f"{company_name}({ticker})의 네이버 금융 집계 거래소 시세 및 최근 결산/분기 연결 재무제표입니다.",
        }
    ]

    if isinstance(news_data, list):
        for idx, cluster in enumerate(news_data):
            if len(news) >= 4:
                break
            items = cluster.get("items") or []
            item = items[0] if items else (cluster if isinstance(cluster, dict) and cluster.get("title") else None)
            if not item:
                continue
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
            # L03 Fix: Skip unrelated real-estate/apartment advertisements or tangential noise
            if not is_relevant_company_news(title, body, company_name):
                continue

            src_id = f"src-live-news-{ticker}-{len(news) + 1}"
            office_id = item.get("officeId", "")
            article_id = item.get("articleId", "")
            article_url = (
                f"https://n.news.naver.com/mnews/article/{office_id}/{article_id}"
                if office_id and article_id
                else f"https://finance.naver.com/item/news.naver?code={ticker}"
            )
            office_name = item.get("officeName", "언론사")
            short_title = title[:18] + "…" if len(title) > 18 else title

            news.append({
                "id": f"news-live-{ticker}-{len(news) + 1}",
                "title": title,
                "date": date_str,
                "sourceId": src_id,
                "summary": body,
                "publisher": office_name,
                "articleUrl": article_url,
                "companyName": company_name,
            })

            sources.append({
                "sourceId": src_id,
                "title": title,
                "shortLabel": f"{company_name} 뉴스 · {office_name} ({date_str})",
                "companyName": company_name,
                "publisher": f"{office_name} (뉴스 요약)",
                "date": date_str,
                "type": "news",
                "url": article_url,
                "citedFacts": [
                    {"label": "보도 일자 / 언론사", "value": f"{date_str} / {office_name}"},
                    {"label": "기사 제목", "value": short_title},
                    {"label": "주의사항", "value": "뉴스 검색 요약본(snippet)이며 원문 전체나 확정 공시가 아닐 수 있습니다."},
                ],
                "snippet": body,
            })

    # Detect PER distortion (e.g., PER > 100 or negative ROE/deficit)
    per_num = _parse_num(per)
    per_warning = None
    if per_num is not None and per_num >= 80:
        per_warning = (
            f"현재 PER({per})은 최근 순이익 급감(또는 일시적 비용 반영)에 따른 분모(EPS) 축소 영향으로 높게 산출된 수치이므로, "
            "단순 배수만으로 과대평가를 단정하지 말고 영업이익 회복 추이와 PBR을 함께 비교해야 합니다."
        )
    elif per in ("-", "N/A") or (latest_roe is not None and latest_roe < 0):
        per_warning = (
            "최근 당기순손실(적자) 구간으로 인해 PER 산출이 제한되므로, 매출 성장률과 적자 축소(BEP 전환) 추이를 중심으로 살펴봐야 합니다."
        )

    return {
        "ticker": ticker,
        "companyId": company_id,
        "companyName": company_name,
        "corporationSummary": corp_summary,
        "currentPrice": current_price,
        "changePrice": change_price,
        "changeRate": change_rate,
        "marketCap": market_cap,
        "per": per,
        "pbr": pbr,
        "eps": eps,
        "bps": bps,
        "foreignRate": foreign_rate,
        "dividendYield": dividend_yield,
        "roe": f"{latest_roe}%" if latest_roe is not None else "-",
        "debtRatio": f"{latest_debt}%" if latest_debt is not None else "-",
        "operatingMarginLatest": f"{latest_opm}%" if latest_opm is not None else "-",
        "perWarning": per_warning,
        "unitLabel": unit_label,
        "financials": financials,
        "annualFinancials": annual_financials,
        "quarterlyFinancials": quarterly_financials,
        "priceHistory": price_history,
        "news": news,
        "sources": sources,
        "fetchedAt": datetime.now().strftime("%Y.%m.%d %H:%M"),
        "isLive": True,
    }


async def fetch_live_market_data(company_id: str, company_name: str = "") -> Optional[Dict[str, Any]]:
    ticker = get_ticker_for_company(company_id) or get_ticker_for_company(company_name)
    if not ticker:
        return None

    cached = _MARKET_CACHE.get(ticker)
    now = time.time()
    if cached and now < cached["expires_at"]:
        return cached["data"]

    now_dt = datetime.now()
    end_str = now_dt.strftime("%Y%m%d")
    start_str = f"{now_dt.year - 1}{now_dt.strftime('%m%d')}"

    basic_url = f"https://m.stock.naver.com/api/stock/{ticker}/basic"
    integration_url = f"https://m.stock.naver.com/api/stock/{ticker}/integration"
    annual_url = f"https://m.stock.naver.com/api/stock/{ticker}/finance/annual"
    quarter_url = f"https://m.stock.naver.com/api/stock/{ticker}/finance/quarter"
    news_url = f"https://m.stock.naver.com/api/news/stock/{ticker}?pageSize=8&page=1"
    api_chart_url = f"https://api.stock.naver.com/chart/domestic/item/{ticker}/day?startDateTime={start_str}0000&endDateTime={end_str}2359"
    price_url = f"https://m.stock.naver.com/api/stock/{ticker}/price?pageSize=60&page=1"

    basic_data = await _fetch_json_async(basic_url)
    if not isinstance(basic_data, dict):
        return None

    integration_data = await _fetch_json_async(integration_url)
    annual_data = await _fetch_json_async(annual_url)
    quarter_data = await _fetch_json_async(quarter_url)
    news_data = await _fetch_json_async(news_url)
    chart_data = await _fetch_json_async(api_chart_url)
    price_list_data = await _fetch_json_async(price_url)

    snapshot = _build_live_snapshot(
        company_id=company_id,
        ticker=ticker,
        basic_data=basic_data,
        integration_data=integration_data,
        annual_data=annual_data,
        quarter_data=quarter_data,
        news_data=news_data,
        chart_data=chart_data,
        price_list_data=price_list_data,
    )
    _MARKET_CACHE[ticker] = {"data": snapshot, "expires_at": now + CACHE_TTL_SECONDS}
    return snapshot
