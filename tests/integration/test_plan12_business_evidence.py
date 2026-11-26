from datetime import date, datetime
import unittest
from unittest.mock import AsyncMock, patch

from backend.adapters.dart_business import BusinessDocument
from backend.adapters.world_market import MarketArticle, MarketNewsBatch
from backend.core.time import KST
from backend.services.chat.industry_discovery import _official_candidates, discover_industry_companies
from backend.services.chat.industry_answer import build_industry_reply
from backend.services.finance.business_evidence import find_official_activity, summarize_company_business


def _document(*passages):
    return BusinessDocument(
        "123456", "해담시스템", "01234567", "20260903000123", "반기보고서 (2026.06)",
        date(2026, 9, 3), "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260903000123", tuple(passages),
    )


class BusinessEvidenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_exchange_product_association_survives_missing_filings_and_stock_search(self):
        row = {"name": "해담시스템", "ticker": "123456", "products": "산업용 정수기, 교체용 필터"}
        request = {"topic": "정수기", "role": "direct", "listedOnly": True}
        with patch("backend.services.chat.industry_discovery.listed_product_candidates", AsyncMock(return_value=[row])), \
                patch("backend.services.chat.industry_discovery.search_krx_stock_sync", return_value=None) as stock, \
                patch("backend.services.chat.industry_discovery.load_business_documents", AsyncMock(return_value={})) as docs:
            for key in ("", "fixture"):
                with self.subTest(key=key), patch("backend.services.chat.industry_discovery.dart_api_key", return_value=key):
                    status = {}
                    facts, _, _ = await _official_candidates([], [{"name": row["name"]}], request, status, set())
                    result = build_industry_reply(request, status, facts, {})
                    item, = result["industryPresentation"]["items"]
                    self.assertEqual(item["listing"]["activity"], "거래소 주요제품")
                    self.assertEqual(item["listing"]["ticker"], "123456")
                    self.assertIn(row["products"], item["text"])
                    self.assertEqual(result["sources"][0]["publisher"], "한국거래소")
                    self.assertNotIn("industryNarrativeRequest", result)
                    self.assertNotIn("직접 생산", result["industryAnswer"])
                    for role in ("manufacturing", "release", "supply"):
                        verified, _, _ = await _official_candidates([], [], {**request, "role": role}, {}, set())
                        self.assertEqual(verified, [])
            stock.assert_not_called()
            self.assertTrue(docs.await_count)

    def test_only_actual_issuer_manufacturing_on_requested_product(self):
        other = (
            "당사의 종속회사는 정수기를 생산하고 있습니다.",
            "당사는 정수기 필터를 생산하고 있습니다.",
            "당사는 정수기를 생산할 계획입니다.",
            "당사는 정수기를 출시하였습니다.",
        )
        self.assertIsNone(find_official_activity(_document(*other), "정수기", ("manufacturing",)))
        proof = "당사는 정수기의 생산 및 판매를 주요사업으로 하고 있습니다"
        fact = find_official_activity(_document(*other, proof + "."), "정수기", ("manufacturing",))
        self.assertEqual(fact["ticker"], "123456")
        self.assertEqual(fact["evidence"]["snippet"], proof)
        self.assertTrue(fact["businessSummary"].startswith("해담시스템"))

    def test_contract_is_partial_and_counterparty_cannot_come_from_other_activity(self):
        product = "공업용 필터"
        doc = _document("당사는 다온유통과 공업용 필터 공급 계약을 체결하였습니다.")
        self.assertIsNone(find_official_activity(doc, product, ("supply",), buyer="다온유통"))
        self.assertEqual(find_official_activity(doc, product, ("contract",), buyer="다온유통")["role"], "contract")
        self.assertIsNone(find_official_activity(doc, product, ("contract",), buyer="다른유통"))
        different = _document("당사는 다른유통과 협의하여 다온유통과 공업용 필터 공급 계약을 체결하였습니다.")
        self.assertIsNone(find_official_activity(different, product, ("contract",), buyer="다른유통"))

    def test_product_table_never_becomes_direct_production(self):
        doc = _document("축류 팬 외 | 제품 및 상품 | 냉각 장치 | 1,200")
        self.assertIsNone(find_official_activity(doc, "축류 팬", ("manufacturing",)))
        self.assertIn("제품 및 상품", summarize_company_business(doc, ["축류 팬"])["businessSummary"])

    async def test_candidate_name_from_news_gets_manufacturing_only_from_official_document(self):
        now = datetime(2026, 11, 24, tzinfo=KST)
        article = MarketArticle(
            "해담시스템, 정수기를 소개하는 지역 행사에 참석", "정수기 제조 기술 세미나가 열렸다.",
            "뉴스", now, "https://example.org/news",
        )
        doc = _document("당사는 정수기의 생산 및 판매를 주요사업으로 하고 있습니다.")
        request = {"topic": "정수기", "listedOnly": True, "region": "국내", "role": "manufacturing"}
        with patch("backend.services.chat.industry_discovery.dart_api_key", return_value="local-test"), \
            patch("backend.services.chat.industry_discovery.fetch_market_news",
                  AsyncMock(return_value=MarketNewsBatch([article]))) as news, \
            patch("backend.services.chat.industry_discovery.search_krx_stock_sync",
                  return_value={"name": "해담시스템", "ticker": "123456"}), \
            patch("backend.services.chat.industry_discovery.load_business_documents",
                  AsyncMock(return_value={"123456": doc})), \
            patch("backend.services.chat.industry_discovery.generate_response", AsyncMock(return_value=None)):
            result = await discover_industry_companies("국내 상장 정수기 제조사", request)
        self.assertIn("해담시스템 (123456)", result["industryAnswer"])
        self.assertEqual(result["sources"][0]["url"], doc.url)
        self.assertTrue(all(query.startswith("정수기") for query in news.await_args.args[1]))
