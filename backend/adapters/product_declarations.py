"""Find manufacturing declarations for product models already identified in evidence."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from html.parser import HTMLParser
import ipaddress
from io import BytesIO
import re
import socket
from urllib.parse import parse_qs, unquote, urljoin, urlsplit
from xml.etree import ElementTree
import zlib

import httpx
from pypdf import PdfReader, apply_configuration
from pypdf.errors import PdfReadError

from backend.adapters.industry_web import _public_page


_SEARCH_URL = "https://www.bing.com/search"
_DECLARATION = re.compile(r"compliance|conformity|declaration|적합성", re.I)
_ACCESSORY = re.compile(r"\b(?:battery|charger|charging|power adapter|accessor\w*|kit|power supply)\b", re.I)
_PRODUCT_FIELD = re.compile(r"^(?:product(?:\s+name)?|trade name|제품명)\s*[:：]\s*(.{2,100})$", re.I | re.M)
_MAKER_FIELD = re.compile(r"^(?:manufacturer(?:['’]s name|\s+name)?|제조사|제조업체)\s*[:：]\s*(.{2,130})$", re.I | re.M)
_MAX_INDEX_BYTES = 2_500_000
_MAX_DOCUMENT_BYTES = 1_500_000


@dataclass(frozen=True, slots=True)
class ProductDeclaration:
    name: str
    product: str
    url: str
    excerpt: str


def _tokens(text: str) -> tuple[str, ...]:
    return tuple(re.findall(r"[a-z0-9]+|[가-힣]+", text.casefold()))


def _match_model(expected: str, label: str) -> bool:
    wanted, found = _tokens(expected), _tokens(label)
    if not wanted or not found:
        return False
    if any(found[i:i + len(wanted)] == wanted for i in range(len(found))):
        return True
    # An overseas model may be written phonetically in a Korean article.
    # Preserve its exact alphanumeric model suffix, never a substring.
    suffix = wanted[-1]
    bilingual = re.search(r"[가-힣]", expected) and not re.search(r"[가-힣]", label)
    return bool(bilingual and re.fullmatch(r"(?=[a-z0-9]*\d)(?=[a-z0-9]*[a-z])[a-z0-9]{2,16}", suffix)
                and suffix in found)


def _read_declaration(data: bytes, url: str, name: str, product: str) -> ProductDeclaration | None:
    if not data.startswith(b"%PDF-") or len(data) > _MAX_DOCUMENT_BYTES:
        return None
    try:
        with apply_configuration(zlib_maximum_output_length=4_000_000, jbig2dec_binary=None,
                                 stream_parsing_work_maximum_count=150_000,
                                 page_tree_maximum_page_entries=1_500):
            reader = PdfReader(BytesIO(data))
            for page in reader.pages[:4]:
                body = "\n".join(line.strip() for line in page.extract_text(extraction_mode="layout").splitlines())
                if not _DECLARATION.search(body[:1_000]):
                    continue
                models, makers = _PRODUCT_FIELD.findall(body), _MAKER_FIELD.findall(body)
                if len(models) != 1 or len(makers) != 1:
                    continue
                model, maker = models[0].strip(), makers[0].strip()
                if (_tokens(product)[-1:] == _tokens(model)[-1:] and _match_model(product, model)
                        and not _ACCESSORY.search(model)
                        and set(_tokens(name)).issubset(_tokens(maker))):
                    return ProductDeclaration(maker, model, url, f"Product: {model}\nManufacturer: {maker}")
    except (PdfReadError, ValueError, OSError, RecursionError):
        return None
    return None


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        href = dict(attrs).get("href") if tag == "a" else None
        if href:
            self.links.append(href)


def _public_xml(data: bytes) -> ElementTree.Element:
    content = data.decode("utf-8-sig")
    normalized = content.lower()
    if "<!doctype" in normalized or "<!entity" in normalized:
        raise ValueError("Unexpected declaration in public XML")
    return ElementTree.fromstring(content)


def _xml_locations(data: bytes) -> tuple[str, tuple[str, ...]]:
    try:
        if data.startswith(b"\x1f\x8b"):
            unpacker = zlib.decompressobj(16 + zlib.MAX_WBITS)
            data = unpacker.decompress(data, _MAX_INDEX_BYTES + 1)
            if not unpacker.eof or len(data) > _MAX_INDEX_BYTES:
                return "", ()
        root = _public_xml(data)
    except (ElementTree.ParseError, ValueError, zlib.error):
        return "", ()
    return root.tag.rsplit("}", 1)[-1], tuple(
        location.text.strip() for location in root.findall("./*/{*}loc") if location.text
    )


async def _public_bytes(client: httpx.AsyncClient, url: str, max_bytes: int) -> tuple[str, bytes]:
    """Pin HTTPS to a checked public address for each redirect."""
    try:
        for _ in range(4):
            location = _public_page(url)
            if not location:
                break
            normalized, _ = location
            target = httpx.URL(normalized)
            host = target.host
            addresses = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
            ips = [ipaddress.ip_address(entry[4][0]) for entry in addresses]
            if not ips or not all(
                ip.is_global and not ip.is_multicast and not getattr(ip, "is_site_local", False) for ip in ips
            ):
                break
            async with client.stream(
                "GET", target.copy_with(host=str(ips[0])), headers={"Host": host, "Accept-Encoding": "identity"},
                extensions={"sni_hostname": host},
            ) as response:
                if response.is_redirect and response.headers.get("location"):
                    url = urljoin(normalized, response.headers["location"])
                    continue
                if response.status_code != 200:
                    break
                body = bytearray()
                async for chunk in response.aiter_bytes(chunk_size=32_768):
                    body.extend(chunk)
                    if len(body) > max_bytes:
                        return "", b""
                return normalized, bytes(body)
    except (httpx.HTTPError, OSError, ValueError):
        pass
    return "", b""


def _brand_host(url: str, brand: str) -> bool:
    location = _public_page(url)
    if not location:
        return False
    domain = location[1]
    return bool(re.search(rf"(?:^|\.){re.escape(brand)}\.(?:[a-z]{{2,24}}|(?:co|com|net)\.[a-z]{{2}})$", domain))


async def _site_index(client: httpx.AsyncClient, seed: str, brand: str, product: str) -> list[str]:
    root = urljoin(seed, "/")
    _, robots = await _public_bytes(client, urljoin(root, "/robots.txt"), 64_000)
    entries = re.findall(r"^sitemap:\s*(https://\S+)", robots.decode("utf-8", "replace"), re.I | re.M)
    _, data = await _public_bytes(client, entries[0] if entries else urljoin(root, "/sitemap.xml"), _MAX_INDEX_BYTES)
    kind, locations = _xml_locations(data)
    if kind == "sitemapindex":
        shards = await asyncio.gather(*(_public_bytes(client, url, _MAX_INDEX_BYTES) for url in locations[:3]))
        locations = tuple(url for _, shard in shards for url in _xml_locations(shard)[1])
    index = [url for url in locations if _brand_host(url, brand) and _DECLARATION.search(urlsplit(url).path)]
    exact = [url for url in locations if _brand_host(url, brand) and _match_model(product, unquote(urlsplit(url).path))]
    return list(dict.fromkeys([seed, *index[:10], *exact[:3]]))


def _linked_documents(parent: str, body: bytes, product: str) -> list[str]:
    parser = _Links()
    parser.feed(body.decode("utf-8", "replace"))
    locations = []
    for link in parser.links:
        resolved = urljoin(parent, link)
        parsed = urlsplit(resolved)
        # Some document viewers link the public file through a query field.
        files = [resolved, *(value for values in parse_qs(parsed.query).values() for value in values if value.startswith("https://"))]
        for file_url in files:
            location = _public_page(file_url)
            if not location:
                continue
            path = unquote(urlsplit(location[0]).path).rsplit("/", 1)[-1]
            if path.lower().endswith(".pdf") and _match_model(product, path) and not _ACCESSORY.search(path.replace("_", " ")):
                locations.append(location[0])
    return locations


async def find_product_declaration(name: str, product: str) -> ProductDeclaration | None:
    brand = "".join(_tokens(name))
    if not re.fullmatch(r"[a-z][a-z0-9]{2,30}", brand) or not 2 <= len(product) <= 80:
        return None
    query = f"{name} {product} manufacturer declaration of conformity"
    search = str(httpx.URL(_SEARCH_URL, params={"format": "rss", "q": query}))
    try:
        async with asyncio.timeout(8), httpx.AsyncClient(
            trust_env=False, timeout=3.5, limits=httpx.Limits(max_keepalive_connections=0, max_connections=8),
        ) as client:
            _, data = await _public_bytes(client, search, 100_000)
            root = _public_xml(data)
            seeds = [link.text for link in root.findall("./channel/item/link")
                     if link.text and _brand_host(link.text, brand)]
            if not seeds:
                return None
            index = await _site_index(client, seeds[0], brand, product)
            pages = await asyncio.gather(*(_public_bytes(client, url, _MAX_INDEX_BYTES) for url in index))
            documents = list(dict.fromkeys(
                link for url, body in pages if url and _brand_host(url, brand)
                for link in _linked_documents(url, body, product)
            ))
            downloaded = await asyncio.gather(*(_public_bytes(client, url, _MAX_DOCUMENT_BYTES) for url in documents[:4]))
            matches = [match for url, body in downloaded if body
                       and (match := await asyncio.to_thread(_read_declaration, body, url, name, product))]
            if len({(_tokens(match.product), _tokens(match.name)) for match in matches}) == 1:
                return matches[0]
    except (TimeoutError, ElementTree.ParseError, ValueError):
        return None
    return None
