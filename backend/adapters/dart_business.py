"""Read published business sections for a listed company from OpenDART."""
from __future__ import annotations

import asyncio
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from io import BytesIO
import json
import re
from time import monotonic
from zipfile import BadZipFile, ZipFile

from backend.adapters.dart_basis import _get_bytes, resolve_dart_corp_code
from backend.config import dart_api_key
from backend.core.time import KST


_LIST_URL = "https://opendart.fss.or.kr/api/list.json"
_DOCUMENT_URL = "https://opendart.fss.or.kr/api/document.xml"
_VIEWER_URL = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo="
_REPORT_NAME = re.compile(
    r"^(?:\[기재정정\]\s*)?(?P<kind>사업|반기|분기)보고서\s*\((?P<period>20\d{2}\.(?:0[1-9]|1[0-2]))\)$"
)
_REPORT_CODES = {"사업": "11011", "반기": "11012", "분기": "11013"}
_MAX_ZIP_BYTES = 12 * 1024 * 1024
_MAX_ARCHIVE_BYTES = 28 * 1024 * 1024
_MAX_PASSAGE_LENGTH = 3_000
_MAX_PASSAGES = 600
_MAX_CACHE_ENTRIES = 64


@dataclass(frozen=True, slots=True)
class BusinessDocument:
    ticker: str
    company_name: str
    corp_code: str
    receipt: str
    title: str
    published_on: date
    url: str
    paragraphs: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Report:
    receipt: str
    company_name: str
    title: str
    published_on: date
    period: str
    kind: str


_cache: OrderedDict[str, tuple[float, BusinessDocument | None]] = OrderedDict()
_inflight: dict[str, asyncio.Task[BusinessDocument | None]] = {}


def _company_key(name: str) -> str:
    return re.sub(r"\s+|㈜|\(주\)|주식회사", "", name).casefold()


def _available_reports(content: bytes, ticker: str, corp_code: str, today: date) -> list[_Report]:
    try:
        data = json.loads(content)
    except (ValueError, UnicodeDecodeError):
        return []
    if not isinstance(data, dict) or data.get("status") != "000" or not isinstance(data.get("list"), list):
        return []
    reports = []
    for row in data["list"]:
        if not isinstance(row, dict) or row.get("corp_code") != corp_code or row.get("stock_code") != ticker:
            continue
        if any(status in str(row.get("rm", "")) for status in ("철", "정")):
            continue
        name, title, receipt, when = (row.get(key) for key in ("corp_name", "report_nm", "rcept_no", "rcept_dt"))
        if not all(isinstance(value, str) and value.strip() for value in (name, title, receipt, when)):
            continue
        kind = _REPORT_NAME.fullmatch(title.strip())
        if not kind or not re.fullmatch(r"[0-9]{14}", receipt) or not re.fullmatch(r"[0-9]{8}", when):
            continue
        try:
            published = datetime.strptime(when, "%Y%m%d").date()
        except ValueError:
            continue
        if receipt[:8] != when or published > today or kind["period"] > published.strftime("%Y.%m"):
            continue
        if (today - published).days <= 550:
            reports.append(_Report(receipt, name.strip(), title.strip(), published, kind["period"], kind["kind"]))
    # A correction of an older filing must not replace a newer reporting period.
    return sorted(reports, key=lambda report: (report.period, report.published_on, report.receipt), reverse=True)


