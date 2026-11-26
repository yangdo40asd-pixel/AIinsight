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


_cache = None
_expires = 0.0
_lock = asyncio.Lock()


async def listed_product_candidates(subject: re.Pattern) -> list[dict] | None:
    global _cache, _expires
    async with _lock:
        if time.monotonic() >= _expires:
            try:
                async with httpx.AsyncClient(timeout=4.0) as client:
                    response = await client.get(DIRECTORY_URL)
                    response.raise_for_status()
                parser = _Directory()
                await asyncio.to_thread(parser.feed, response.content.decode("cp949"))
                if not parser.products:
                    raise ValueError("missing product directory")
            except (httpx.HTTPError, ValueError):
                _cache = None
                _expires = time.monotonic() + 30
            else:
                _cache = tuple(parser.products)
                _expires = time.monotonic() + 3600
    if _cache is None:
        return None
    matches = []
    for name, ticker, products, sector in _cache:
        product_match = subject.search(products)
        if product_match or subject.search(sector):
            matches.append({"name": name, "ticker": ticker, "products": products,
                            "sector": sector, "field": "product" if product_match else "sector"})
    return sorted(matches, key=lambda row: row["field"] != "product")
