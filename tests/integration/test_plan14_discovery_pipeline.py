"""Integration & UI contract tests for Plan 14 Stages A-D (expansion, KRX ranking, filings, presentation, incremental render)."""
from __future__ import annotations

from datetime import date, datetime
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, MagicMock, patch

from backend.adapters import listed_products
from backend.adapters.listed_products import match_listed_products
from backend.adapters.dart_business import BusinessDocument
from backend.adapters.industry_web import BusinessLookup
from backend.adapters.world_market import MarketArticle, MarketNewsBatch
from backend.core.time import KST
from backend.llm.turn_output import industry_subject_pattern
from backend.services.chat.industry_answer import build_industry_reply
from backend.services.chat.industry_discovery import discover_industry_companies
from backend.services.chat.orchestrator import process_chat_message
from backend.services.chat.topic_expander import (
    clear_topic_expansion_cache,
    expand_topic_terms,
    parse_expanded_terms,
)
from backend.services.finance.business_evidence import _issuer_production_record
from db.repositories import InMemoryAnalysisResultRepository, InMemoryConversationRepository
from frontend.components.chat_view import ChatViewController, _linked_industry_presentation


class TopicExpanderAndKrxRankingTests(IsolatedAsyncioTestCase):
    def setUp(self):
        clear_topic_expansion_cache()

    async def test_expanded_directory_match_needs_original_topic_evidence(self):
        question = "정수기 관련주 알려줘"
        request = {"topic": "정수기", "role": "direct", "listedOnly": True}
        rows = (("가람", "123456", "필터", "산업용 소재 제조업"),)
        passage = "당사는 정수기를 직접 제조하고 있습니다."
        filing = BusinessDocument("123456", "가람", "01234567", "r1", "사업보고서", date(2026, 3, 1),
                                  "https://example.org/filing", (passage,))
        module = "backend.services.chat.industry_discovery"

        async def load_filings(tickers):
            return {ticker: filing for ticker in tickers}

        with patch.object(listed_products, "_cache", rows), patch.object(listed_products, "_expires", float("inf")), \
                patch(f"{module}.expand_topic_terms", AsyncMock(return_value=("필터",))), \
                patch(f"{module}.fetch_market_news", AsyncMock(return_value=MarketNewsBatch([]))), \
                patch(f"{module}.search_business_pages", AsyncMock(return_value=BusinessLookup([], []))), \
                patch(f"{module}.dart_api_key", return_value="") as dart_key, \
                patch(f"{module}.load_business_documents", side_effect=load_filings):
            unverified = await discover_industry_companies(question, request)
            self.assertFalse(unverified["industryPresentation"]["items"])
            self.assertEqual(unverified["industryGeneration"]["diagnostics"]["krxMatched"], 1)

            dart_key.return_value = "configured"
            verified = await discover_industry_companies(question, request)
            item, = verified["industryPresentation"]["items"]
            self.assertEqual(item["listing"]["ticker"], "123456")
            self.assertIn(passage.rstrip("."), verified["sources"][0]["snippet"])

    def test_parse_expanded_terms_filters_stock_picks_and_caps_count(self):
        parsed = parse_expanded_terms(
            '{"terms": ["유도무기", "방위산업", "수혜주", "005930", "항공엔진", "전차", "장갑차", "레이더", "초과항목"]}',
            "방산",
        )
        self.assertNotIn("수혜주", parsed)
        self.assertNotIn("005930", parsed)
        self.assertNotIn("방산", parsed)
        self.assertLessEqual(len(parsed), 5)
        self.assertIn("유도무기", parsed)
        self.assertIn("항공엔진", parsed)

    async def test_expand_topic_terms_uses_cache_and_graceful_fallback(self):
        with patch(
            "backend.services.chat.topic_expander.generate_response",
            AsyncMock(return_value={"text": '{"terms": ["유도무기", "방위산업"]}'}),
        ) as gen:
            first = await expand_topic_terms("방산")
            second = await expand_topic_terms("방산")
        self.assertEqual(first, ("유도무기", "방위산업"))
        self.assertEqual(second, ("유도무기", "방위산업"))
        gen.assert_awaited_once()

    def test_match_listed_products_ranks_primary_product_above_expanded_and_sector(self):
        rows = [
            ("업종확장기업", "000004", "기타 금속제품", "무기 및 총포탄 제조업"),
            ("업종직접기업", "000003", "일반 부품", "방산 시스템 업종"),
            ("확장제품기업", "000002", "유도무기 및 방위산업 장비", "항공기 제조업"),
            ("직접제품기업", "000001", "방산 장갑차 및 전차", "기계 제조업"),
        ]
        matched = match_listed_products(
            rows,
            industry_subject_pattern("방산"),
            expanded_patterns=(industry_subject_pattern("유도무기"), industry_subject_pattern("무기")),
        )
        self.assertEqual(
            [row["name"] for row in matched],
            ["직접제품기업", "확장제품기업", "업종직접기업", "업종확장기업"],
        )


