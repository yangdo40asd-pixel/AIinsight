"""Verify separation of scope, product evidence, and listing in chat."""
from datetime import datetime
import json
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, patch

from backend.adapters.world_market import MarketArticle, MarketNewsBatch
from backend.core.time import KST
from backend.llm.turn_output import industry_subject_pattern, read_industry_companies
from backend.services.chat.context_resolver import resolve_context
from backend.services.chat.industry_context import INDUSTRY_FOCUS
from backend.services.chat.industry_discovery import _reported_activities
from backend.services.chat.orchestrator import process_chat_message
from db.repositories import InMemoryAnalysisResultRepository, InMemoryConversationRepository


class IndustryIntentTests(TestCase):
    def test_question_operation_takes_precedence_over_product_and_topic(self):
        cases = {
            "라면레시피가 어떻게 돼?": ("out_of_scope", None),
            "라면 관련 기업들은 뭐가 있어?": ("industry_discovery", "라면"),
            "레시피 관련 앱을 만드는 기업은?": ("industry_discovery", "레시피 관련 앱"),
            "식물성 단백질을 생산하는 업체는?": ("industry_discovery", "식물성 단백질"),
            "전기자전거 제조사는?": ("industry_discovery", "전기자전거"),
        }
        for question, (mode, topic) in cases.items():
            with self.subTest(question=question):
                resolution = resolve_context(question, {})
                self.assertEqual(resolution["responseMode"], mode)
                self.assertEqual((resolution.get("industryDiscovery") or {}).get("topic"), topic)
        self.assertEqual(resolve_context("로봇 관련 기업 알려줘", {})["intent"], "explore")

    def test_specific_product_does_not_inherit_general_production_or_plans(self):
        request = {"topic": "산업용 드론", "role": "manufacturing", "articles": [
            {"id": "a", "title": "가온기공, 드론 양산 시작",
             "excerpt": "가온기공이 드론 양산을 시작했다. 가온기공은 산업용 드론도 출시할 계획이다."},
            {"id": "b", "title": "다온시멘트, 품질 우수 기업 선정",
             "excerpt": "다온시멘트 공장은 산업용 드론으로 설비를 점검해 생산 품질을 높였다."},
            {"id": "c", "title": "누리모빌리티, 산업용 드론 출시",
             "excerpt": "누리모빌리티는 산업용 드론을 출시했다."},
            {"id": "d", "title": "다온테크, 산업용 드론 양산",
             "excerpt": "다온테크는 산업용 드론을 직접 생산하고 있다."},
        ]}
        decisions = json.dumps({"companies": [
            {"name": "가온기공", "source": "a", "role": "manufacturing", "quote": "가온기공이 드론 양산을 시작했다"},
            {"name": "가온기공", "source": "a", "role": "manufacturing", "quote": "가온기공은 산업용 드론도 출시"},
            {"name": "다온시멘트", "source": "b", "role": "manufacturing",
             "quote": "다온시멘트 공장은 산업용 드론으로 설비를 점검해 생산 품질을 높였다"},
            {"name": "누리모빌리티", "source": "c", "role": "manufacturing", "quote": "누리모빌리티, 산업용 드론 출시"},
            {"name": "다온테크", "source": "d", "role": "manufacturing", "quote": "다온테크는 산업용 드론을 직접 생산하고 있다."},
        ]})
        companies, findings = read_industry_companies(decisions, request)
        self.assertEqual([company["name"] for company in companies], ["다온테크"])
        self.assertEqual(len(findings), 4)

    def test_verified_launch_is_not_promoted_to_manufacturing(self):
        articles = [
            {"id": "a", "title": "가온모빌리티, 산업용 드론 '가온D' 출시",
             "excerpt": "가온모빌리티가 산업용 드론 '가온D'를 출시했다."},
            {"id": "b", "title": "누리기공, 산업용 드론 출시 예정",
             "excerpt": "누리기공이 내년 출시 가능성을 검토하고 있다."},
            {"id": "c", "title": "다온테크, 산업용 드론 신제품 출시",
             "excerpt": "다른 회사에서 출시한 제품을 살펴봤다."},
        ]
        releases = _reported_activities(articles, industry_subject_pattern("산업용 드론"), ("release",))
        self.assertEqual(releases, [{"name": "가온모빌리티", "product": "가온D", "source": "a", "role": "release",
                                     "quote": articles[0]["title"]}])

    def test_rephrased_requests_keep_constraints_separate_from_product(self):
        cases = {
            "전기자전거를 직접 만드는 곳이 어디예요?": ("전기자전거", "manufacturing", None, None),
            "국내 텀블러 제조 기업 세 곳 알려줘": ("텀블러", "manufacturing", "국내", 3),
            "미국 텀블러 만드는 상장사는?": ("텀블러", "manufacturing", "미국", None),
            "전고체 배터리를 생산하는 회사 알려줘": ("전고체 배터리", "manufacturing", None, None),
            "주가 조회 프로그램을 개발하는 회사 알려줘": ("주가 조회 프로그램", "development", None, None),
        }
        for question, expected in cases.items():
            with self.subTest(question=question):
                request = resolve_context(question, {})["industryDiscovery"]
                self.assertEqual(tuple(request.get(key) for key in ("topic", "role", "region", "limit")), expected)
        self.assertEqual(resolve_context("주가 조회 코드 짜 줘", {})["responseMode"], "out_of_scope")
        self.assertEqual(resolve_context(
            "오늘 날씨 알려줘 그리고 오늘 장 마감 요약도 알려줘", {}
        )["intent"], "market_summary")

    def test_query_roles_follow_subject_and_explicit_activity(self):
        cases = {
            "산업용 드론 만드는 회사 알려줘": ("manufacturing", None, False),
            "산업용 드론을 출시한 회사는?": ("release", None, False),
            "어느 업체가 안전 관리 소프트웨어를 직접 만들어요?": ("development", None, False),
            "레시피 관련 앱을 만드는 기업은?": ("development", None, False),
            "레시피앱 운영사는?": ("development", "operation", False),
            "레시피 앱 개발사는?": ("development", "development", False),
            "라면 관련주는 뭐야?": ("direct", None, True),
        }
        for question, expected in cases.items():
            with self.subTest(question=question):
                request = resolve_context(question, {})["industryDiscovery"]
                self.assertEqual(tuple(request.get(key) for key in ("role", "serviceActivity", "listedOnly")), expected)

    def test_followups_keep_subject_and_replace_the_requested_activity(self):
        saved = {"topic": "작업 관리 앱", "listedOnly": False, "role": "development",
                 "serviceActivity": "development", "explicitRole": True}
        context = {INDUSTRY_FOCUS: {"request": saved, "companies": []}}
        cases = {
            "그 중 운영사만": {"action": "filter", "role": "development", "serviceActivity": "operation"},
            "이번에는 출시한 회사 알려줘": {"action": "search", "role": "release", "serviceActivity": None},
            "그 중 국내 상장 회사만 보여주세요": {"action": "filter", "listedOnly": True, "region": "국내"},
            "다른 곳도 더 없어요?": {"action": "more", "serviceActivity": "development"},
        }
        for question, expected in cases.items():
            with self.subTest(question=question):
                request = resolve_context(question, context)["industryDiscovery"]
                self.assertEqual(request["topic"], saved["topic"])
                self.assertEqual({key: request.get(key) for key in expected}, expected)

    def test_business_operations_and_own_production_keep_distinct_constraints(self):
        cases = {
            "라면 사업을 하는 국내 상장사를 알려줘": ("라면", "direct", True, False),
            "폐배터리 재활용사업을 영위하는 기업은?": ("폐배터리 재활용", "direct", False, False),
            "산업용 드론을 직접 제조하는 국내 상장사만": ("산업용 드론", "manufacturing", True, True),
            "텀블러를 자체적으로 생산하는 업체는?": ("텀블러", "manufacturing", False, True),
            "어느 회사가 무인운반차를 직접 만들어요?": ("무인운반차", "manufacturing", False, True),
            "실제로 전기자전거를 생산하는 회사는?": ("전기자전거", "manufacturing", False, False),
            "안전 관리 앱을 직접 만드는 업체는?": ("안전 관리 앱", "development", False, False),
        }
        for question, expected in cases.items():
            with self.subTest(question=question):
                request = resolve_context(question, {})["industryDiscovery"]
                self.assertEqual((request["topic"], request["role"], request["listedOnly"],
                                  bool(request.get("ownProduction"))), expected)

    def test_filter_and_more_retain_own_production_until_role_changes(self):
        request = resolve_context("작업복을 직접 만드는 국내 업체 알려줘", {})["industryDiscovery"]
        context = {INDUSTRY_FOCUS: {"request": request, "companies": []}}
        for question in ("그중 국내 상장사만", "다른 곳도 있어요?", "그중 제조사만"):
            with self.subTest(question=question):
                followup = resolve_context(question, context)["industryDiscovery"]
                self.assertEqual(followup["topic"], "작업복")
                self.assertTrue(followup["ownProduction"])
        alternate = resolve_context("이번엔 출시한 회사 알려줘", context)["industryDiscovery"]
        self.assertEqual(alternate["role"], "release")
        self.assertNotIn("ownProduction", alternate)

    def test_service_activities_are_verified_against_quoted_claim(self):
        articles = [
            {"id": "operation", "title": "", "excerpt": "다온소프트는 작업 관리 앱을 운영하고 있다."},
            {"id": "development", "title": "", "excerpt": "누리모바일은 작업 관리 앱을 직접 개발했다."},
            {"id": "denial", "title": "", "excerpt": "가온서비스는 작업 관리 앱을 개발한 적이 없다."},
        ]
        text = json.dumps({"companies": [
            {"name": name, "role": "development", "source": article["id"], "quote": article["excerpt"]}
            for name, article in zip(("다온소프트", "누리모바일", "가온서비스"), articles)
        ]}, ensure_ascii=False)
        request = {"topic": "작업 관리 앱", "role": "development", "articles": articles}
        for activity, expected in (("", ["operation", "development"]), ("development", ["development"]),
                                   ("operation", ["operation"])):
            with self.subTest(activity=activity):
                companies, _ = read_industry_companies(text, {**request, "serviceActivity": activity})
                self.assertEqual([company["serviceActivity"] for company in companies], expected)
                for company in companies:
                    self.assertEqual(company["quote"], next(article["excerpt"] for article in articles
                                                           if article["id"] == company["source"]))

    def test_supply_requires_actual_delivery_to_requested_customer(self):
        alternatives = [
            "가온공급은 전기자전거를 공급받았다.",
            "가온공급은 전기자전거를 다른회사에 공급했다고 누리유통에 밝혔다.",
            "가온공급은 전기자전거 부품을 누리유통에 공급했다.",
            "가온공급은 전기자전거를 누리유통에 공급할 예정이다.",
            "가온공급은 전기자전거를 누리유통에 공급했다.",
        ]
        articles = [{"id": str(index), "title": "전기자전거 공급", "excerpt": sentence}
                    for index, sentence in enumerate(alternatives)]
        request = {"topic": "전기자전거", "role": "supply", "buyer": "누리유통", "articles": articles}
        decisions = [{"name": "가온공급", "source": article["id"], "role": "supply", "quote": article["excerpt"]}
                     for article in articles]
        companies, _ = read_industry_companies(json.dumps({"companies": decisions}, ensure_ascii=False), request)
        self.assertEqual([company["source"] for company in companies], ["4"])


