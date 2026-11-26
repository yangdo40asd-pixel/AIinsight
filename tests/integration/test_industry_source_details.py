"""Verify role attribution and the evidence from supplementary lookups."""
from datetime import datetime
import json
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, Mock, patch

from backend.adapters.app_store import AppListing
from backend.adapters.industry_web import BusinessPage, _read_manufacturers, _read_pages
from backend.adapters.product_declarations import ProductDeclaration, _read_declaration
from backend.core.time import KST
from backend.llm.turn_output import industry_subject_pattern
from backend.services.chat.industry_answer import build_industry_reply
from backend.services.chat.industry_discovery import (
    _app_site_operator, _corroborated_launch, _declared_manufacturers, _listed_app_providers, _purpose_pattern,
    _usage_supported_launches,
)


class IndustrySourceDetailsTests(TestCase):
    def test_named_product_launch_needs_the_same_actor_in_the_excerpt(self):
        header = "하늘공업, 센서를 탑재한 산업용 드론 ‘스카이 D’ 출시"
        proof = "하늘공업이 센서를 탑재한 산업용 드론 ‘스카이D’를 2일…"
        secondary_actor = "하늘공업이 해월시스템은 산업용 드론 ‘스카이D’를 출시했다고 밝혔다."
        planned = "하늘공업이 센서를 탑재한 산업용 드론 ‘스카이D’를 출시할 예정이다."
        articles = [{"id": str(i), "title": header, "excerpt": excerpt}
                    for i, excerpt in enumerate((proof, secondary_actor, planned))]
        support = _corroborated_launch(articles, industry_subject_pattern("산업용 드론"))
        self.assertEqual([(item["source"], item["role"]) for item in support], [("0", "release")])

    def test_public_document_evidence_is_from_tool_output(self):
        paragraph = "L0: \nL1: 제품 소개 | 하늘공업\nL2: \nL3: 작업용 제품의 실제 사용 설명입니다."
        legitimate = {"url": "https://vendor.example.com/product", "title": "제품 소개", "content": paragraph}
        nonpublic = {**legitimate, "url": "http://localhost:8000/private"}
        entries = [{"name": name, "search_results": {"results": rows}}
                   for name, rows in (("browser.search", [legitimate]), ("browser.open", [legitimate, nonpublic]))]
        result = _read_pages({"choices": [{"message": {"content": "모델이 지어낸 사업", "executed_tools": entries}}]})
        self.assertEqual([page.url for page in result], [legitimate["url"]])
        self.assertIn("작업용 제품의 실제 사용 설명입니다.", result[0].paragraphs)

    def test_app_legal_site_proof_requires_explicit_operation_and_registered_domain(self):
        listing = {"product": "건강한 운동 - 스텝리포트", "appSite": "https://www.vendor.com"}
        proof = "이 약관은 ㈜걸음스튜디오(이하 '회사')가 운영하는 스텝리포트 서비스 이용에 적용됩니다."
        unrelated_site = BusinessPage("https://news.site.com/terms", "외부 보도", "news.site.com", (proof,))
        other_service = BusinessPage("https://vendor.com/terms", "이용약관", "vendor.com",
                                     (proof.replace("스텝리포트", "달리기친구"),))
        self.assertIsNone(_app_site_operator(listing, [unrelated_site, other_service]))
        page = BusinessPage("https://vendor.com/terms", "이용약관", "vendor.com", (proof,))
        source = _app_site_operator(listing, [page])
        self.assertEqual(source["snippet"], proof)
        self.assertIn("㈜걸음스튜디오", source["displayText"])

    def test_foreign_manufacturing_evidence_needs_opened_pages_and_the_same_model(self):
        make_url = "https://northstar.com/factory/atlas-r5"
        use_url = "https://northstar.com/products/atlas-r5"
        maker = "We design and manufacture the Atlas R5 at our factory."
        usage = "Atlas R5 is used for inspecting pipes in industrial facilities."
        pages = [
            BusinessPage(make_url, "Atlas R5 factory", "northstar.com", (maker,)),
            BusinessPage(use_url, "Atlas R5 inspection", "northstar.com", (usage,)),
        ]
        row = {"company": "Northstar", "product": "Atlas R5", "manufacturerUrl": make_url,
               "manufacturerQuote": maker, "usageUrl": use_url, "usageQuote": usage}
        self.assertEqual([match.product for match in _read_manufacturers(json.dumps([row]), pages)], ["Atlas R5"])
        for changes in ({"product": "Atlas R"}, {"manufacturerQuote": maker.replace("manufacture", "resell")},
                        {"usageUrl": "https://other.com/atlas-r5"}):
            self.assertFalse(_read_manufacturers(json.dumps([{**row, **changes}]), pages))

    def test_product_use_needs_the_same_released_model_and_an_actual_use_statement(self):
        articles = [
            {"id": "a", "title": "해원모빌리티, 자율차 ‘나래 S’ 출시",
             "excerpt": "해원모빌리티가 자율차 ‘나래S’를 출시했다. 이 모델은 자동 안내 및 승객 수송에 활용된다."},
            {"id": "b", "title": "해원모빌리티, 자율차 부품 ‘나래 A’ 출시",
             "excerpt": "해원모빌리티가 자율차 부품 ‘나래A’를 출시했다. 자율차를 활용한 승객 수송이 늘고 있다."},
            {"id": "c", "title": "해원모빌리티, 자율차 ‘나래 C’ 출시",
             "excerpt": "해원모빌리티가 자율차 ‘나래C’를 출시했다. 다른업체는 자율차를 승객 수송에 활용한다."},
        ]
        examples = _usage_supported_launches(articles, "자율차", _purpose_pattern("승객 수송"))
        self.assertEqual([(item["source"], item["usage"]) for item in examples], [("a", "승객 수송")])


