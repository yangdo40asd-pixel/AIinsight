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


_PRODUCT_SPLIT = re.compile(r"[,;/·•]|\s+및\s+|\(([^()]{1,48})\)")


def _company_key(name: str) -> str:
    return re.sub(r"\s+|㈜|\(주\)|주식회사", "", name or "").casefold()


def _split_product_items(products: str) -> list[str]:
    """Split KRX major-product column into individual product phrases (preserving parenthetical items)."""
    if not products:
        return []
    parts: list[str] = []
    for chunk in _PRODUCT_SPLIT.split(products):
        if not chunk:
            continue
        cleaned = " ".join(chunk.split()).strip(" .:-–—")
        if cleaned:
            parts.append(cleaned)
    return parts or [products.strip()]


def _matches_field(text: str, pattern: re.Pattern, *, split_items: bool) -> bool:
    if not text:
        return False
    if not split_items:
        return bool(pattern.search(text))
    items = _split_product_items(text)
    if any(pattern.search(item) for item in items):
        return True
    return bool(pattern.search(text))


def last_directory_status() -> str:
    return _last_status


def cached_direct_match_count(subject: re.Pattern) -> int | None:
    """Return exact count of cached KRX direct hits, or None if directory cache is not loaded."""
    if _cache is None:
        return None
    count = 0
    seen_tickers: set[str] = set()
    for _name, ticker, products, sector in _cache:
        if ticker in seen_tickers:
            continue
        if _matches_field(products, subject, split_items=True) or _matches_field(sector, subject, split_items=False):
            seen_tickers.add(ticker)
            count += 1
    return count


def lookup_listed_company_by_name(name: str) -> dict | None:
    """Strict exact normalized company-name lookup against the loaded KRX directory cache."""
    if _cache is None or not (name or "").strip():
        return None
    target_key = _company_key(name)
    if not target_key:
        return None
    for row_name, ticker, products, sector in _cache:
        if _company_key(row_name) == target_key:
            return {
                "name": row_name,
                "ticker": ticker,
                "products": products,
                "sector": sector,
            }
    return None


def match_listed_products(
    rows: tuple[tuple[str, str, str, str], ...] | list[tuple[str, str, str, str]],
    subject: re.Pattern,
    expanded_patterns: tuple[re.Pattern, ...] = (),
) -> list[dict]:
    """Rank KRX directory hits: primary product > expanded product (in specificity order) > primary sector > expanded sector."""
    ranked: list[tuple[int, int, dict]] = []
    seen_tickers: set[str] = set()
    freq_by_priority: dict[int, int] = {}
    for index, (name, ticker, products, sector) in enumerate(rows):
        if ticker in seen_tickers:
            continue
        priority: int | None = None
        field = "product"
        if _matches_field(products, subject, split_items=True):
            priority, field = 0, "product"
        else:
            for exp_idx, pattern in enumerate(expanded_patterns):
                if _matches_field(products, pattern, split_items=True):
                    priority, field = 1 + exp_idx, "product"
                    break
            if priority is None and _matches_field(sector, subject, split_items=False):
                priority, field = 100, "sector"
            elif priority is None:
                for exp_idx, pattern in enumerate(expanded_patterns):
                    if _matches_field(sector, pattern, split_items=False):
                        priority, field = 101 + exp_idx, "sector"
                        break
        if priority is None:
            continue
        seen_tickers.add(ticker)
        freq_by_priority[priority] = freq_by_priority.get(priority, 0) + 1
        ranked.append((priority, index, {
            "name": name,
            "ticker": ticker,
            "products": products,
            "sector": sector,
            "field": field,
            "matchPriority": priority,
        }))
    for priority, _index, row in ranked:
        row["termDocFreq"] = freq_by_priority.get(priority, 1)
    ranked.sort(key=lambda item: (item[0], item[1]))
    return [row for _, _, row in ranked]


async def ensure_directory_loaded() -> bool:
    """Populate the KRX listed-product directory cache on cold start if expired/unloaded."""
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
    return _cache is not None


async def listed_product_candidates(
    subject: re.Pattern,
    *,
    expanded_patterns: tuple[re.Pattern, ...] = (),
) -> list[dict] | None:
    if not await ensure_directory_loaded():
        return None
    assert _cache is not None
    return match_listed_products(_cache, subject, expanded_patterns)
