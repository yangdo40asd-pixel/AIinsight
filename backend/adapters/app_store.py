"""Look up public software listings and their organization providers."""
from __future__ import annotations

from dataclasses import dataclass
import re
from urllib.parse import urlencode, urlsplit

from backend.adapters.market_client import _fetch_json_async


_ORGANIZATION = re.compile(
    r"주식회사|㈜|\(주\)|\bco\.?\s*,?\s+ltd\b|\b(?:inc|incorporated|corp|corporation|ltd|limited|llc|gmbh|plc|sas|oy)\b",
    re.I,
)


@dataclass(frozen=True)
class AppListing:
    name: str
    provider: str
    description: str
    url: str
    site_url: str = ""


def _public_site_url(value: object) -> str:
    if not isinstance(value, str):
        return ""
    try:
        parsed = urlsplit(value)
        if (parsed.scheme != "https" or parsed.username or parsed.password or parsed.port not in {None, 443}
                or not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,24}", parsed.hostname or "", re.I)
                or (parsed.hostname or "").endswith((".local", ".localhost", ".test", ".invalid", ".internal"))):
            return ""
    except ValueError:
        return ""
    return parsed._replace(query="", fragment="").geturl()


async def search_app_listings(term: str) -> list[AppListing]:
    query = urlencode({"term": term, "country": "kr", "entity": "software", "limit": 12})
    payload = await _fetch_json_async(f"https://itunes.apple.com/search?{query}", timeout=4.0)
    rows = payload.get("results") if isinstance(payload, dict) else None
    listings = []
    for row in rows if isinstance(rows, list) else ():
        if not isinstance(row, dict) or row.get("kind") != "software":
            continue
        seller, developer, name, url = (row.get(key) for key in ("sellerName", "artistName", "trackName", "trackViewUrl"))
        if not all(isinstance(value, str) and value.strip() for value in (seller, developer, name, url)):
            continue
        try:
            parsed = urlsplit(url)
        except ValueError:
            continue
        if parsed.scheme != "https" or parsed.netloc != "apps.apple.com" or not re.search(r"/id\d+$", parsed.path):
            continue
        provider = seller.strip()
        if not _ORGANIZATION.search(provider):
            # The storefront uses a shortened seller name for some organizations.
            base = re.sub(r"[^a-z가-힣0-9]", "", _ORGANIZATION.sub("", developer).casefold())
            if not _ORGANIZATION.search(developer) or base != re.sub(r"[^a-z가-힣0-9]", "", provider.casefold()):
                continue
            provider = developer.strip()
        description = row.get("description")
        listings.append(AppListing(name.strip(), provider, description[:3500] if isinstance(description, str) else "",
                                   parsed._replace(query="", fragment="").geturl(), _public_site_url(row.get("sellerUrl"))))
    return listings
