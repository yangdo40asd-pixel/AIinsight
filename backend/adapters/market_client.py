"""
Live Market Data Client (Naver Finance Mobile API aggregated adapter).
- Fixes CT-01: When net income (`당기순이익`) is missing in source data, preserves `netIncome: None`
  instead of fabricating `operatingProfit * 0.78`.
- Fixes L03 (News Relevance Filter): Filters out unrelated real-estate/apartment advertisements
  ("아파트 공급", "분양", "견본주택" 등) and tags news relevance so irrelevant articles are not
  misinterpreted as corporate facility expansion.
- Clearly labels source provenance ("네이버 금융 집계 시세·K-IFRS 재무" vs "언론사 뉴스 요약").
"""
from __future__ import annotations
import asyncio
import json
import math
import re
import time
import urllib.parse
import urllib.request
from contextlib import AsyncExitStack
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional
from backend.adapters.financial_basis import resolve_financial_basis
from backend.adapters.dart_basis import apply_dart_basis, fetch_annual_basis
from backend.core.time import KST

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
    "leeno-industrial": "058470",
    "eo-technics": "039030",
    "isu-petasys": "007660",
    "hana-micron": "067310",
    "doosan-robotics": "454910",
    "rainbow-robotics": "277810",
    "spg": "058610",
    "robotis": "108490",
    "sfa": "056190",
    "yuil-robotics": "388720",
    "hyundai-movex": "319400",
    "t-robotics": "117730",
    "lg-energy": "373220",
    "lg-energy-solution": "373220",
    "samsung-sdi": "006400",
    "posco-future-m": "003670",
    "posco-futurem": "003670",
    "ecopro-bm": "247540",
    "l-and-f": "066970",
    "ecopro": "086520",
    "sk-innovation": "096770",
    "lotte-energy-materials": "020150",
    "hd-hyundai-electric": "267260",
    "ls-electric": "010120",
    "hyosung-heavy": "298040",
    "cheryong-electric": "033100",
    "iljin-electric": "103590",
    "daehan-electric-wire": "001440",
    "ls-corp": "006260",
    "sanil-electric": "062040",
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
    "리노공업": "058470",
    "이오테크닉스": "039030",
    "이수페타시스": "007660",
    "하나마이크론": "067310",
    "두산로보틱스": "454910",
    "레인보우로보틱스": "277810",
    "에스피지": "058610",
    "로보티즈": "108490",
    "에스에프에이": "056190",
    "유일로보틱스": "388720",
    "현대무벡스": "319400",
    "티로보틱스": "117730",
    "lg에너지솔루션": "373220",
    "엘지에너지솔루션": "373220",
    "lg엔솔": "373220",
    "엘지엔솔": "373220",
    "삼성sdi": "006400",
    "포스코퓨처엠": "003670",
    "에코프로비엠": "247540",
    "에코프로": "086520",
    "엘앤에프": "066970",
    "sk이노베이션": "096770",
    "롯데에너지머티리얼즈": "020150",
    "hd현대일렉트릭": "267260",
    "현대일렉트릭": "267260",
    "ls electric": "010120",
    "ls일렉트릭": "010120",
    "효성중공업": "298040",
    "제룡전기": "033100",
    "일진전기": "103590",
    "대한전선": "001440",
    "산일전기": "062040",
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
}

COMPANY_NAME_MAP: Dict[str, str] = {
    "samsung-elec": "삼성전자",
    "sk-hynix": "SK하이닉스",
    "hanmi-semi": "한미반도체",
    "samsung-cnt": "삼성물산",
    "leeno-industrial": "리노공업",
    "eo-technics": "이오테크닉스",
    "isu-petasys": "이수페타시스",
    "hana-micron": "하나마이크론",
    "doosan-robotics": "두산로보틱스",
    "rainbow-robotics": "레인보우로보틱스",
    "spg": "에스피지",
    "robotis": "로보티즈",
    "sfa": "에스에프에이",
    "yuil-robotics": "유일로보틱스",
    "hyundai-movex": "현대무벡스",
    "t-robotics": "티로보틱스",
    "lg-energy": "LG에너지솔루션",
    "lg-energy-solution": "LG에너지솔루션",
    "samsung-sdi": "삼성SDI",
    "posco-future-m": "포스코퓨처엠",
    "ecopro-bm": "에코프로비엠",
    "l-and-f": "엘앤에프",
    "ecopro": "에코프로",
    "sk-innovation": "SK이노베이션",
    "lotte-energy-materials": "롯데에너지머티리얼즈",
    "hd-hyundai-electric": "HD현대일렉트릭",
    "ls-electric": "LS ELECTRIC",
    "hyosung-heavy": "효성중공업",
    "cheryong-electric": "제룡전기",
    "iljin-electric": "일진전기",
    "daehan-electric-wire": "대한전선",
    "ls-corp": "LS",
    "sanil-electric": "산일전기",
    "hyundai-motor": "현대차",
    "kia": "기아",
    "naver": "NAVER",
    "kakao": "카카오",
    "celltrion": "셀트리온",
    "hanwha-aerospace": "한화에어로스페이스",
    "hyundai-rotem": "현대로템",
}

# Noise keywords to filter out real-estate ads or unrelated articles that merely mention a campus/brand name
HOUSING_NEWS_KEYWORDS: List[str] = [
    "아파트", "분양", "견본주택", "모델하우스", "오피스텔", "청약", "입주자",
    "전세", "월세", "재건축", "재개발", "주상복합", "생활형숙박시설", "타운하우스",
]

_MARKET_CACHE: Dict[str, Dict[str, Any]] = {}
_COMPANY_NEWS_CACHE: dict[str, tuple[float, list[dict], list[dict]]] = {}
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
    krx_match = re.fullmatch(r"krx-(\d{6})", norm)
    if krx_match:
        return krx_match.group(1)
    if re.fullmatch(r"\d{6}", norm):
        return norm
    for name, ticker in NAME_TO_TICKER.items():
        if name in norm or norm in name:
            return ticker
    return None