class IndustryChatTests(IsolatedAsyncioTestCase):
    async def test_app_provider_metadata_does_not_assert_development(self):
        def store_record(track_id, title, provider):
            return {
                "kind": "software", "trackName": title, "sellerName": provider, "artistName": provider,
                "trackViewUrl": f"https://apps.apple.com/kr/app/id{track_id}",
                "description": "",
            }

        store = {"results": [
            store_record(1, "구름알림 - 일기 예보", "Sky Tools Inc."),
            store_record(2, "산길 - 지도, 일기 예보", "Trail Inc."),
            store_record(3, "일기 예보 앱", "홍길동"),
        ]}
        with patch("backend.adapters.app_store._fetch_json_async", AsyncMock(return_value=store)), \
             patch("backend.services.chat.industry_discovery.fetch_market_news", AsyncMock(return_value=MarketNewsBatch([]))), \
             patch("backend.services.chat.orchestrator.conversation_repo", InMemoryConversationRepository()):
            reply = await process_chat_message("일기 예보 앱 개발하는 회사 알려줘", session_id="catalog-evidence")
        message = reply["message"]
        self.assertIn("직접 개발 여부", message["content"])
        self.assertIn("Sky Tools Inc.", message["content"])
        self.assertNotIn("Trail Inc.", message["content"])
        self.assertNotIn("홍길동", message["content"])
        self.assertEqual([source["type"] for source in message["sources"]], ["app_catalog"])

    async def test_same_chat_scope_then_business_and_exact_listed_matches(self):
        article = MarketArticle(
            "전기자전거 시장의 제품 변화",
            "제조사 순위표는 지난해 기준 테스트자전거 52%, 테스트모빌리티 48%를 기록했다.",
            "검수 언론사", datetime(2026, 11, 24, tzinfo=KST), "https://example.com/industry",
        )
        lookup = {
            "테스트자전거": {"name": "테스트자전거", "ticker": "123456"},
            "테스트모빌리티": {"name": "테스트모빌리티우", "ticker": "654321"},
        }
        with patch("backend.services.chat.orchestrator.conversation_repo", InMemoryConversationRepository()), \
             patch("backend.services.chat.orchestrator.analysis_result_repo", InMemoryAnalysisResultRepository()), \
             patch("backend.services.chat.industry_discovery.fetch_market_news",
                   AsyncMock(return_value=MarketNewsBatch([article]))) as fetch, \
             patch("backend.services.chat.industry_discovery.generate_response", AsyncMock(return_value=None)), \
             patch("backend.services.chat.industry_discovery.search_krx_stock_sync", side_effect=lookup.get) as listing:
            recipe = await process_chat_message("김치찌개 조리법이 어떻게 돼?", session_id="industry-test")
            fetch.assert_not_called()
            general = await process_chat_message("전기자전거 관련 회사 뭐 있어?", recipe["conversationId"], session_id="industry-test")
            listing.assert_not_called()
            listed = await process_chat_message("전기자전거 관련주 알려줘", recipe["conversationId"], session_id="industry-test")

        self.assertIn("지원 범위 밖", recipe["message"]["content"])
        self.assertIn("테스트자전거", general["message"]["content"])
        self.assertIn("테스트모빌리티", general["message"]["content"])
        self.assertIn("테스트자전거 (123456)", listed["message"]["content"])
        self.assertNotIn("테스트모빌리티", listed["message"]["content"])
        self.assertFalse(general["message"]["canvasAvailable"])
        self.assertEqual(general["message"]["sources"][0]["url"], article.url)