class BusinessEvidenceHorizontalTableTests(TestCase):
    def test_horizontal_production_table_is_parsed_while_outsourcing_is_rejected(self):
        doc_ok = BusinessDocument(
            company_name="가람방산",
            ticker="012345",
            corp_code="00123456",
            title="사업보고서 (2025.12)",
            receipt="20260320000001",
            published_on=date(2026, 3, 20),
            url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260320000001",
            paragraphs=(
                "품목 | 생산능력 | 생산실적 | 가동률",
                "자주포 방산 | 100 | 85 | 85.0%",
            ),
        )
        proof = _issuer_production_record(doc_ok, "방산")
        self.assertIsNotNone(proof)
        self.assertEqual(proof["productLabel"], "자주포 방산")

        doc_out = BusinessDocument(
            company_name="가람방산",
            ticker="012345",
            corp_code="00123456",
            title="사업보고서 (2025.12)",
            receipt="20260320000002",
            published_on=date(2026, 3, 20),
            url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260320000002",
            paragraphs=(
                "품목 | 생산능력 | 생산실적 | 가동률",
                "자주포 방산 (외주 생산) | 100 | 85 | 85.0%",
            ),
        )
        self.assertIsNone(_issuer_production_record(doc_out, "방산"))


class IndustryAnswerAndChatViewStageCDTests(TestCase):
    def test_single_item_preserves_overview_and_secondary_detail_sources(self):
        request = {"topic": "방산", "role": "manufacturing", "listedOnly": False, "ownProduction": False}
        src1 = {"sourceId": "src-1", "url": "https://example.com/filing", "publisher": "전자공시", "title": "사업보고서", "snippet": "발췌 1"}
        src2 = {"sourceId": "src-2", "url": "https://example.com/filing", "publisher": "전자공시", "title": "사업보고서", "snippet": "발췌 2", "displayText": "생산실적표에서 방산 체계 생산이 확인됐습니다."}
        src3 = {"sourceId": "src-3", "url": "https://example.com/filing", "publisher": "전자공시", "title": "사업보고서", "snippet": "발췌 3"}
        companies = [{
            "name": "가람방산",
            "ticker": None,
            "role": "manufacturing",
            "quote": "가람방산은 방산 장비를 생산하고 있습니다.",
            "evidence": src1,
            "detailEvidence": [src2, src3],
        }]
        result = build_industry_reply(request, {"mode": "rule_based"}, companies, {"request": request, "companies": []})
        presentation = result["industryPresentation"]
        self.assertTrue(presentation["overview"])
        self.assertEqual(set(presentation["items"][0]["sourceIds"]), {"src-1", "src-2", "src-3"})

        linked = _linked_industry_presentation(presentation, result["sources"])
        self.assertIsNotNone(linked)
        _, linked_items, _ = linked[0], linked[1], linked[2]
        grouped_sources = linked_items[0][2]
        self.assertEqual(len(grouped_sources), 1)
        self.assertEqual(len(grouped_sources[0]["excerpts"]), 3)

    def test_incremental_render_stream_avoids_clearing_existing_messages(self):
        class _FakeContainer:
            def __init__(self):
                self.clear_calls = 0
                self.visibility = True

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def clear(self):
                self.clear_calls += 1

            def classes(self, *_):
                return self

            def set_visibility(self, value):
                self.visibility = bool(value)

        fake_ui = MagicMock()
        fake_ui.column.side_effect = lambda: _FakeContainer()
        fake_ui.card.side_effect = lambda: _FakeContainer()
        fake_ui.row.side_effect = lambda: _FakeContainer()
        fake_ui.label.side_effect = lambda *a, **k: _FakeContainer()
        fake_ui.spinner.side_effect = lambda *a, **k: _FakeContainer()

        controller = ChatViewController(
            on_open_canvas=lambda *a: None,
            on_open_source=lambda *a: None,
        )
        stream_box = _FakeContainer()
        controller.stream_box = stream_box
        controller.messages = [{"role": "user", "content": "첫 질문"}]

        with patch("frontend.components.chat_view.ui", fake_ui), \
                patch.object(controller, "_render_single_message") as render_single, \
                patch.object(controller, "_render_landing_hero"):
            controller.render_stream()
            self.assertEqual(stream_box.clear_calls, 1)
            self.assertEqual(render_single.call_count, 1)

            controller.messages.append({"role": "assistant", "content": "첫 답변"})
            controller.render_stream()
            # Incremental append must NOT clear stream_box or re-render message 0
            self.assertEqual(stream_box.clear_calls, 1)
            self.assertEqual(render_single.call_count, 2)

            previous_suggestions = _FakeContainer()
            controller._industry_suggestion_row = previous_suggestions
            controller.messages.append({"role": "user", "content": "새 주제"})
            controller.render_stream()
            self.assertFalse(previous_suggestions.visibility)
            self.assertEqual(stream_box.clear_calls, 1)
            self.assertEqual(render_single.call_count, 3)

            controller.reset_chat()
            # Reset clears and switches back to landing view
            self.assertGreaterEqual(stream_box.clear_calls, 2)