class _BusinessSectionParser(HTMLParser):
    """Treat DART document markup as text. Released reports can contain invalid XML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.company_name = ""
        self.corp_code = ""
        self.report_code = ""
        self.period = ""
        self.paragraphs: list[str] = []
        self._section = ""
        self._tag = ""
        self._text: list[str] = []
        self._text_length = 0
        self._row_depth = 0
        self._hidden_depth = 0

    def _begin(self, tag: str) -> None:
        self._tag, self._text, self._text_length = tag, [], 0

    def _read(self) -> str:
        return " ".join("".join(self._text).split()).strip(" |")

    def handle_starttag(self, tag: str, attributes: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style"}:
            self._hidden_depth += 1
        if self._hidden_depth:
            return
        if tag == "section-1":
            self._section = "heading"
            self._begin("")
        elif tag == "company-name" and not self.corp_code:
            self.corp_code = dict(attributes).get("aregcik") or ""
            self._begin(tag)
        elif tag == "document-name" and not self.report_code:
            self.report_code = dict(attributes).get("acode") or ""
        elif tag in {"tu", "te", "td"} and not self.period:
            attrs = dict(attributes)
            if attrs.get("aunit") == "PERIODTO":
                self.period = attrs.get("aunitvalue") or ""
        if self._section == "heading" and tag == "title":
            self._begin(tag)
        elif self._section == "business":
            if tag == "tr":
                self._row_depth += 1
                if self._row_depth == 1:
                    self._begin(tag)
            elif self._row_depth and tag in {"td", "th", "tu", "te"}:
                self.handle_data(" | ")
            elif not self._row_depth and tag in {"p", "title"}:
                self._begin(tag)
            elif tag == "br":
                self.handle_data(" ")

    def handle_data(self, data: str) -> None:
        room = _MAX_PASSAGE_LENGTH - self._text_length
        if self._tag and not self._hidden_depth and room > 0:
            self._text.append(data[:room])
            self._text_length += min(len(data), room)

    def handle_endtag(self, tag: str) -> None:
        if self._hidden_depth:
            if tag in {"script", "style"}:
                self._hidden_depth -= 1
            return
        if tag == "section-1":
            self._section = ""
            self._row_depth = 0
            self._begin("")
        elif tag == "tr" and self._row_depth > 1:
            self._row_depth -= 1
        elif tag == self._tag:
            value = self._read()
            if tag == "company-name":
                self.company_name = value
            elif tag == "title" and self._section == "heading":
                self._section = "business" if "사업의내용" in re.sub(r"\s+", "", value) else ""
            elif self._section == "business" and self._text_length < _MAX_PASSAGE_LENGTH and value:
                if len(self.paragraphs) < _MAX_PASSAGES and re.search(r"[가-힣A-Za-z]{2,}", value):
                    self.paragraphs.append(value)
            if tag == "tr":
                self._row_depth = 0
            self._begin("")


def _document_paragraphs(content: bytes, report: _Report, corp_code: str) -> tuple[str, ...]:
    if len(content) > _MAX_ZIP_BYTES:
        return ()
    try:
        with ZipFile(BytesIO(content)) as archive:
            names = archive.namelist()
            name = f"{report.receipt}.xml"
            if len(names) > 64 or names.count(name) != 1:
                return ()
            member = archive.getinfo(name)
            if member.file_size > _MAX_ARCHIVE_BYTES:
                return ()
            with archive.open(member) as stream:
                document = stream.read(_MAX_ARCHIVE_BYTES + 1)
        if len(document) > _MAX_ARCHIVE_BYTES or re.search(rb"<!\s*(?:DOCTYPE|ENTITY)\b", document, re.I):
            return ()
        parser = _BusinessSectionParser()
        parser.feed(document.decode("utf-8-sig"))
        parser.close()
    except (BadZipFile, OSError, RuntimeError, UnicodeError, ValueError):
        return ()
    if parser.corp_code != corp_code or parser.report_code != _REPORT_CODES[report.kind]:
        return ()
    if not parser.company_name:
        return ()
    if parser.period and parser.period[:6] != report.period.replace(".", ""):
        return ()
    return tuple(dict.fromkeys(parser.paragraphs))


async def _fetch_document(ticker: str, key: str) -> BusinessDocument | None:
    corp_code = await resolve_dart_corp_code(ticker)
    if not corp_code:
        return None
    today = datetime.now(KST).date()
    filings = await _get_bytes(_LIST_URL, {
        "crtfc_key": key, "corp_code": corp_code, "end_de": today.strftime("%Y%m%d"),
        "bgn_de": (today - timedelta(days=550)).strftime("%Y%m%d"), "pblntf_ty": "A",
        "last_reprt_at": "Y", "page_count": "12",
    })
    for report in _available_reports(filings or b"", ticker, corp_code, today)[:2]:
        raw = await _get_bytes(_DOCUMENT_URL, {"crtfc_key": key, "rcept_no": report.receipt})
        if raw is None:
            return None
        paragraphs = await asyncio.to_thread(_document_paragraphs, raw, report, corp_code)
        if paragraphs:
            return BusinessDocument(ticker, report.company_name, corp_code, report.receipt, report.title,
                                    report.published_on, _VIEWER_URL + report.receipt, paragraphs)
    return None


async def _fetch_and_cache(ticker: str, key: str) -> BusinessDocument | None:
    try:
        result = await _fetch_document(ticker, key)
        lifetime = 600 if result else 60
        _cache[ticker] = monotonic() + lifetime, result
        _cache.move_to_end(ticker)
        if len(_cache) > _MAX_CACHE_ENTRIES:
            _cache.popitem(last=False)
        return result
    finally:
        _inflight.pop(ticker, None)


async def fetch_business_document(ticker: str) -> BusinessDocument | None:
    """Return the latest usable business report and share concurrent lookups."""
    key = dart_api_key()
    if not key or not re.fullmatch(r"[0-9]{6}", str(ticker)):
        return None
    cached = _cache.get(ticker)
    if cached and cached[0] > monotonic():
        _cache.move_to_end(ticker)
        return cached[1]
    task = _inflight.get(ticker)
    if task is None:
        task = _inflight[ticker] = asyncio.create_task(_fetch_and_cache(ticker, key))
    return await asyncio.shield(task)
