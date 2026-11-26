"""Recent equity indices and market news from the Naver Securities pages."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from html import unescape
import re
from urllib.parse import urlencode

from backend.adapters.market_client import _fetch_json_async
from backend.core.time import KST

POLLING = "https://polling.finance.naver.com/api/realtime"
MOBILE = "https://m.stock.naver.com"
STOCK = "https://stock.naver.com"
DOMESTIC_INDICES = (("KOSPI", "코스피"), ("KOSDAQ", "코스닥"))

# In each region, use a broad benchmark first and several distinct markets or baskets.
REGION_INDICES = {
    "us": ((".INX", "S&P 500"), (".IXIC", "나스닥 종합"), (".DJI", "다우")),
    "eu": ((".STOXX50E", "유로스톡스 50"), (".GDAXI", "독일 DAX"), (".FTSE", "영국 FTSE 100")),
    "asia": (("KOSPI", "코스피"), (".N225", "닛케이 225"), (".HSI", "홍콩 항셍"), (".SSEC", "상하이종합")),
}
NEWS_QUERIES = (
    "뉴욕증시", "유럽 증시 마감", "독일 증시", "아시아 증시 마감", "일본 증시 닛케이", "홍콩 증시 마감", "코스피 마감",
)
HBM_NEWS_QUERIES = ("HBM4 양산", "HBM4E 샘플 출하")
DOMESTIC_NEWS_QUERIES = ("코스피", "국내 증시 업종", "코스피 외국인", "원달러 환율", "증시 증권 IPO", *HBM_NEWS_QUERIES)


@dataclass(frozen=True)
class IndexMove:
    name: str
    change: Decimal
    session_date: date
    is_open: bool
    url: str
    value: Decimal | None = None
    traded_at: datetime | None = None


@dataclass(frozen=True)
class MarketArticle:
    title: str
    excerpt: str
    publisher: str
    published: datetime
    url: str


@dataclass(frozen=True)
class MarketNewsBatch:
    articles: list[MarketArticle]
    failed_queries: tuple[str, ...] = ()


def _clean(value: object) -> str:
    return " ".join(re.sub(r"<[^>]*>", "", unescape(str(value or ""))).split())


def _index_move(row: dict, name: str, url: str, now: datetime, *, historical: bool = False) -> IndexMove | None:
    status = "CLOSE" if historical else row.get("marketStatus")
    if status not in {"OPEN", "CLOSE", "CLOSED"}:
        return None
    try:
        raw_time = row["localTradedAt"]
        traded_at = datetime.fromisoformat(raw_time)
        if not historical and (traded_at.tzinfo is None or traded_at > now + timedelta(minutes=2)):
            return None
        change = Decimal(str(row["fluctuationsRatio"]).replace(",", ""))
    except (KeyError, TypeError, ValueError, InvalidOperation):
        return None
    age = (now.astimezone(KST).date() - traded_at.date()).days
    if not change.is_finite() or not 0 <= age <= 4:
        return None
    if status == "OPEN" and traded_at < now - timedelta(minutes=90):
        return None
    try:
        value = Decimal(str(row.get("closePrice", "")).replace(",", ""))
        value = value if value.is_finite() and value > 0 else None
    except InvalidOperation:
        value = None
    return IndexMove(name, change, traded_at.date(), status == "OPEN", url, value,
                     traded_at if traded_at.tzinfo else traded_at.replace(tzinfo=KST))


def _article(
    row: dict, now: datetime, *, foreign: bool = False,
    published_on: date | None = None, not_before: datetime | None = None,
) -> MarketArticle | None:
    try:
        timestamp = row["datetime"]
        if foreign:
            published = datetime.fromisoformat(timestamp)
        else:
            published = datetime.strptime(timestamp, "%Y%m%d%H%M").replace(tzinfo=KST)
    except (KeyError, TypeError, ValueError):
        return None
    if published.tzinfo is None or published > now:
        return None
    if published_on is None and published < (not_before or now - timedelta(hours=36)):
        return None
    if published_on is not None and published.astimezone(KST).date() != published_on:
        return None
    article_id = str(row.get("articleId") or "")
    office_id = str(row.get("officeId") or "")
    if not article_id.isascii() or not article_id.isdigit():
        return None
    if foreign:
        url = f"{STOCK}/news/worldnews/{article_id}"
    elif len(office_id) == 3 and office_id.isascii() and office_id.isdigit():
        url = f"https://n.news.naver.com/mnews/article/{office_id}/{article_id}"
    else:
        return None
    title = _clean(row.get("title"))
    publisher = _clean(row.get("officeName"))
    if not title or not publisher:
        return None
    return MarketArticle(title, _clean(row.get("body") or row.get("subcontent")), publisher, published, url)


def _rows(payload: object, field: str) -> list[dict]:
    rows = payload.get(field) if isinstance(payload, dict) else payload
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


async def fetch_domestic_indices(now: datetime, *, include_kosdaq: bool = True) -> list[IndexMove]:
    indices = DOMESTIC_INDICES if include_kosdaq else DOMESTIC_INDICES[:1]
    codes = ",".join(code for code, _ in indices)
    payload = await _fetch_json_async(f"{POLLING}/domestic/index/{codes}")
    quotes = {row.get("itemCode"): row for row in _rows(payload, "datas")}
    today = now.astimezone(KST).date()

    async def latest_move(code: str, name: str) -> IndexMove | None:
        url = f"{STOCK}/domestic/index/{code}"
        move = _index_move(quotes.get(code, {}), name, url, now)
        if move is not None:
            return move
        history = await _fetch_json_async(f"{MOBILE}/api/index/{code}/price?pageSize=3&page=1")
        # The daily price feed can include today's provisional row during trading.
        closed = (
            value for row in _rows(history, "datas")
            if (value := _index_move(row, name, url, now, historical=True)) is not None
            and value.session_date < today
        )
        return max(closed, key=lambda value: value.session_date, default=None)

    moves = await asyncio.gather(*(latest_move(code, name) for code, name in indices))
    return [move for move in moves if move is not None]


def _news_search_url(query: str) -> str:
    return f"{STOCK}/api/domestic/news/search?{urlencode({'query': query})}"


async def fetch_market_news(now: datetime, queries: tuple[str, ...], *, published_on: date | None = None,
                            not_before: datetime | None = None, per_query_limit: int = 12) -> MarketNewsBatch:
    responses = await asyncio.gather(
        *(_fetch_json_async(_news_search_url(query)) for query in queries)
    )
    articles, failed = [], []
    for query, response in zip(queries, responses):
        rows = response.get("items") if isinstance(response, dict) else response
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            failed.append(query)
            continue
        # Different searches may return different excerpts for the same URL.
        articles.extend(article for row in rows[:per_query_limit]
                        if (article := _article(row, now, published_on=published_on, not_before=not_before)) is not None)
    return MarketNewsBatch(articles, tuple(failed))


async def fetch_domestic_market_news(now: datetime, *, close_day: date | None = None) -> list[MarketArticle]:
    if close_day is None:
        return (await fetch_market_news(now, DOMESTIC_NEWS_QUERIES)).articles
    day = f"{close_day.month}월 {close_day.day}일"
    queries = (
        f"{day} 코스피 마감 업종", f"{day} 국내 증시 마감 배경", f"{day} 코스피 마감 미국 반도체 약세",
        f"{day} 코스피 코스닥 마감", f"{day} 코스피 코스닥 사이드카",
        "코스피 마감 외국인 기관", f"코스피 {close_day.day}일 외국인 기관 팔자",
        f"원달러 환율 {close_day.day}일 마감", f"{close_day.day}일 환율 마감 외국인 순매도 달러",
    )
    if close_day == now.astimezone(KST).date():
        queries += HBM_NEWS_QUERIES
    return (await fetch_market_news(now, queries, published_on=close_day)).articles


async def fetch_world_market(now: datetime) -> tuple[dict[str, list[IndexMove]], list[MarketArticle]]:
    foreign_codes = ",".join(code for indices in REGION_INDICES.values() for code, _ in indices if code.startswith("."))
    search = [_news_search_url(query) for query in NEWS_QUERIES]
    domestic, foreign, wire, *news = await asyncio.gather(
        fetch_domestic_indices(now, include_kosdaq=False),
        *(_fetch_json_async(url) for url in (
            f"{POLLING}/worldstock/index/{foreign_codes}",
            f"{STOCK}/api/foreign/news/v1/foreign?size=60",
            *search,
        ))
    )
    quotes = {row.get("reutersCode"): row for row in _rows(foreign, "datas")}
    regions: dict[str, list[IndexMove]] = {}
    for region, indices in REGION_INDICES.items():
        moves = regions[region] = []
        for code, name in indices:
            if code == "KOSPI":
                moves.extend(domestic)
                continue
            url = f"{STOCK}/worldstock/index/{code}"
            move = _index_move(quotes.get(code, {}), name, url, now)
            if move is not None:
                moves.append(move)

    first_market_day = min(
        (datetime.combine(move.session_date, time.min, tzinfo=move.traded_at.tzinfo if move.traded_at else KST)
         for moves in regions.values() for move in moves),
        default=now - timedelta(hours=36),
    )
    not_before = min(now - timedelta(hours=36), first_market_day)
    articles = {}
    for payload, is_foreign in [(wire, True), *((body, False) for body in news)]:
        for row in _rows(payload, "items"):
            article = _article(row, now, foreign=is_foreign, not_before=not_before)
            if article is not None:
                articles.setdefault(article.url, article)
    return regions, list(articles.values())