class OffTopicBridgeEndToEndTests(IsolatedAsyncioTestCase):
    async def test_casual_weather_to_heating_industry_bridge_end_to_end(self):
        conversations = InMemoryConversationRepository()
        article = MarketArticle(
            title="경동나비엔, 난방 보일러 국내 생산 확대",
            excerpt="경동나비엔은 난방 보일러를 제조·생산하고 있으며 겨울 성수기 출하량이 증가했다.",
            publisher="검수 경제지",
            published=datetime(2026, 11, 25, tzinfo=KST),
            url="https://example.com/news/heating-1",
        )
        krx_hit = [{
            "name": "경동나비엔",
            "ticker": "009450",
            "products": "난방 보일러 및 온수기",
            "sector": "가정용 기기 제조업",
            "field": "product",
            "matchPriority": 0,
        }]
        with patch("backend.services.chat.orchestrator.conversation_repo", conversations), \
                patch("backend.services.chat.orchestrator.analysis_result_repo", InMemoryAnalysisResultRepository()), \
                patch("backend.services.chat.orchestrator.generate_response", AsyncMock(return_value=None)) as orch_llm, \
                patch("backend.services.chat.industry_discovery.generate_response", AsyncMock(return_value=None)), \
                patch("backend.services.chat.topic_expander.generate_response", AsyncMock(return_value=None)), \
                patch("backend.services.chat.industry_discovery.listed_product_candidates", AsyncMock(return_value=krx_hit)), \
                patch("backend.services.chat.industry_discovery.fetch_market_news", AsyncMock(return_value=MarketNewsBatch([article]))), \
                patch("backend.services.chat.industry_discovery.search_krx_stock_sync", return_value={"name": "경동나비엔", "ticker": "009450"}), \
                patch("backend.services.chat.context_resolver.search_krx_stock_sync", return_value=None):
            first = await process_chat_message("오늘 날씨가 너무 추워..!!", session_id="weather-bridge")
            self.assertEqual(first["message"]["responseMode"], "out_of_scope")
            self.assertIn("난방", first["message"]["content"])
            self.assertEqual(first["context"]["pendingAction"]["topic"], "난방")
            orch_llm.assert_not_awaited()

            second = await process_chat_message("그게 뭐뭐 있는데?", first["conversationId"], session_id="weather-bridge")
            self.assertEqual(second["message"]["responseMode"], "industry_discovery")
            self.assertIn("경동나비엔", second["message"]["content"])
            self.assertIsNone(second["context"].get("pendingAction"))


if __name__ == "__main__":
    unittest.main()