class RegistryFeatureTests(IsolatedAsyncioTestCase):
    async def test_feature_must_be_positive_even_after_using_the_app_topic_for_lookup(self):
        listings = [
            AppListing("식단백과", "채움연구소(주)", "식단 검색 기능은 제공하지 않습니다.\n계획한 식단을 저장할 수 있어요.",
                       "https://apps.apple.com/kr/app/id510"),
            AppListing("식단 찾기", "끼니기획(주)", "식단 검색 예상 건수를 줄이는 여지가 없습니다.\n식단 관리 앱을 사용하면 식단을 검색할 수 있습니다.",
                       "https://apps.apple.com/kr/app/id511"),
        ]
        with patch("backend.services.chat.industry_discovery.search_app_listings",
                   AsyncMock(side_effect=[[], listings])) as search:
            result = await _listed_app_providers("식단 검색", datetime(2026, 11, 25, tzinfo=KST))
        self.assertEqual([call.args[0] for call in search.await_args_list], ["식단 검색", "식단"])
        self.assertEqual([item["name"] for item in result], ["끼니기획(주)"])
        self.assertEqual(result[0]["evidence"]["displayText"], "식단 관리 앱을 사용하면 식단을 검색할 수 있습니다.")

    async def test_manufacturing_and_usage_citations_survive_with_the_release_kept_separate(self):
        url = "https://northstar.example.com/atlas-r5.pdf"
        launch = {"name": "Northstar", "role": "release", "product": "아틀라스 R5",
                  "usage": "배관 점검", "source": "article"}
        article = {"sourceId": "article", "url": "https://news.example.com/1",
                   "snippet": "Northstar가 출시한 아틀라스 R5는 배관 점검에 쓰인다."}
        declaration = ProductDeclaration("Northstar Instruments", "Atlas R5", url,
                                         "Product: Atlas R5\nManufacturer: Northstar Instruments")
        with patch("backend.services.chat.industry_discovery.find_product_declaration",
                   AsyncMock(return_value=declaration)) as lookup:
            candidate, = await _declared_manufacturers([launch], {"article": article})
        lookup.assert_awaited_once_with(launch["name"], launch["product"])
        result = build_industry_reply({"topic": "배관 점검용 열화상 카메라", "role": "manufacturing", "listedOnly": False},
                                      {}, [candidate], {})
        item, = result["industryPresentation"]["items"]
        self.assertEqual(candidate["role"], "manufacturing")
        self.assertEqual(candidate["releaseEvidence"], article)
        self.assertEqual(item["sourceIds"], [candidate["evidence"]["sourceId"], "article"])
        self.assertIn("제조사는 Northstar", item["text"])
        self.assertIn("배관 점검에 쓰인다고", item["text"])


class ProductDeclarationTests(TestCase):
    def test_requires_matching_finished_model_and_an_explicit_manufacturer(self):
        valid = "Declaration of Conformity\nProduct: Atlas R5\nManufacturer’s Name: Northstar Instruments"
        for text, accepted in (
            (valid, True),
            (valid.replace("R5", "R5D"), False),
            (valid.replace("Atlas R5", "Atlas R5 Battery"), False),
            (valid.replace("Northstar Instruments", "Other Instruments"), False),
            (valid.replace("Manufacturer’s Name", "Distributor"), False),
        ):
            with self.subTest(text=text), patch(
                "backend.adapters.product_declarations.PdfReader",
                return_value=Mock(pages=[Mock(extract_text=Mock(return_value=text))]),
            ):
                proof = _read_declaration(b"%PDF-test", "https://northstar.example.com/doc.pdf", "Northstar", "아틀라스 R5")
                self.assertEqual(proof is not None, accepted)
