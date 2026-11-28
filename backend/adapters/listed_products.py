"""Discover potential issuers from the exchange's published main-product column."""
import asyncio
from html.parser import HTMLParser
import re
import time

import httpx


DIRECTORY_URL = "https://kind.krx.co.kr/corpgeneral/corpList.do?method=download&searchType=13"


class _Directory(HTMLParser):
    def __init__(self):
        super().__init__()
        self.row = []
        self.cell = None
        self.columns = {}
        self.products = []

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row = []
        elif tag in {"td", "th"}:
            self.cell = []

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in {"td", "th"} and self.cell is not None:
            self.row.append("".join(self.cell).strip())
            self.cell = None
        if tag != "tr":
            return
        fields = ("회사명", "종목코드", "주요제품")
        if all(field in self.row for field in fields):
            self.columns = {field: self.row.index(field) for field in fields}
            if "업종" in self.row:
                self.columns["업종"] = self.row.index("업종")
        elif self.columns and len(self.row) > max(self.columns.values()):
            name, ticker, products = (self.row[self.columns[field]] for field in fields)
            if name and products and re.fullmatch(r"[0-9A-Z]{6}", ticker):
                sector = self.row[self.columns["업종"]] if "업종" in self.columns else ""
                self.products.append((name, ticker, products, sector))


_cache: tuple[tuple[str, str, str, str], ...] | None = None
_last_good_cache: tuple[tuple[str, str, str, str], ...] | None = None
_expires = 0.0
_last_status = "not_checked"
_lock = asyncio.Lock()

_CACHE_TTL_SECONDS = 6 * 3600
_ERROR_RETRY_SECONDS = 30
_FETCH_TIMEOUT_SECONDS = 8.0


def last_directory_status() -> str:
    return _last_status


def match_listed_products(
    rows: tuple[tuple[str, str, str, str], ...] | list[tuple[str, str, str, str]],
    subject: re.Pattern,
    expanded_patterns: tuple[re.Pattern, ...] = (),
) -> list[dict]:
    """Rank KRX directory hits: primary product > expanded product (in specificity order) > primary sector > expanded sector."""
    ranked: list[tuple[int, int, dict]] = []
    seen_tickers: set[str] = set()
    for index, (name, ticker, products, sector) in enumerate(rows):
        if ticker in seen_tickers:
            continue
        priority: int | None = None
        field = "product"
        if subject.search(products):
            priority, field = 0, "product"
        else:
            for exp_idx, pattern in enumerate(expanded_patterns):
                if pattern.search(products):
                    priority, field = 1 + exp_idx, "product"
                    break
            if priority is None and subject.search(sector):
                priority, field = 100, "sector"
            elif priority is None:
                for exp_idx, pattern in enumerate(expanded_patterns):
                    if pattern.search(sector):
                        priority, field = 101 + exp_idx, "sector"
                        break
        if priority is None:
            continue
        seen_tickers.add(ticker)
        ranked.append((priority, index, {
            "name": name,
            "ticker": ticker,
            "products": products,
            "sector": sector,
            "field": field,
            "matchPriority": priority,
        }))
    ranked.sort(key=lambda item: (item[0], item[1]))
    return [row for _, _, row in ranked]


async def listed_product_candidates(
    subject: re.Pattern,
    *,
    expanded_patterns: tuple[re.Pattern, ...] = (),
) -> list[dict] | None:
    global _cache, _last_good_cache, _expires, _last_status
    async with _lock:
        if time.monotonic() >= _expires:
            try:
                async with httpx.AsyncClient(timeout=_FETCH_TIMEOUT_SECONDS) as client:
                    response = await client.get(DIRECTORY_URL)
                    response.raise_for_status()
                parser = _Directory()
                await asyncio.to_thread(parser.feed, response.content.decode("cp949"))
                if not parser.products:
                    raise ValueError("missing product directory")
            except (httpx.HTTPError, ValueError):
                # Stale-while-revalidate: keep last known-good directory on transient failures.
                _cache = _last_good_cache
                _last_status = "stale_cache" if _cache is not None else "unavailable"
                _expires = time.monotonic() + _ERROR_RETRY_SECONDS
            else:
                _cache = tuple(parser.products)
                _last_good_cache = _cache
                _last_status = "available"
                _expires = time.monotonic() + _CACHE_TTL_SECONDS
    if _cache is None:
        return None
    return match_listed_products(_cache, subject, expanded_patterns)

