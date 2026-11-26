"""Verify DART report identity, section boundaries and one lookup per ticker."""
from datetime import date, datetime, timedelta
from io import BytesIO
import asyncio
import json
import unittest
from unittest.mock import AsyncMock, patch
from zipfile import ZipFile

from backend.adapters import dart_business as dart
from backend.core.time import KST


TICKER = "123456"
CORP_CODE = "12345678"
NAME = "검수모빌리티"


def _filing(day, period, *, suffix="000001", **fields):
    return {
        "corp_code": CORP_CODE,
        "stock_code": TICKER,
        "corp_name": NAME,
        "report_nm": f"분기보고서 ({period})",
        "rcept_no": day.strftime("%Y%m%d") + suffix,
        "rcept_dt": day.strftime("%Y%m%d"),
        **fields,
    }


def _list_response(*rows):
    return json.dumps({"status": "000", "list": rows}).encode()


def _archive(receipt, xml):
    stream = BytesIO()
    with ZipFile(stream, "w") as archive:
        archive.writestr(f"{receipt}.xml", xml)
    return stream.getvalue()


def _document(corp_code=CORP_CODE):
    return f"""
    <DOCUMENT><DOCUMENT-NAME ACODE="11013">분기보고서</DOCUMENT-NAME>
    <COMPANY-NAME AREGCIK="{corp_code}">(주){NAME}</COMPANY-NAME><BODY>
    <SECTION-1><TITLE>I. 회사의 개요</TITLE><P>머리말 제외</P></SECTION-1>
    <SECTION-1><TITLE>Ⅱ. 사업의 내용</TITLE>
      <SECTION-2><TITLE>2. 주요 제품 및 서비스</TITLE>
        <P>당사는 R&D를 거친 이동기기를 생산합니다.</P>
        <TABLE><TR><TU>완제품</TU><TD>유상 공급</TD></TR></TABLE>
      </SECTION-2>
    </SECTION-1>
    <SECTION-1><TITLE>III. 재무에 관한 사항</TITLE><P>재무 본문 제외</P></SECTION-1>
    </BODY></DOCUMENT>"""


class BusinessDocumentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        dart._cache.clear()
        dart._inflight.clear()

    async def test_report_lookup_shares_request_and_keeps_business_only(self):
        today = datetime.now(KST).date()
        filing = _filing(today, (today - timedelta(days=90)).strftime("%Y.%m"))
        with patch.object(dart, "dart_api_key", return_value="test-key"), \
             patch.object(dart, "resolve_dart_corp_code", AsyncMock(return_value=CORP_CODE)) as resolve, \
             patch.object(dart, "_get_bytes", AsyncMock(side_effect=[
                 _list_response(filing), _archive(filing["rcept_no"], _document()),
             ])) as download:
            first, second = await asyncio.gather(
                dart.fetch_business_document(TICKER), dart.fetch_business_document(TICKER),
            )
            self.assertIs(first, second)
            self.assertIs(first, await dart.fetch_business_document(TICKER))
        resolve.assert_awaited_once_with(TICKER)
        self.assertEqual(download.await_count, 2)
        self.assertEqual(download.await_args.args[1]["rcept_no"], filing["rcept_no"])
        self.assertTrue(first.url.endswith(filing["rcept_no"]))
        self.assertEqual(first.paragraphs, (
            "2. 주요 제품 및 서비스", "당사는 R&D를 거친 이동기기를 생산합니다.", "완제품 | 유상 공급",
        ))

    async def test_missing_key_skips_external_lookup(self):
        with patch.object(dart, "dart_api_key", return_value=""), \
             patch.object(dart, "resolve_dart_corp_code", AsyncMock()) as resolve:
            self.assertIsNone(await dart.fetch_business_document(TICKER))
        resolve.assert_not_called()

    def test_prior_period_correction_cannot_replace_a_newer_period(self):
        today = date(2026, 11, 25)
        first = _filing(date(2026, 11, 16), "2026.09")
        older = _filing(today, "2026.06", report_nm="[기재정정]반기보고서 (2026.06)")
        wrong_company = _filing(today, "2026.10", corp_code="88888888")
        withdrawn = _filing(today, "2026.10", rm="코철")
        reports = dart._available_reports(_list_response(older, wrong_company, withdrawn, first), TICKER, CORP_CODE, today)
        self.assertEqual([report.receipt for report in reports], [first["rcept_no"], older["rcept_no"]])

    def test_wrong_company_or_active_declarations_are_rejected(self):
        today = date(2026, 11, 25)
        filing = _filing(today, "2026.09")
        report, = dart._available_reports(_list_response(filing), TICKER, CORP_CODE, today)
        for invalid in (_document("88888888"), "<!DOCTYPE DOCUMENT>" + _document()):
            with self.subTest(invalid=invalid[:30]):
                self.assertEqual(dart._document_paragraphs(_archive(report.receipt, invalid), report, CORP_CODE), ())
