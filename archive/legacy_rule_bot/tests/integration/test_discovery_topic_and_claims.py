"""Exercise the request, evidence and saved presentation boundaries without a live browser."""
from datetime import date, datetime
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from backend.adapters.dart_business import BusinessDocument
from backend.adapters import listed_products
from backend.adapters.world_market import MarketArticle, MarketNewsBatch
from backend.core.time import KST
from backend.llm.turn_output import discovery_subject_pattern, industry_activity_supported, industry_subject_pattern, validate_topic_plan
from backend.services.chat.context_resolver import resolve_context
from backend.services.chat.industry_answer import build_industry_reply
from backend.services.chat.industry_context import INDUSTRY_FOCUS
from backend.services.chat.industry_discovery import discover_industry_companies
from backend.services.chat.turn_planning import plan_contextual_turn
from backend.services.finance.business_evidence import find_official_activity
from frontend.components.chat_view import _linked_industry_presentation


class DiscoveryTopicAndClaimTests(IsolatedAsyncioTestCase):
    async def test_sector_lookup_uses_published_fields_and_only_fetches_more_when_needed(self):
        rows = (("가람", "123456", "반려동물 사료", "동물용 사료 제조업"),
                ("나래", "654321", "진료 기록 관리", "반려동물 서비스업"),
                ("다온", "123457", "사무용 가구", "가구 제조업"))
        with patch.object(listed_products, "_cache", rows), patch.object(listed_products, "_expires", float("inf")), \
                patch("backend.services.chat.industry_discovery.fetch_market_news", AsyncMock()) as news, \
                patch("backend.services.chat.industry_discovery.generate_response", AsyncMock()) as model:
            for qualifier in ("사업", "산업", "업종", "분야", "부문"):
                wording = f"반려동물 {qualifier} 관련 테마주를 알려줘"
                request = resolve_context(wording, {})["industryDiscovery"]
                self.assertEqual(request["topic"], "반려동물")
                result = await discover_industry_companies(wording, request)
                items = result["industryPresentation"]["items"]
                self.assertEqual([item["listing"]["activity"] for item in items], ["거래소 주요제품", "거래소 업종"])
                self.assertEqual([source["companyName"] for source in result["sources"]], ["가람", "나래"])
                self.assertIn("반려동물 서비스업", items[1]["text"])
            news.assert_not_awaited()
            model.assert_not_awaited()
            self.assertEqual(await listed_products.listed_product_candidates(industry_subject_pattern("반려동물 의약품")), [])
            self.assertEqual(resolve_context("반려동물 의약품 산업 관련주 알려줘", {})["industryDiscovery"]["topic"], "반려동물 의약품")
            self.assertEqual(resolve_context("부동산 관련주 알려줘", {})["industryDiscovery"]["topic"], "부동산")

    def test_independent_wordings_keep_the_explicit_subject(self):
        for topic in ("수처리", "드론", "배터리 재활용", "HBM", "전고체"):
            for wording in ("{} 테마주에 대해 알려줘", "{} 관련주 알려줘", "{} 관련 상장사는 어디야?",
                            "{} 관련 주식을 알려줘", "{} 관련 주식들은 뭐가 있어?", "{} 관련된 종목 좀 찾아줘"):
                with self.subTest(topic=topic, wording=wording):
                    discovery = resolve_context(wording.format(topic), {})["industryDiscovery"]
                    self.assertEqual((discovery["topic"], discovery["listedOnly"]), (topic, True))
        self.assertEqual(resolve_context("어떤 테마가 있어?", {})["intent"], "broad_theme")
        self.assertNotIn("industryDiscovery", resolve_context("배터리가 뭐야?", {}))
        self.assertEqual(resolve_context("2차전지 양극재 관련주 알려줘", {})["exploreRoleFilter"], ["양극재"])
        self.assertNotIn("industryDiscovery", resolve_context("주식이 뭐야?", {}))
        self.assertNotIn("industryDiscovery", resolve_context("주식을 사는 방법을 알려줘", {}))

    async def test_contextual_words_only_expand_search_and_keep_listing_and_focus(self):
        prompt = "안녕 오늘 날씨가 추운데 날씨 관련 테마주를 알려줘"
        baseline = resolve_context(prompt, {})
        self.assertEqual(baseline["industryDiscovery"]["topic"], "날씨")
        with patch("backend.services.chat.turn_planning.generate_response", AsyncMock(return_value={
            "text": '{"relation":"event","searchTerms":["한파"]}',
        })) as planner:
            planned, _ = await plan_contextual_turn(prompt, {}, [], baseline)
        planner.assert_awaited_once()
        request = planned["industryDiscovery"]
        self.assertTrue(request["listedOnly"])
        self.assertEqual(request["topic"], "날씨")
        self.assertEqual(request["searchTerms"], ["한파"])
        event_subject = discovery_subject_pattern(request)
        for quote, accepted in (("가람은 한파로 난방기 판매량이 증가했다.", True),
                                ("가람은 더운 날씨로 냉방기 판매량이 증가했다.", False)):
            self.assertEqual(industry_activity_supported({"excerpt": quote}, "가람", event_subject, "exposure", quote), accepted)
        context = {INDUSTRY_FOCUS: {"request": request, "companies": [{"name": "가람"}]}}
        for question, action in (("그게 뭐뭐 있는데", "filter"), ("그럼 어디가 더 있어", "more")):
            followup = resolve_context(question, context)["industryDiscovery"]
            self.assertEqual(followup, {**request, "action": action})
        self.assertEqual(resolve_context("수처리 관련주 알려줘", context)["industryDiscovery"]["topic"], "수처리")
        self.assertTrue(validate_topic_plan('{"relation":"event","searchTerms":[],"listedOnly":false}'))
        with patch("backend.services.chat.turn_planning.generate_response", AsyncMock(return_value=None)):
            unchanged, _ = await plan_contextual_turn(prompt, {}, [], baseline)
        self.assertEqual(unchanged, baseline)
        with patch("backend.services.chat.industry_discovery.fetch_market_news", AsyncMock()) as news:
            unresolved = await discover_industry_companies(prompt, unchanged["industryDiscovery"])
        news.assert_not_awaited()
        self.assertEqual(unresolved["industryGeneration"]["reason"], "unresolved_event_scope")

    def test_directness_is_bound_to_the_issuer_requested_product_and_action(self):
        for passage, expected in (
            ("당사는 정수기를 직접 제조하고 있습니다.", True),
            ("당사는 정수기를 제조하고 있으며 선풍기를 직접 생산하고 있습니다.", False),
            ("당사는 정수기의 필터를 직접 제조하고 있습니다.", False),
            ("당사는 정수기를 외주 업체에 위탁하여 생산하고 있습니다.", False),
            ("당사는 정수기를 직접 제조하고 있지 않습니다.", False),
            ("당사의 자회사는 정수기를 직접 생산하고 있습니다.", False),
            ("당사는 정수기를 직접 생산할 계획입니다.", False),
        ):
            document = BusinessDocument("123456", "가람", "01234567", "r1", "사업보고서", date(2026, 3, 1),
                                        "https://example.org/filing", (passage,))
            with self.subTest(passage=passage):
                fact = find_official_activity(document, "정수기", ("manufacturing",), own_production=True)
                self.assertEqual(bool(fact), expected)
                if expected:
                    self.assertTrue(find_official_activity(document, "정수기", ("manufacturing",))["ownsProduction"])

    def test_required_passages_in_one_filing_remain_available_after_serialization(self):
        passages = ("당사는 정수기를 제조하고 있습니다. 당사는 정수기 완제품 제조를 넘어 신제품을 개발하고 있습니다.",
                    "휴대용 정수기 | 생산능력 | 100", "생산실적 | 80", "가동률 | 80%")
        document = BusinessDocument("123456", "가람", "01234567", "r1", "사업보고서", date(2026, 3, 1),
                                    "https://example.org/filing", passages)
        candidate = find_official_activity(document, "정수기", ("manufacturing",), own_production=True)
        request = {"topic": "정수기", "listedOnly": True, "role": "manufacturing", "ownProduction": True}
        result = build_industry_reply(request, {}, [candidate], {})
        presentation = result["industryPresentation"]
        self.assertIn("직접 생산", presentation["overview"])
        self.assertEqual(len(set(presentation["items"][0]["sourceIds"])), 3)
        _, items, _ = _linked_industry_presentation(presentation, result["sources"])
        _, text, links, listing = items[0]
        self.assertIn("휴대용 정수기", text)
        self.assertEqual(listing, {"name": "가람", "ticker": "123456", "activity": "직접 생산"})
        self.assertEqual(len(links), 1)
        for part in ("정수기를 제조", "정수기 완제품", "생산실적 | 80"):
            self.assertIn(part, links[0]["snippet"])

    async def test_event_results_need_a_listed_actor_and_evidence_of_business_exposure(self):
        request = {"topic": "기온", "listedOnly": True, "role": "direct", "relation": "event", "searchTerms": ["혹서"]}
        claim = "가람은 기온 상승으로 냉방기 판매량이 늘었다고 밝혔다."
        subject = industry_subject_pattern(request["topic"])
        for unrelated in ("가람은 기온 상승으로 주가가 올랐다.", "가람은 기온 상승으로 경쟁사의 판매량이 늘었다고 밝혔다.",
                          "가람은 기온 상승으로 나래가 판매량이 늘었다고 밝혔다."):
            self.assertFalse(industry_activity_supported({"excerpt": unrelated}, "가람", subject, "exposure", unrelated))
        self.assertFalse(industry_activity_supported({"title": claim, "excerpt": "회사 소개"}, "가람", subject, "exposure", claim))
        batch = MarketNewsBatch([MarketArticle("가람, 냉방기 판매 현황", claim, "검수보도",
                                                datetime(2026, 6, 1, tzinfo=KST), "https://example.org/story")])
        with patch("backend.services.chat.industry_discovery.generate_response", AsyncMock(return_value=None)), \
                patch("backend.services.chat.industry_discovery.fetch_market_news", AsyncMock(return_value=batch)) as news, \
                patch("backend.services.chat.industry_discovery.search_krx_stock_sync",
                      return_value={"name": "가람", "ticker": "123456"}):
            result = await discover_industry_companies("기온 관련 상장사 알려줘", request)
        item, = result["industryPresentation"]["items"]
        self.assertEqual(item["listing"]["activity"], "사업 영향 보도")
        self.assertIn("냉방기 판매량", item["text"])
        self.assertEqual(news.await_count, 1)
        self.assertTrue(any("혹서" in query for query in news.await_args.args[1]))
        self.assertNotIn("혹서", result["industryAnswer"])
