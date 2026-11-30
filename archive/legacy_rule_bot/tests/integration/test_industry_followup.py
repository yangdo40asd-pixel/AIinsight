"""Exercise references to industry discoveries through successive chat turns."""

from datetime import datetime
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from backend.adapters.world_market import MarketArticle, MarketNewsBatch
from backend.core.time import KST
from backend.services.chat.orchestrator import process_chat_message
from db.repositories import InMemoryAnalysisResultRepository, InMemoryConversationRepository


def _roster(suffix, first_company, second_company):
    return MarketArticle(
        title="전기자전거 제조사별 점유율",
        excerpt=f"제조사 순위표는 조사 기준 {first_company} 60%, {second_company} 40%를 기록했다.",
        publisher="검수 언론사",
        published=datetime(2026, 11, 24, tzinfo=KST),
        url=f"https://example.com/research/{suffix}",
    )


class IndustryFollowupTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.conversations = InMemoryConversationRepository()
        self.enterContext(patch("backend.services.chat.industry_discovery.listed_product_candidates",
                                AsyncMock(return_value=[])))
        self.article = _roster("initial", "검수자전거", "검수모빌리티")
        self.additional_article = _roster("additional", "누리바이크", "다온모빌")
        self.fetch = self.enterContext(patch(
            "backend.services.chat.industry_discovery.fetch_market_news",
            AsyncMock(return_value=MarketNewsBatch([self.article])),
        ))
        self.listing = self.enterContext(patch(
            "backend.services.chat.industry_discovery.search_krx_stock_sync",
            side_effect={
                "검수자전거": {"name": "검수자전거", "ticker": "123456"},
                "검수모빌리티": {"name": "검수모빌리티우", "ticker": "654321"},
            }.get,
        ))
        self.plan = self.enterContext(patch(
            "backend.services.chat.orchestrator.plan_evidence",
            AsyncMock(return_value={"companies": [], "sources": [], "financials": [], "liveQuotes": {}}),
        ))
        self.enterContext(patch(
            "backend.services.chat.orchestrator.conversation_repo", self.conversations,
        ))
        self.enterContext(patch(
            "backend.services.chat.orchestrator.analysis_result_repo", InMemoryAnalysisResultRepository(),
        ))
        self.enterContext(patch(
            "backend.services.chat.industry_discovery.generate_response", AsyncMock(return_value=None),
        ))
        self.enterContext(patch(
            "backend.services.chat.orchestrator.generate_response", AsyncMock(return_value=None),
        ))
        self.enterContext(patch(
            "backend.services.chat.context_resolver.search_krx_stock_sync", return_value=None,
        ))

    async def test_colloquial_stock_request_reaches_discovery_on_first_and_repeated_turn(self):
        prompt = "요즘 드론 사업이 핫한데 드론 관련 주식을 알려줘"
        self.fetch.return_value = MarketNewsBatch([MarketArticle(
            "드론 제조사별 점유율", "제조사 순위표는 조사 기준 검수자전거 60%, 검수모빌리티 40%를 기록했다.",
            "검수 언론사", self.article.published, self.article.url,
        )])
        with patch("backend.services.chat.turn_planning.generate_response", AsyncMock(return_value=None)), \
                patch("backend.services.chat.industry_discovery.dart_api_key", return_value=""), \
                patch("backend.services.chat.industry_answer.generate_response", AsyncMock(return_value=None)):
            conversation_id = None
            for _ in range(2):
                result = await process_chat_message(prompt, conversation_id, session_id="colloquial-stocks")
                conversation_id = result["conversationId"]
                message = result["message"]
                self.assertEqual(message["responseMode"], "industry_discovery")
                listing = message["industryPresentation"]["items"][0]["listing"]
                self.assertEqual(listing["ticker"], "123456")
                self.assertIn(self.article.url, [s["url"] for s in message["sources"]])
        self.assertTrue(all(q.startswith("드론 ") for q in self.fetch.await_args_list[0].args[1]))

    async def test_listing_narrows_previous_results_without_fetching_a_new_set(self):
        self.fetch.return_value = MarketNewsBatch([self.article, self.additional_article])
        first = await process_chat_message("전기자전거 제조사는?", session_id="stock-filter")
        self.assertIn("검수모빌리티", first["message"]["content"])
        self.assertIn("누리바이크", first["message"]["content"])
        self.listing.assert_not_called()

        narrowed = await process_chat_message("그중 국내 상장사만", first["conversationId"], session_id="stock-filter")
        message = narrowed["message"]
        self.assertIn("전기자전거", message["content"])
        self.assertIn("검수자전거 (123456)", message["content"])
        self.assertNotIn("검수모빌리티", message["content"])
        self.assertNotIn("누리바이크", message["content"])
        self.assertEqual([source["url"] for source in message["sources"]], [self.article.url])
        self.fetch.assert_awaited_once()

    async def test_more_keeps_product_and_role_but_omits_previous_companies(self):
        self.fetch.side_effect = [
            MarketNewsBatch([self.article]),
            MarketNewsBatch([self.article, self.additional_article]),
        ]
        first = await process_chat_message("전기자전거 제조사는?", session_id="industry-more")
        extra = await process_chat_message("다른 회사도 있어?", first["conversationId"], session_id="industry-more")
        message = extra["message"]
        self.assertIn("전기자전거", message["content"])
        self.assertIn("제조·생산", message["content"])
        self.assertIn("누리바이크", message["content"])
        self.assertNotIn("검수자전거", message["content"])
        self.assertNotIn("검수모빌리티", message["content"])
        self.assertEqual([source["url"] for source in message["sources"]], [self.additional_article.url])
        self.assertEqual(self.fetch.await_count, 2)
        self.assertTrue(all(query.startswith("전기자전거") for query in self.fetch.await_args.args[1]))

        switched = await process_chat_message("로봇 관련주", first["conversationId"], session_id="industry-more")
        self.assertEqual(switched["message"]["intent"], "explore")
        self.assertEqual(switched["context"]["themeId"], "robotics")
        self.assertEqual(self.fetch.await_count, 2)

    async def test_release_followup_reuses_verified_partial_evidence(self):
        article = MarketArticle(
            title="검수자전거, 전기자전거 ‘별빛 A’ 출시",
            excerpt="검수자전거는 전기자전거 ‘별빛 A’를 출시했다.",
            publisher="검수 언론사",
            published=datetime(2026, 11, 24, tzinfo=KST),
            url="https://example.com/research/bike-release",
        )
        self.fetch.return_value = MarketNewsBatch([article])
        first = await process_chat_message("전기자전거 만드는 업체는?", session_id="release-followup")
        self.assertIn("직접 제조는 확인하지 못했어요.", first["message"]["content"])

        release = await process_chat_message(
            "이번에는 출시한 회사 알려줘", first["conversationId"], session_id="release-followup",
        )
        self.assertIn("별빛 A", release["message"]["content"])
        self.assertNotIn("직접 제조는 확인하지 못했어요.", release["message"]["content"])
        self.assertEqual(release["message"]["sources"][0]["url"], article.url)
        self.fetch.assert_awaited_once()

    async def test_strict_own_manufacturing_never_offers_unverified_launch_filter(self):
        reply = await process_chat_message("전기자전거를 직접 제조하는 국내 상장사만", session_id="own-production")
        self.assertIn("자체 생산이 확인된 국내 상장사", reply["message"]["content"])
        self.assertEqual(reply["message"]["sources"], [])
        self.assertEqual(reply["message"]["suggestions"], [])

    async def test_unresolved_reference_does_not_use_a_stale_stock(self):
        for case, articles in (("multiple", [self.article]), ("none", [])):
            with self.subTest(candidate_count=case):
                conversation = await self.conversations.get_or_create_conversation(session_id=case)
                await self.conversations.update_context(conversation["id"], {
                    "intent": "analyze", "themeId": "semiconductor", "companyIds": ["samsung-elec"],
                }, session_id=case)
                self.fetch.return_value = MarketNewsBatch(articles)
                await process_chat_message("전기자전거 제조사는?", conversation["id"], session_id=case)

                reply = await process_chat_message("그 회사 주가 알려줘", conversation["id"], session_id=case)
                self.assertNotIn("삼성전자", reply["message"]["content"])
                self.assertIsNone(reply["result"])
                self.assertEqual(reply["message"]["sources"], [])
        self.plan.assert_not_awaited()

    async def test_explicit_unsupported_market_does_not_keep_previous_focus(self):
        first = await process_chat_message("전기자전거 제조사는?", session_id="foreign-market")
        foreign = await process_chat_message(
            "미국 텀블러 만드는 상장사는?", first["conversationId"], session_id="foreign-market",
        )
        self.assertIn("미국 상장 종목", foreign["message"]["content"])
        focus = foreign["context"]["industryDiscoveryFocus"]
        self.assertEqual(focus["request"]["topic"], "텀블러")
        self.assertEqual(focus["companies"], [])
        self.fetch.assert_awaited_once()
        self.listing.assert_not_called()