def is_real_stock(company_id_or_name: str) -> bool:
    return get_ticker_for_company(company_id_or_name) is not None


def _parse_num(val: Optional[str]) -> Optional[float]:
    if val is None or val == "-" or val == "" or val == "N/A":
        return None
    cleaned = str(val).replace(",", "").replace("%", "").replace("원", "").replace("배", "").strip()
    try:
        number = float(cleaned)
        return number if math.isfinite(number) else None
    except ValueError:
        return None


def quote_change_fields(quote: Dict[str, Any]) -> Dict[str, Any]:
    """Validate daily changes independently of a successfully collected price.

    Keep provider display values (including a genuine zero) and use a neutral
    direction whenever either change field is missing or not a finite number.
    """
    amount = _parse_num(quote.get("changePrice"))
    rate = _parse_num(quote.get("changeRate"))
    direction = 0 if amount is None or rate is None else (1 if rate > 0 else -1 if rate < 0 else 0)
    return {
        "changePrice": quote.get("changePrice") if amount is not None else None,
        "changeRate": quote.get("changeRate") if rate is not None else None,
        "direction": direction,
    }


def _price_history_row(day: Any, date: str) -> Optional[Dict[str, Any]]:
    """Ignore unusable closes without replacing missing OHLC values by zero."""
    if not isinstance(day, dict):
        return None
    close = _parse_num(day.get("closePrice"))
    if close is None:
        return None
    volume = _parse_num(day.get("accumulatedTradingVolume"))
    return {
        "date": date,
        "closePrice": close,
        "openPrice": _parse_num(day.get("openPrice")),
        "highPrice": _parse_num(day.get("highPrice")),
        "lowPrice": _parse_num(day.get("lowPrice")),
        "volume": int(volume) if volume is not None else None,
    }


def _quote_session_label(basic_data: Dict[str, Any], current_price: str, history: Any) -> str:
    current = _parse_num(current_price)
    if current is None or current <= 0:
        return "조회 시세"
    market_status = str(basic_data.get("marketStatus") or "").upper()
    extended = basic_data.get("overMarketPriceInfo") or {}
    session = str(extended.get("tradingSessionType") or extended.get("marketSessionType") or "")
    session = session.replace("_", "").lower()
    extended_price = _parse_num(extended.get("overPrice"))
    if session == "aftermarket" and extended_price == current:
        try:
            traded_on = datetime.fromisoformat(str(extended.get("localTradedAt") or "")).date()
        except ValueError:
            return "시간외 시세"
        return f"{traded_on.month}월 {traded_on.day}일 시간외 시세"
    if market_status == "OPEN":
        return "장중 시세"
    if market_status not in {"CLOSE", "CLOSED"}:
        return "조회 시세"

    today = datetime.now().date()
    dated_prices = []
    for row in history if isinstance(history, list) else ():
        close = _parse_num(row.get("closePrice")) if isinstance(row, dict) else None
        if close is None or close <= 0:
            continue
        try:
            traded_on = datetime.fromisoformat(str(row.get("localTradedAt", ""))).date()
        except ValueError:
            continue
        if traded_on <= today:
            dated_prices.append((traded_on, close))
    latest = max(dated_prices, key=lambda item: item[0], default=None)
    if latest and latest[1] == current:
        return f"{latest[0].month}월 {latest[0].day}일 종가"
    return "장 마감 시세"


def _reported_amount_precision_100m(value: Any) -> Optional[float]:
    """Report the provider's displayed increment without rounding its value."""
    if _parse_num(value) is None:
        return None
    cleaned = str(value).replace(',', '').replace('%', '').replace('원', '').replace('배', '').strip()
    try:
        number = Decimal(cleaned)
        precision = float(Decimal(1).scaleb(number.as_tuple().exponent))
        return precision if math.isfinite(precision) and precision > 0 else None
    except (InvalidOperation, ValueError, OverflowError):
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


async def _fetch_json_async(url: str, timeout: float = 3.5, *, client: Optional[Any] = None) -> Optional[Any]:
    if HAS_HTTPX:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept": "application/json",
        }
        try:
            if client is None:
                async with httpx.AsyncClient(timeout=timeout) as single_request:
                    resp = await single_request.get(url, headers=headers)
            else:
                resp = await client.get(url, headers=headers, timeout=timeout)
            if resp.status_code == 200:
                return resp.json()
        except Exception:
            return None
    return await asyncio.to_thread(_fetch_json_sync, url, timeout=timeout)


def _normalize_krx_key(name: str) -> str:
    return re.sub(r"\s+|㈜|\(주\)|주식회사", "", (name or "")).casefold()


def _pick_best_krx_item(data: Any, cleaned: str) -> Optional[Dict[str, str]]:
    if not isinstance(data, dict):
        return None
    target_key = _normalize_krx_key(cleaned)
    is_ticker_query = bool(re.fullmatch(r"\d{6}", cleaned))
    candidates: List[tuple[int, Dict[str, str]]] = []
    for idx, item in enumerate(data.get("items") or []):
        if not isinstance(item, dict):
            continue
        if item.get("nationCode") != "KOR" or item.get("category") != "stock":
            continue
        code = str(item.get("code") or "").strip()
        name = str(item.get("name") or "").strip()
        market = str(item.get("typeCode") or "KOSPI").strip()
        if not re.fullmatch(r"\d{6}", code) or not name:
            continue
        if is_ticker_query:
            if code != cleaned:
                continue
            priority = 0
        else:
            name_key = _normalize_krx_key(name)
            is_preferred = bool(re.search(r"(?:우|우B|우C|1우|2우B|3우B)$", name)) and not re.search(
                r"(?:우|우B|우C|1우|2우B|3우B)$", cleaned
            )
            is_spac_or_etf = any(tag in name.upper() for tag in ("스팩", "ETF", "ETN", "리츠")) and not any(
                tag in cleaned.upper() for tag in ("스팩", "ETF", "ETN", "리츠")
            )
            if name_key == target_key:
                priority = 0
            elif name_key.startswith(target_key) and not is_preferred and not is_spac_or_etf:
                priority = 1
            elif target_key in name_key and not is_preferred and not is_spac_or_etf:
                priority = 2
            elif not is_preferred and not is_spac_or_etf:
                priority = 3
            else:
                priority = 10
        candidates.append((priority * 100 + idx, {
            "id": f"krx-{code}",
            "ticker": code,
            "name": name,
            "market": market,
        }))
    if not candidates:
        return None
    candidates.sort(key=lambda pair: pair[0])
    chosen = candidates[0][1]
    code = chosen["ticker"]
    name = chosen["name"]
    REAL_TICKER_MAP[f"krx-{code}"] = code
    NAME_TO_TICKER[name.lower()] = code
    COMPANY_NAME_MAP[f"krx-{code}"] = name
    return chosen


def search_krx_stock_sync(keyword: str) -> Optional[Dict[str, str]]:
    """Searches Naver Stock Autocomplete API for a Korean listed company by name or 6-digit ticker."""
    cleaned = (keyword or "").strip()
    if len(cleaned) < 2:
        return None
    url = f"https://ac.stock.naver.com/ac?q={urllib.parse.quote(cleaned)}&target=stock"
    data = _fetch_json_sync(url, timeout=2.5)
    return _pick_best_krx_item(data, cleaned)


async def search_krx_stock(keyword: str) -> Optional[Dict[str, str]]:
    """Async Naver Stock Autocomplete lookup for any Korean listed company (KOSPI/KOSDAQ)."""
    cleaned = (keyword or "").strip()
    if len(cleaned) < 2:
        return None
    url = f"https://ac.stock.naver.com/ac?q={urllib.parse.quote(cleaned)}&target=stock"
    data = await _fetch_json_async(url, timeout=3.0)
    return _pick_best_krx_item(data, cleaned)


COMPANY_NEWS_ALIASES: Dict[str, List[str]] = {
    "삼성전자": ["삼성전자", "삼전"],
    "sk하이닉스": ["sk하이닉스", "하이닉스"],
    "한미반도체": ["한미반도체"],
    "리노공업": ["리노공업"],
    "이오테크닉스": ["이오테크닉스"],
    "이수페타시스": ["이수페타시스"],
    "하나마이크론": ["하나마이크론"],
    "두산로보틱스": ["두산로보틱스", "두산로봇"],
    "레인보우로보틱스": ["레인보우로보틱스", "레인보우로봇"],
    "에스피지": ["에스피지", "spg"],
    "로보티즈": ["로보티즈"],
    "에스에프에이": ["에스에프에이", "sfa"],
    "유일로보틱스": ["유일로보틱스"],
    "현대무벡스": ["현대무벡스"],
    "티로보틱스": ["티로보틱스"],
    "lg에너지솔루션": ["lg에너지솔루션", "엘지에너지솔루션", "lg엔솔", "엘지엔솔"],
    "삼성sdi": ["삼성sdi"],
    "포스코퓨처엠": ["포스코퓨처엠", "퓨처엠"],
    "에코프로비엠": ["에코프로비엠"],
    "엘앤에프": ["엘앤에프", "l&f"],
    "에코프로": ["에코프로"],
    "sk이노베이션": ["sk이노베이션", "sk이노"],
    "롯데에너지머티리얼즈": ["롯데에너지머티리얼즈"],
    "hd현대일렉트릭": ["hd현대일렉트릭", "현대일렉트릭", "현대일렉"],
    "ls electric": ["ls electric", "ls일렉트릭", "ls일렉", "엘에스일렉트릭"],
    "ls일렉트릭": ["ls electric", "ls일렉트릭", "ls일렉", "엘에스일렉트릭"],
    "효성중공업": ["효성중공업"],
    "제룡전기": ["제룡전기"],
    "일진전기": ["일진전기"],
    "대한전선": ["대한전선"],
    "산일전기": ["산일전기"],
}


def _company_alias_candidates(company_name: str) -> List[str]:
    cname = re.sub(r"\s+", "", (company_name or "").lower())
    if not cname:
        return []
    aliases = [cname]
    for key, vals in COMPANY_NEWS_ALIASES.items():
        norm_key = re.sub(r"\s+", "", key.lower())
        norm_vals = [re.sub(r"\s+", "", v.lower()) for v in vals]
        if cname == norm_key or cname in norm_vals:
            for nv in norm_vals:
                if nv and nv not in aliases:
                    aliases.append(nv)
    return aliases


def is_relevant_company_news(title: str, body: str, company_name: str) -> bool:
    """Require a company or official alias reference, while retaining its genuine housing business news."""
    combined = f"{title} {body}".lower()
    compact = re.sub(r"\s+", "", combined)
    aliases = _company_alias_candidates(company_name)
    if not aliases or not any(alias in compact for alias in aliases):
        return False

    housing_noise = any(noise in combined for noise in HOUSING_NEWS_KEYWORDS)
    if housing_noise:
        title_compact = re.sub(r"\s+", "", (title or "").lower())
        corporate_actions = ("수주", "공급계약", "공사계약", "실적", "매출", "영업이익", "공시")
        # A nearby apartment advertisement is not Samsung's factory expansion;
        # Samsung C&T winning an apartment construction contract is company news.
        if not (any(alias in title_compact for alias in aliases) and any(term in title for term in corporate_actions)):
            return False
    return not any(noise in combined for noise in ("오늘의 운세", "로또"))


def _is_clean_stock_feed_article(title: str, body: str, company_name: str) -> bool:
    """Fallback check for Naver stock-specific news feed when headline uses sector/group shorthand."""
    combined = f"{title} {body}".lower()
    if not title or any(noise in combined for noise in ("오늘의 운세", "로또")):
        return False
    if any(noise in combined for noise in HOUSING_NEWS_KEYWORDS):
        return False
    compact = re.sub(r"\s+", "", combined)
    own_aliases = set(_company_alias_candidates(company_name))
    # Do not accept an article that explicitly names a different known company without naming this company
    for other_key, other_vals in COMPANY_NEWS_ALIASES.items():
        norm_other_vals = {re.sub(r"\s+", "", v.lower()) for v in other_vals}
        if norm_other_vals & own_aliases:
            continue
        if any(ov in compact for ov in norm_other_vals if len(ov) >= 3):
            return False
    return True


def _parse_financial_sheet(finance_data: Any, period_type: Optional[str] = None,
                           source_context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    if not isinstance(finance_data, dict) or not isinstance(finance_data.get("financeInfo"), dict):
        return {"financials": [], "metrics": {}, "unitLabel": "조 원"}
    info = finance_data["financeInfo"]
    raw_titles = info.get("trTitleList") or []
    titles = raw_titles

    rows = info.get("rowList") or []

    def find_row(title_keywords: List[str]) -> Optional[Dict[str, Any]]:
        for keyword in title_keywords:
            for r in rows:
                if str(r.get("title", "")).strip() == keyword:
                    return r
        for r in rows:
            t = r.get("title", "")
            if any(re.fullmatch(re.escape(k) + r"\s*(?:\([^)]*\)|\[[^]]*\])", t) for k in title_keywords):
                return r
        return None

    rev_row = find_row(["매출액", "영업수익"])
    op_row = find_row(["영업이익", "영업이익(손실)"])
    net_row = find_row(["당기순이익", "당기순이익(손실)", "지배주주순이익"])
    ctrl_net_row = find_row(["지배주주순이익", "지배주주귀속순이익", "당기순이익(지배)"])
    opm_row = find_row(["영업이익률"])
    roe_row = find_row(["ROE"])
    debt_row = find_row(["부채비율"])

    raw_items: List[Dict[str, Any]] = []
    latest_roe: Optional[float] = None
    latest_debt: Optional[float] = None
    latest_opm: Optional[float] = None

    for column_index, t in enumerate(titles):
        key = t.get("key")
        is_cons = t.get("isConsensus") == "Y"
        raw_period = str(t.get("title", "")).strip().rstrip(".")
        period = f"{raw_period}(E)" if is_cons and not raw_period.endswith("(E)") else raw_period
        resolved_basis = resolve_financial_basis(finance_data, t, source_context, column_index)
        basis_evidence = resolved_basis['basisEvidence']
        basis_evidence.update(period=period, periodType=period_type or 'unknown')

        raw_revenue = rev_row.get("columns", {}).get(key, {}).get("value") if rev_row else None
        raw_profit = op_row.get("columns", {}).get(key, {}).get("value") if op_row else None
        raw_net = net_row.get("columns", {}).get(key, {}).get("value") if net_row else None
        raw_ctrl_net = ctrl_net_row.get("columns", {}).get(key, {}).get("value") if ctrl_net_row else None
        rev_100m, op_100m, net_100m, ctrl_net_100m = (
            _parse_num(value) for value in (raw_revenue, raw_profit, raw_net, raw_ctrl_net)
        )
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
                "ctrlNet100M": ctrl_net_100m,
                "operatingMargin": operating_margin,
                "isConsensus": is_cons,
                "basis": resolved_basis['basis'],
                "basisEvidence": basis_evidence,
                "amountPrecision100M": {
                    'revenue': _reported_amount_precision_100m(raw_revenue),
                    'operatingProfit': _reported_amount_precision_100m(raw_profit),
                    'netIncome': _reported_amount_precision_100m(raw_net),
                },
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
        ctrl_net_100m = item.get("ctrlNet100M")
        if use_trillion:
            rev_val = round((rev_100m / 10000.0) * 100) / 100
            op_val = round((op_100m / 10000.0) * 100) / 100
            net_val = round((net_100m / 10000.0) * 100) / 100 if net_100m is not None else None
        else:
            rev_val = round(rev_100m, 1)
            op_val = round(op_100m, 1)
            net_val = round(net_100m, 1) if net_100m is not None else None

        row_dict: Dict[str, Any] = {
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
            "netIncomeFormatted": format_krw_100m(net_100m) if net_100m is not None else "자료 없음",
            "unit": unit_label,
            "basis": item["basis"],
            "companyId": (source_context or {}).get('companyId'),
            "sourceId": (source_context or {}).get('sourceId'),
            "basisEvidence": item['basisEvidence'],
            "amountPrecision100M": item['amountPrecision100M'],
            "isConsensus": item.get("isConsensus", False),
            "kind": "consensus" if item.get("isConsensus") else "actual",
            "periodType": period_type or "unknown",
            "currency": "KRW",
        }
        if ctrl_net_100m is not None:
            row_dict["controllingNetIncome100M"] = ctrl_net_100m
            row_dict["controllingNetIncomeFormatted"] = format_krw_100m(ctrl_net_100m)
        financials.append(row_dict)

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
    current_price = str(basic_data["closePrice"]) if _parse_num(basic_data.get("closePrice")) is not None else "-"
    quote_label = _quote_session_label(basic_data, current_price, price_list_data)
    change_price = str(basic_data["compareToPreviousClosePrice"]) if _parse_num(basic_data.get("compareToPreviousClosePrice")) is not None else "-"
    ratio = basic_data.get("fluctuationsRatio")
    raw_ratio = str(ratio) if _parse_num(ratio) is not None else "-"
    change_rate = (
        f"+{raw_ratio}%"
        if raw_ratio != "-" and not raw_ratio.startswith("-") and raw_ratio != "0" and not raw_ratio.startswith("+")
        else (f"{raw_ratio}%" if raw_ratio != "-" else "-")
    )
    today_str = datetime.now().strftime("%Y.%m.%d")

    market_cap = "-"
    per = "-"
    pbr = "-"
    eps = "-"
    bps = "-"
    cns_per = "-"
    cns_eps = "-"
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
        elif code == "cnsPer":
            cns_per = val
        elif code == "cnsEps":
            cns_eps = val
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

    financial_source_id = f"src-live-naver-fin-{ticker}"
    annual_url = f"https://m.stock.naver.com/api/stock/{ticker}/finance/annual"
    quarter_url = f"https://m.stock.naver.com/api/stock/{ticker}/finance/quarter"
    source_context = {'companyId': company_id, 'ticker': ticker, 'sourceId': financial_source_id}
    annual_parsed = _parse_financial_sheet(annual_data, "annual", dict(source_context, url=annual_url))
    quarter_parsed = _parse_financial_sheet(quarter_data, "quarter", dict(source_context, url=quarter_url))

    annual_financials = annual_parsed["financials"]
    quarterly_financials = quarter_parsed["financials"]
    annual_confirmed = [row for row in annual_financials if not row.get("isConsensus")]
    quarter_confirmed = [row for row in quarterly_financials if not row.get("isConsensus")]
    financials = (annual_confirmed or quarter_confirmed)[-4:]
    unit_label = (annual_parsed if annual_confirmed else quarter_parsed).get("unitLabel") or "조 원"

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
            if not isinstance(d, dict):
                continue
            raw_date = str(d.get("localDate", ""))
            formatted_date = (
                f"{raw_date[0:4]}.{raw_date[4:6]}.{raw_date[6:8]}"
                if len(raw_date) == 8
                else raw_date
            )
            row = _price_history_row(d, formatted_date)
            if row is not None:
                price_history.append(row)
    if not price_history and isinstance(price_list_data, list):
        reversed_days = list(reversed(price_list_data[:30]))
        for d in reversed_days:
            if not isinstance(d, dict):
                continue
            row = _price_history_row(d, str(d.get("localTradedAt", "")).replace("-", "."))
            if row is not None:
                price_history.append(row)

    # 3-Stage PER Valuation Branching (계획02 D01)
    per_num = _parse_num(per)
    eps_num = _parse_num(eps)
    price_num = _parse_num(current_price)
    cns_per_num = _parse_num(cns_per)
    latest_fin = financials[-1] if financials else {}
    latest_ctrl_net = latest_fin.get("controllingNetIncome100M")
    latest_net = latest_fin.get("netIncome100M")
    latest_op = latest_fin.get("operatingProfit100M")

    per_display = per
    per_warning = None
    if per_num is not None and per_num >= 80:
        per_warning = (
            f"PER({per})이 높은 이유는 이 값만으로 확인되지 않습니다. 이익 감소나 일회성 손익의 영향이 있을 수 있으므로 "
            "산정 이익과 비교 기준을 확인해야 하며 배수만으로 과대평가를 단정하지 않습니다."
        )
    elif per_num is None:
        is_deficit_eps = (
            (eps_num is not None and eps_num < 0)
            or (latest_roe is not None and latest_roe < 0)
            or (latest_ctrl_net is not None and latest_ctrl_net < 0)
            or (latest_net is not None and latest_net < 0)
        )
        if is_deficit_eps:
            per_display = "미산출(적자)"
            cns_note = f" (추정 PER {cns_per} 참고)" if cns_per_num is not None else ""
            if latest_op is not None and latest_op > 0:
                ctrl_txt = (
                    f"지배주주순손실({latest_fin.get('controllingNetIncomeFormatted')})"
                    if latest_ctrl_net is not None and latest_ctrl_net < 0
                    else f"당기순손실(EPS {eps})"
                )
                per_warning = (
                    f"최근 결산 영업이익은 흑자({latest_fin.get('operatingProfitFormatted')})이나, "
                    f"{ctrl_txt} 및 ROE({latest_roe}%) 적자로 인해 확정 PER은 산출되지 않습니다(미산출). "
                    f"따라서 PBR({pbr})과 영업이익 추이를 중심으로 밸류에이션을 해석해야 합니다{cns_note}."
                )
            else:
                per_warning = (
                    f"최근 결산 기준 순손실(EPS {eps}, ROE {f'{latest_roe}%' if latest_roe is not None else '-'})로 인해 "
                    f"확정 PER은 산출되지 않습니다(미산출). PBR({pbr}) 및 손익 개선 추이를 함께 확인해야 합니다{cns_note}."
                )
        elif eps_num is not None and eps_num > 0 and price_num is not None and price_num > 0:
            calc_per = round(price_num / eps_num, 2)
            per = f"{calc_per}배"
            per_display = f"{calc_per}배(산출)"
            per_warning = f"확정 EPS({eps}) 대비 현재가({current_price}원) 기준 산출 PER은 약 {calc_per}배입니다."
        else:
            per_display = "미제공"
            per_warning = (
                "제공 자료에서 PER을 확인하지 못했습니다. 이 결측만으로 적자 여부나 원인을 판단하지 않습니다."
            )

    cited_facts = [
        {"label": f"{quote_label} / 등락률", "value": f"{current_price}원 ({change_rate})" if _parse_num(current_price) is not None else "현재가 미확인"},
        {"label": "시가총액 / 외국인소진율", "value": f"{market_cap} / {foreign_rate}"},
        {
            "label": "밸류에이션 (PER / PBR / ROE)",
            "value": f"PER {per_display} / PBR {pbr} / ROE {f'{latest_roe}%' if latest_roe is not None else '-'}",
        },
    ]
    if financials:
        for f_row in financials[-3:]:
            cited_facts.append({
                "label": f"{f_row['period']} 재무 수치 ({'추정' if f_row.get('isConsensus') else '확정'})",
                "value": f"매출 {f_row['revenueFormatted']}, 영업손익 {f_row['operatingProfitFormatted']} (이익률 {f_row['operatingMargin']}%)",
            })

    sources: List[Dict[str, Any]] = [
        {
            "sourceId": financial_source_id,
            "companyId": company_id,
            "title": f"{company_name}({ticker}) 네이버 집계 재무 및 시세",
            "shortLabel": f"{company_name} · 재무/시세 ({today_str})",
            "companyName": company_name,
            "publisher": "네이버 금융 집계",
            "date": today_str,
            "type": "financial_statement",
            "url": f"https://finance.naver.com/item/main.naver?code={ticker}",
            "dataEndpoints": {'annual': annual_url, 'quarter': quarter_url},
            "citedFacts": cited_facts,
            "formula": "매출·영업이익 증감률(%) = ((당기 - 전기) ÷ |전기|) × 100, 영업이익률(%) = (영업이익 ÷ 매출액) × 100",
            "snippet": corp_summary or f"{company_name}({ticker})의 네이버 금융 집계 시세 및 재무 자료입니다. 회계 기준은 각 재무 행의 확인 상태를 따릅니다.",
        }
    ]

    news, news_sources = _parse_company_news(news_data, ticker, company_name)
    sources.extend(news_sources)

    quote_available = _parse_num(current_price) is not None and (_parse_num(current_price) or 0) > 0
    section_status = {
        "quote": "ok" if quote_available else "missing",
        "annualFinancials": "ok" if bool(annual_financials) else "missing",
        "quarterlyFinancials": "ok" if bool(quarterly_financials) else "missing",
        "financials": "ok" if bool(financials) else "missing",
        "news": "ok" if bool(news) else "missing",
        "priceHistory": "ok" if bool(price_history) else "missing",
    }

    return {
        "ticker": ticker,
        "companyId": company_id,
        "companyName": company_name,
        "corporationSummary": corp_summary,
        "currentPrice": current_price if quote_available else "-",
        "quoteLabel": quote_label,
        "changePrice": change_price if quote_available else "-",
        "changeRate": change_rate if quote_available else "-",
        "marketCap": market_cap,
        "per": per,
        "perDisplay": per_display,
        "cnsPer": cns_per,
        "cnsEps": cns_eps,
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
        "quoteAvailable": quote_available,
        "sectionStatus": section_status,
        "missingSections": [
            name for name, present in (
                ("quote", quote_available),
                ("financials", bool(financials)),
                ("annualFinancials", bool(annual_financials)),
                ("quarterlyFinancials", bool(quarterly_financials)),
                ("news", bool(news)),
                ("priceHistory", bool(price_history)),
            ) if not present
        ],
    }


async def _enrich_annual_basis(snapshot: Dict[str, Any]) -> None:
    """Attach optional, amount-matched basis evidence without replacing prices/figures.

    No quarterly or estimated row is promoted to a confirmed annual record. A
    missing key, unavailable DART report or nonmatching amounts leaves UNKNOWN.
    """
    annual = snapshot.get('annualFinancials') or []
    eligible = [row for row in annual
                if row.get('basis') == 'UNKNOWN' and row.get('periodType') == 'annual'
                and not row.get('isConsensus') and row.get('kind') == 'actual'
                and (row.get('basisEvidence') or {}).get('status') != 'conflict'
                and re.fullmatch(r'20\d{2}(?:[./-]12)?', str(row.get('period', '')))
                and all(row.get(metric + '100M') is not None
                        and (row.get('amountPrecision100M') or {}).get(metric) is not None
                        for metric in ('revenue', 'operatingProfit', 'netIncome'))]
    if not eligible:
        return
    year = max(int(row['period'][:4]) for row in eligible)
    report = await fetch_annual_basis(snapshot['ticker'], year)
    if not report:
        return
    matched = apply_dart_basis(annual, report['data'], snapshot['ticker'], snapshot['companyId'],
                              report['corpCode'], report['sourceId'])
    selected = apply_dart_basis(snapshot.get('financials') or [], report['data'], snapshot['ticker'],
                               snapshot['companyId'], report['corpCode'], report['sourceId'])
    snapshot['annualFinancials'] = matched['financials']
    # The primary series contains confirmed annual rows when available. Keep
    # its values/order independently: duplicate period/source keys must never
    # replace one original financial row with another row's amounts.
    snapshot['financials'] = selected['financials']
    existing = {source.get('sourceId') for source in snapshot.get('sources') or []}
    for source in matched['sources'] + selected['sources']:
        if source['sourceId'] not in existing:
            source['companyName'] = snapshot.get('companyName')
            source['shortLabel'] = f"{snapshot.get('companyName', snapshot['ticker'])} · OpenDART 회계 기준"
            snapshot.setdefault('sources', []).append(source)
            existing.add(source['sourceId'])


def _parse_company_news(news_data: Any, ticker: str, company_name: str, *, limit: int = 4) -> tuple[list[dict], list[dict]]:
    news = []
    sources = []

    if isinstance(news_data, list):
        candidate_articles: List[Dict[str, Any]] = []
        fallback_articles: List[Dict[str, Any]] = []
        seen_titles: set[str] = set()
        for cluster in news_data:
            if not isinstance(cluster, dict):
                continue
            items = cluster.get("items") or ([cluster] if cluster.get("title") or cluster.get("titleFull") else [])
            for item in items:
                if not isinstance(item, dict):
                    continue
                title = (
                    str(item.get("title") or item.get("titleFull") or "")
                    .replace("&quot;", '"')
                    .replace("&#39;", "'")
                    .replace("&amp;", "&")
                    .strip()
                )
                if not title or title in seen_titles:
                    continue
                body = (
                    str(item.get("body") or "")
                    .replace("&quot;", '"')
                    .replace("&#39;", "'")
                    .replace("&amp;", "&")
                    .strip()
                )
                if is_relevant_company_news(title, body, company_name):
                    seen_titles.add(title)
                    candidate_articles.append((item, title, body))
                elif _is_clean_stock_feed_article(title, body, company_name):
                    seen_titles.add(title)
                    fallback_articles.append((item, title, body))

        def _title_topic_words(t_str: str) -> set[str]:
            words = re.findall(r"[가-힣A-Za-z0-9]{2,}", (t_str or "").lower())
            stop = {"상장", "증시", "코스피", "코스닥", "주가", "주식", "오늘", "장중", "국내", company_name.lower()}
            return {w for w in words if w not in stop and not w.isdigit()}

        def _append_dedup_articles(target_list: List[ Any], source_list: List[Any], max_count: int = 4) -> None:
            existing_token_sets = [_title_topic_words(t) for _, t, _ in target_list]
            deferred_dups = []
            for entry in source_list:
                if len(target_list) >= max_count:
                    break
                _, t_str, _ = entry
                t_words = _title_topic_words(t_str)
                if any(len(t_words & ex_set) >= 2 for ex_set in existing_token_sets if ex_set):
                    deferred_dups.append(entry)
                else:
                    target_list.append(entry)
                    existing_token_sets.append(t_words)
            for dup_entry in deferred_dups:
                if len(target_list) >= max_count:
                    break
                target_list.append(dup_entry)

        selected_articles: List[Any] = []
        _append_dedup_articles(selected_articles, candidate_articles, max_count=limit)
        if len(selected_articles) < 2 and fallback_articles:
            _append_dedup_articles(selected_articles, fallback_articles, max_count=limit)

        for item, title, body in selected_articles:
            raw_dt = str(item.get("datetime", ""))
            date_str = f"{raw_dt[0:4]}.{raw_dt[4:6]}.{raw_dt[6:8]}" if len(raw_dt) >= 8 else "미확인"
            src_id = f"src-live-news-{ticker}-{len(news) + 1}"
            office_id = item.get("officeId", "")
            article_id = item.get("articleId", "")
            article_url = (
                f"https://n.news.naver.com/mnews/article/{office_id}/{article_id}"
                if office_id and article_id
                else None
            )
            office_name = item.get("officeName", "언론사")
            short_title = title[:18] + "…" if len(title) > 18 else title

            news.append({
                "id": f"news-live-{ticker}-{len(news) + 1}",
                "title": title,
                "date": date_str,
                "publishedAt": raw_dt if raw_dt.isdigit() and len(raw_dt) >= 12 else "",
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

    return news, sources


async def fetch_company_news(company_id: str, company_name: str, *, refresh: bool = False) -> tuple[list[dict], list[dict]]:
    ticker = get_ticker_for_company(company_id) or get_ticker_for_company(company_name)
    if not ticker:
        return [], []
    cached = _COMPANY_NEWS_CACHE.get(ticker)
    if not refresh and cached and time.monotonic() < cached[0]:
        return cached[1], cached[2]
    feed_url = f"https://m.stock.naver.com/api/news/stock/{ticker}?pageSize=25"
    pages = await asyncio.gather(*(_fetch_json_async(f"{feed_url}&page={page}") for page in (1, 2)))
    clusters = [cluster for page in pages if isinstance(page, list) for cluster in page]
    news, sources = _parse_company_news(clusters, ticker, company_name, limit=16)
    if news:
        _COMPANY_NEWS_CACHE[ticker] = (time.monotonic() + CACHE_TTL_SECONDS, news, sources)
    return news, sources


_PRICE_FIELDS = {"currentPrice", "changePrice", "changeRate"}
_QUOTE_FIELDS = {
    "currentPrice": ("조회 시세", "원"),
    "changePrice": ("전일 대비", "원"),
    "changeRate": ("등락률", "%"),
    "marketCap": ("시가총액", ""),
    "per": ("PER", "배"),
    "pbr": ("PBR", "배"),
    "eps": ("EPS", "원"),
    "bps": ("BPS", "원"),
    "foreignRate": ("외국인 지분율", "%"),
    "roe": ("ROE", "%"),
    "debtRatio": ("부채비율", "%"),
}


def _closing_quote(basic: dict, rows: Any, *, today_only: bool) -> dict:
    today = datetime.now(KST).date()
    completed_today = str(basic.get("marketStatus") or "").upper() in {"CLOSE", "CLOSED"}
    closes = {}
    for row in rows if isinstance(rows, list) else ():
        if not isinstance(row, dict):
            continue
        price = _parse_num(row.get("closePrice"))
        if price is None or price <= 0:
            continue
        try:
            traded_at = datetime.fromisoformat(str(row.get("localTradedAt") or ""))
        except ValueError:
            continue
        traded_on = traded_at.astimezone(KST).date() if traded_at.tzinfo else traded_at.date()
        if traded_on < today or (traded_on == today and completed_today
                                   and price == _parse_num(basic.get("closePrice"))):
            closes[traded_on] = price
    dates = sorted(closes, reverse=True)
    if not dates or (today_only and dates[0] != today):
        return {"quoteAvailable": False, "quoteLabel": "오늘 종가" if today_only else "종가",
                "currentPrice": None, "changePrice": None, "changeRate": None}
    date = dates[0]
    price = closes[date]
    previous = closes[dates[1]] if len(dates) > 1 else None
    return {
        "quoteAvailable": True,
        "quoteLabel": f"{date.month}월 {date.day}일 종가",
        "currentPrice": f"{price:,.0f}",
        "changePrice": f"{price - previous:+,.0f}" if previous else None,
        "changeRate": f"{(price / previous - 1) * 100:+.2f}%" if previous else None,
    }


async def fetch_company_quote(company_id: str, company_name: str, fields: list[str], *,
                              basis: str = "latest") -> dict | None:
    """Collect the supporting endpoints for the requested quote fields only."""
    ticker = get_ticker_for_company(company_id) or get_ticker_for_company(company_name)
    selected = [field for field in fields if field in _QUOTE_FIELDS]
    if not ticker or not selected:
        return None

    base = f"https://m.stock.naver.com/api/stock/{ticker}"
    endpoints = {"basic": f"{base}/basic"}
    if _PRICE_FIELDS.intersection(selected):
        endpoints["price"] = f"{base}/price?pageSize=5&page=1"
    if set(selected).intersection({"marketCap", "per", "pbr", "eps", "bps", "foreignRate"}):
        endpoints["integration"] = f"{base}/integration"
    if set(selected).intersection({"roe", "debtRatio"}):
        endpoints.update(annual=f"{base}/finance/annual", quarter=f"{base}/finance/quarter")
    async with AsyncExitStack() as requests:
        client = await requests.enter_async_context(httpx.AsyncClient()) if HAS_HTTPX else None
        data = dict(zip(endpoints, await asyncio.gather(
            *(_fetch_json_async(url, client=client) for url in endpoints.values())
        )))
    basic = data["basic"] if isinstance(data["basic"], dict) else {"stockName": company_name}
    snapshot = _build_live_snapshot(company_id, ticker, basic, data.get("integration"), data.get("annual"),
                                    data.get("quarter"), None, None, data.get("price"))
    if basis in {"close", "today_close"}:
        snapshot.update(_closing_quote(basic, data.get("price"), today_only=basis == "today_close"))

    facts = []
    values = {}
    for field in selected:
        label, suffix = _QUOTE_FIELDS[field]
        if field == "currentPrice":
            label = snapshot["quoteLabel"]
        elif field in _PRICE_FIELDS and "currentPrice" not in selected and snapshot["quoteAvailable"]:
            label = f"{snapshot['quoteLabel']} 기준 {label}"
        value = (snapshot.get("perDisplay") or snapshot.get("per")) if field == "per" else snapshot.get(field)
        if value is None or str(value).strip().casefold() in {"", "-", "미제공", "n/a", "nan", "inf", "none"}:
            value = None
        values[field] = value
        facts.append({
            "label": label,
            "value": (f"{value}{suffix}" if suffix and not str(value).endswith(suffix) and _parse_num(value) is not None
                      else str(value)) if value is not None else None,
        })
    if not any(fact["value"] for fact in facts):
        return None

    fetched_at = datetime.now(KST)
    source = {
        "sourceId": f"src-live-naver-quote-{ticker}",
        "companyId": company_id,
        "companyName": company_name,
        "title": f"{company_name}({ticker}) 네이버 증권 조회 자료",
        "shortLabel": f"{company_name} · 시세·지표 ({fetched_at:%Y.%m.%d})",
        "publisher": "네이버 증권",
        "date": fetched_at.strftime("%Y.%m.%d"),
        "type": "market_quote",
        "url": f"https://finance.naver.com/item/main.naver?code={ticker}",
        "dataEndpoints": endpoints,
        "citedFacts": [fact for fact in facts if fact["value"] is not None],
    }
    return {
        "ticker": ticker, "companyId": company_id, "companyName": company_name,
        "quoteLabel": snapshot["quoteLabel"],
        "quoteAvailable": "currentPrice" in values and bool(snapshot["quoteAvailable"]),
        "fetchedAt": fetched_at.strftime("%Y.%m.%d %H:%M"),
        "quoteFacts": facts, **values, "sources": [source],
    }


async def fetch_live_market_data(company_id: str, company_name: str = "", *, refresh: bool = False) -> Optional[Dict[str, Any]]:
    ticker = get_ticker_for_company(company_id) or get_ticker_for_company(company_name)
    if not ticker:
        return None

    cached = _MARKET_CACHE.get(ticker)
    now = time.time()
    if not refresh and cached and now < cached["expires_at"]:
        return cached["data"]

    now_dt = datetime.now()
    end_str = now_dt.strftime("%Y%m%d")
    start_str = f"{now_dt.year - 1}{now_dt.strftime('%m%d')}"

    basic_url = f"https://m.stock.naver.com/api/stock/{ticker}/basic"
    integration_url = f"https://m.stock.naver.com/api/stock/{ticker}/integration"
    annual_url = f"https://m.stock.naver.com/api/stock/{ticker}/finance/annual"
    quarter_url = f"https://m.stock.naver.com/api/stock/{ticker}/finance/quarter"
    news_url = f"https://m.stock.naver.com/api/news/stock/{ticker}?pageSize=25&page=1"
    api_chart_url = f"https://api.stock.naver.com/chart/domestic/item/{ticker}/day?startDateTime={start_str}0000&endDateTime={end_str}2359"
    price_url = f"https://m.stock.naver.com/api/stock/{ticker}/price?pageSize=60&page=1"

    async with AsyncExitStack() as requests:
        client = await requests.enter_async_context(httpx.AsyncClient()) if HAS_HTTPX else None
        basic_data, integration_data, annual_data, quarter_data = await asyncio.gather(
            *(_fetch_json_async(url, client=client) for url in (basic_url, integration_url, annual_url, quarter_url))
        )
        news_data, chart_data, price_list_data = await asyncio.gather(
            *(_fetch_json_async(url, client=client) for url in (news_url, api_chart_url, price_url))
        )

    snapshot = _build_live_snapshot(
        company_id=company_id,
        ticker=ticker,
        basic_data=basic_data if isinstance(basic_data, dict) else ({"stockName": company_name} if company_name else {}),
        integration_data=integration_data,
        annual_data=annual_data,
        quarter_data=quarter_data,
        news_data=news_data,
        chart_data=chart_data,
        price_list_data=price_list_data,
    )
    has_valuation = any(snapshot.get(key) not in (None, "", "-") for key in ("per", "pbr", "eps", "bps", "marketCap"))
    if not any((snapshot["quoteAvailable"], has_valuation, snapshot["annualFinancials"],
                snapshot["quarterlyFinancials"], snapshot["news"], snapshot["priceHistory"])):
        return None
    await _enrich_annual_basis(snapshot)
    # Partial data remains useful, but a missing current price should be retried
    # sooner than an otherwise complete five-minute market snapshot.
    ttl = CACHE_TTL_SECONDS if snapshot["quoteAvailable"] else min(CACHE_TTL_SECONDS, 30.0)
    _MARKET_CACHE[ticker] = {"data": snapshot, "expires_at": now + ttl}
    return snapshot
