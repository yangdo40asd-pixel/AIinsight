"""Integration & UI contract tests for Plan 14 Stages A-D (expansion, KRX ranking, filings, presentation, incremental render)."""
from __future__ import annotations

from datetime import date, datetime
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, MagicMock, patch

from backend.adapters.listed_products import match_listed_products
from backend.adapters.dart_business import BusinessDocument
from backend.adapters.world_market import MarketArticle, MarketNewsBatch
from backend.core.time import KST
from backend.llm.turn_output import industry_subject_pattern
from backend.services.chat.industry_answer import build_industry_reply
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

    async def test_casual_craving_replies_naturally_and_accepts_yes_and_button_consistently(self):
        from backend.services.chat.casual_bridge import parse_casual_bridge_response

        # Guardrail check: reject fabricated tickers or stock-pick phrasing
        self.assertIsNone(parse_casual_bridge_response('{"reply":"가람식품(004370) 수혜주 추천해요.","bridge":null}'))

        llm_bridge = {
            "text": (
                '{"reply":"갑자기 짜장면이 당길 때 있죠. 혹시 짜장라면이나 간편식을 만드는 국내 상장사도 궁금하세요?",'
                '"bridge":{"topic":"짜장라면","searchHints":["라면","간편식","면류"],'
                '"role":"manufacturing","listedOnly":true,"label":"짜장라면 제조 상장사 보기"}}'
            )
        }
        krx_rows = [
            {"name": "가람식품", "ticker": "004370", "products": "면류, 스낵류", "sector": "식품 제조업", "field": "product", "matchPriority": 1},
            {"name": "나래푸드", "ticker": "007310", "products": "면류, 간편식, 양념소스류", "sector": "식품 제조업", "field": "product", "matchPriority": 1},
        ]
        articles = [
            MarketArticle(
                title="[단독] 가람식품 ‘흑면’ 인기… 프리미엄 짜장라면 시장 확대",
                excerpt="가람식품이 생산하는 짜장라면 ‘흑면’이 국내 시장에서 꾸준한 판매를 이어가고 있다.",
                publisher="검수 경제지",
                published=datetime(2026, 11, 25, tzinfo=KST),
                url="https://example.com/news/noodle-1",
            ),
            MarketArticle(
                title="프리미엄 짜장라면 경쟁 치열",
                excerpt="나래푸드는 짜장라면 브랜드 ‘진한면’을 생산·판매하고 있다.",
                publisher="검수 경제지",
                published=datetime(2026, 11, 25, tzinfo=KST),
                url="https://example.com/news/noodle-2",
            ),
        ]
        krx_lookup_map = {
            "가람식품": {"name": "가람식품", "ticker": "004370"},
            "나래푸드": {"name": "나래푸드", "ticker": "007310"},
        }

        async def _krx_lookup(primary, *, expanded_patterns=()):
            if expanded_patterns:
                return krx_rows
            return []

        for followup_input in ("응", "궁금해", "짜장라면을 만드는 국내 상장사 알려줘"):
            with self.subTest(followup=followup_input):
                conversations = InMemoryConversationRepository()
                with patch("backend.services.chat.orchestrator.conversation_repo", conversations), \
                        patch("backend.services.chat.orchestrator.analysis_result_repo", InMemoryAnalysisResultRepository()), \
                        patch("backend.services.chat.casual_bridge.generate_response", AsyncMock(return_value=llm_bridge)), \
                        patch("backend.services.chat.industry_discovery.generate_response", AsyncMock(return_value=None)), \
                        patch("backend.services.chat.topic_expander.generate_response", AsyncMock(return_value=None)), \
                        patch("backend.services.chat.industry_discovery.listed_product_candidates", AsyncMock(side_effect=_krx_lookup)), \
                        patch("backend.services.chat.industry_discovery.fetch_market_news", AsyncMock(return_value=MarketNewsBatch(articles))), \
                        patch("backend.services.chat.industry_discovery.search_krx_stock_sync", side_effect=krx_lookup_map.get), \
                        patch("backend.services.chat.context_resolver.search_krx_stock_sync", return_value=None):
                    first = await process_chat_message("갑자기 짜장면이 먹고 싶어졌어", session_id=f"casual-{followup_input}")
                    self.assertEqual(first["message"]["responseMode"], "out_of_scope")
                    self.assertIn("짜장면", first["message"]["content"])
                    self.assertNotIn("어떤 관점으로 살펴볼까요", first["message"]["content"])
                    self.assertEqual(first["context"]["pendingAction"]["topic"], "짜장라면")
                    self.assertEqual(first["context"]["pendingAction"]["role"], "manufacturing")
                    self.assertEqual(first["context"]["pendingAction"]["searchHints"], ["라면", "간편식", "면류"])

                    second = await process_chat_message(followup_input, first["conversationId"], session_id=f"casual-{followup_input}")
                    self.assertEqual(second["message"]["responseMode"], "industry_discovery")
                    self.assertIn("가람식품", second["message"]["content"])
                    self.assertIn("나래푸드", second["message"]["content"])
                    self.assertIsNone(second["context"].get("pendingAction"))

    async def test_manufacturer_discovery_corroborates_parent_dart_and_news_while_strict_own_stays_strict(self):
        clear_topic_expansion_cache()
        krx_rows = [
            {"name": "다온식품", "ticker": "003230", "products": "라면, 스낵", "sector": "식품 제조업", "field": "product", "matchPriority": 1},
        ]
        news_only_mention = [
            MarketArticle(
                title="겨울철 인기 짜장라면 순위",
                excerpt="다온식품의 대표 짜장라면 ‘검은면’이 소비자 사이에서 꾸준한 호응을 얻고 있다.",
                publisher="검수 경제지",
                published=datetime(2026, 11, 25, tzinfo=KST),
                url="https://example.com/news/noodle-corroborated",
            ),
        ]
        dart_doc = BusinessDocument(
            company_name="다온식품",
            ticker="003230",
            corp_code="00112233",
            title="사업보고서 (2025.12)",
            receipt="20260320000099",
            published_on=date(2026, 3, 20),
            url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260320000099",
            paragraphs=("당사는 라면 및 스낵을 제조·판매하고 있습니다.",),
        )

        async def _krx_lookup(primary, *, expanded_patterns=()):
            return krx_rows if expanded_patterns else []

        with patch("backend.services.chat.orchestrator.conversation_repo", InMemoryConversationRepository()), \
                patch("backend.services.chat.orchestrator.analysis_result_repo", InMemoryAnalysisResultRepository()), \
                patch("backend.services.chat.industry_discovery.generate_response", AsyncMock(return_value=None)), \
                patch("backend.services.chat.topic_expander.generate_response",
                      AsyncMock(return_value={"text": '{"terms": ["라면", "면류"]}'})), \
                patch("backend.services.chat.industry_discovery.listed_product_candidates", AsyncMock(side_effect=_krx_lookup)), \
                patch("backend.services.chat.industry_discovery.fetch_market_news",
                      AsyncMock(return_value=MarketNewsBatch(news_only_mention))), \
                patch("backend.services.chat.industry_discovery.dart_api_key", return_value="test-key"), \
                patch("backend.services.chat.industry_discovery.load_business_documents",
                      AsyncMock(return_value={"003230": dart_doc})), \
                patch("backend.services.chat.industry_discovery.search_krx_stock_sync",
                      return_value={"name": "다온식품", "ticker": "003230"}), \
                patch("backend.services.chat.context_resolver.search_krx_stock_sync", return_value=None):
            reply = await process_chat_message("짜장라면을 만드는 국내 상장사 알려줘", session_id="mfg-corroborate")
            self.assertEqual(reply["message"]["responseMode"], "industry_discovery")
            self.assertIn("다온식품", reply["message"]["content"])
            self.assertIn("상위 품목 제조 공시", reply["message"]["content"])
            self.assertEqual(reply["message"]["industryPresentation"]["items"][0]["roleLabel"], "제품 연관 확인")

            strict = await process_chat_message("짜장라면을 직접 제조하는 국내 상장사만", session_id="mfg-strict")
            self.assertNotIn("다온식품", strict["message"]["content"])
            self.assertEqual(strict["message"]["sources"], [])

    async def test_large_krx_directory_ranks_news_mentioned_issuers_ahead_of_unmentioned_and_survives_rate_limit(self):
        clear_topic_expansion_cache()
        filler_rows = [
            {
                "name": f"무관식품{i}",
                "ticker": f"9000{i:02d}",
                "products": "가공식품, 기타식품",
                "sector": "식료품 제조업",
                "field": "product",
                "matchPriority": 3,
            }
            for i in range(15)
        ]
        target_rows = [
            {
                "name": "다온식품",
                "ticker": "003230",
                "products": "면류, 라면, 스낵",
                "sector": "식료품 제조업",
                "field": "product",
                "matchPriority": 1,
            },
            {
                "name": "가람식품",
                "ticker": "004370",
                "products": "라면, 간편식",
                "sector": "식료품 제조업",
                "field": "product",
                "matchPriority": 1,
            },
        ]
        all_krx = [*filler_rows, *target_rows]
        articles = [
            MarketArticle(
                title="다온식품 주가 관심… 짜장라면 ‘검은면’ 판매 확대",
                excerpt="다온식품의 대표 짜장라면 ‘검은면’이 꾸준한 호응을 이어가고 있다.",
                publisher="네이버증권",
                published=datetime(2026, 11, 25, tzinfo=KST),
                url="https://example.com/news/krx-rank-1",
            ),
            MarketArticle(
                title="가람식품, 신제품 마케팅 강화",
                excerpt="간편식 시장에서 짜장라면 ‘진한면’이 대형마트 판매 상위권에 올랐다.",
                publisher="네이버증권",
                published=datetime(2026, 11, 25, tzinfo=KST),
                url="https://example.com/news/krx-rank-2",
            ),
        ]
        dart_docs = {
            "003230": BusinessDocument(
                company_name="다온식품",
                ticker="003230",
                corp_code="00112233",
                title="사업보고서 (2025.12)",
                receipt="20260320000101",
                published_on=date(2026, 3, 20),
                url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260320000101",
                paragraphs=("다온식품은 면류를 제조·판매하는 종합식품기업입니다.",),
            ),
            "004370": BusinessDocument(
                company_name="가람식품",
                ticker="004370",
                corp_code="00112244",
                title="사업보고서 (2025.12)",
                receipt="20260320000102",
                published_on=date(2026, 3, 20),
                url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260320000102",
                paragraphs=("품목 | 생산능력 | 생산실적 | 가동률", "라면 및 간편식 | 500 | 420 | 84.0%"),
            ),
        }
        requested_dart_tickers: list[str] = []

        async def _load_docs(tickers):
            batch = list(tickers)
            requested_dart_tickers.extend(batch)
            return {t: dart_docs[t] for t in batch if t in dart_docs}

        async def _krx_lookup(primary, *, expanded_patterns=()):
            return all_krx if expanded_patterns else []

        llm_bridge = {
            "text": (
                '{"reply":"갑자기 짜장면이 생각나실 때가 있죠. 따끈하게 한 그릇 챙겨 드시면 좋겠어요.\\n\\n'
                '혹시 짜장라면이나 간편식을 만드는 국내 상장사도 궁금하세요?",'
                '"bridge":{"topic":"짜장라면","searchHints":["라면","면류","간편식"],'
                '"role":"manufacturing","listedOnly":true,"label":"짜장라면 제조 상장사 보기"}}'
            )
        }
        conversations = InMemoryConversationRepository()
        with patch("backend.services.chat.orchestrator.conversation_repo", conversations), \
                patch("backend.services.chat.orchestrator.analysis_result_repo", InMemoryAnalysisResultRepository()), \
                patch("backend.services.chat.casual_bridge.generate_response", AsyncMock(return_value=llm_bridge)), \
                patch("backend.services.chat.topic_expander.generate_response", AsyncMock(return_value=None)) as expander_llm, \
                patch("backend.services.chat.industry_discovery.generate_response",
                      AsyncMock(return_value={"text": "", "mode": "rate_limited"})), \
                patch("backend.services.chat.industry_discovery.listed_product_candidates", AsyncMock(side_effect=_krx_lookup)), \
                patch("backend.services.chat.industry_discovery.fetch_market_news",
                      AsyncMock(return_value=MarketNewsBatch(articles))), \
                patch("backend.services.chat.industry_discovery.dart_api_key", return_value="test-key"), \
                patch("backend.services.chat.industry_discovery.load_business_documents", AsyncMock(side_effect=_load_docs)), \
                patch("backend.services.chat.industry_discovery.search_krx_stock_sync", return_value=None), \
                patch("backend.services.chat.context_resolver.search_krx_stock_sync", return_value=None):
            first = await process_chat_message("갑자기 짜장면이 먹고싶어", session_id="krx-rank-e2e")
            second = await process_chat_message("응", first["conversationId"], session_id="krx-rank-e2e")

        # Bridge searchHints already matched KRX -> topic_expander LLM must NOT be called
        expander_llm.assert_not_awaited()
        # News-mentioned tickers must NOT be evicted by the 15 preceding KRX rows
        self.assertIn("003230", requested_dart_tickers[:8])
        self.assertIn("004370", requested_dart_tickers[:8])
        self.assertEqual(second["message"]["responseMode"], "industry_discovery")
        self.assertIn("다온식품", second["message"]["content"])
        self.assertIn("가람식품", second["message"]["content"])
        labels = [item["roleLabel"] for item in second["message"]["industryPresentation"]["items"]]
        self.assertEqual(labels, ["제품 연관 확인", "제품 연관 확인"])

    async def test_expand_topic_terms_does_not_cache_rate_limited_failure_and_uses_head_noun_fallback(self):
        clear_topic_expansion_cache()
        with patch(
            "backend.services.chat.topic_expander.generate_response",
            AsyncMock(return_value={"text": "", "mode": "rate_limited"}),
        ):
            failed = await expand_topic_terms("짜장라면")
        self.assertIn("라면", failed)

        with patch(
            "backend.services.chat.topic_expander.generate_response",
            AsyncMock(return_value={"text": '{"terms": ["라면", "면류", "간편식"]}'}),
        ) as recovered_gen:
            recovered = await expand_topic_terms("짜장라면")
        recovered_gen.assert_awaited_once()
        self.assertEqual(recovered, ("라면", "면류", "간편식"))

    async def test_casual_utterance_without_natural_bridge_closes_briefly(self):
        conversations = InMemoryConversationRepository()
        with patch("backend.services.chat.orchestrator.conversation_repo", conversations), \
                patch("backend.services.chat.orchestrator.analysis_result_repo", InMemoryAnalysisResultRepository()), \
                patch("backend.services.chat.casual_bridge.generate_response", AsyncMock(return_value=None)), \
                patch("backend.services.chat.context_resolver.search_krx_stock_sync", return_value=None):
            reply = await process_chat_message("오늘 너무 피곤하다", session_id="casual-tired")
            self.assertEqual(reply["message"]["responseMode"], "out_of_scope")
            self.assertNotIn("어떤 관점으로 살펴볼까요", reply["message"]["content"])
            self.assertIsNone(reply["context"].get("pendingAction"))
            self.assertEqual(reply["message"]["suggestions"], [])

    def test_fallback_casual_bridge_uses_warm_tone_and_listed_product_category(self):
        from backend.services.chat.casual_bridge import fallback_casual_bridge

        food = fallback_casual_bridge("갑자기 짜장면이 먹고싶어")
        self.assertIn("짜장면", food.text)
        self.assertNotIn("짜장면이 당길 때 있죠", food.text)
        self.assertNotIn("짜장면을 만드는 국내 상장사", food.text)
        self.assertIsNotNone(food.pending_action)
        self.assertEqual(food.pending_action["topic"], "가공식품")
        self.assertEqual(food.pending_action["role"], "direct")
        self.assertIn("라면", food.pending_action["searchHints"])

        tired = fallback_casual_bridge("오늘 너무 피곤하다")
        self.assertIsNone(tired.pending_action)
        self.assertIn("쉬어", tired.text)

        casual = fallback_casual_bridge("주말에 캠핑 가려고 해")
        self.assertIsNone(casual.pending_action)
        self.assertNotIn("지치셨", casual.text)

    async def test_consolidated_dart_phrasing_spaced_topic_fallback_and_turn_execution_trace(self):
        from backend.services.chat.industry_discovery import _compact_articles_for_llm
        from backend.services.finance.business_evidence import find_official_activity

        # 1. Consolidated DART phrasing ("당사 및 주요 종속회사는 ...") must match, while subsidiary-only stays rejected
        consolidated_doc = BusinessDocument(
            company_name="다온식품",
            ticker="003230",
            corp_code="00112233",
            title="사업보고서 (2025.12)",
            receipt="20260320000111",
            published_on=date(2026, 3, 20),
            url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260320000111",
            paragraphs=("당사 및 주요 종속회사는 라면 및 스낵을 제조·판매하고 있습니다.",),
        )
        proof = find_official_activity(consolidated_doc, "라면", ("manufacturing",))
        self.assertIsNotNone(proof)
        self.assertEqual(proof["role"], "manufacturing")

        subsidiary_only_doc = BusinessDocument(
            company_name="다온지주",
            ticker="009999",
            corp_code="00112299",
            title="사업보고서 (2025.12)",
            receipt="20260320000112",
            published_on=date(2026, 3, 20),
            url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260320000112",
            paragraphs=("당사의 종속회사는 정수기를 생산하고 있습니다.",),
        )
        self.assertIsNone(find_official_activity(subsidiary_only_doc, "정수기", ("manufacturing",)))

        # 2. Spaced multi-word topic fallback ("컴퓨터 부품" -> "컴퓨터") when LLM hits 429
        clear_topic_expansion_cache()
        with patch(
            "backend.services.chat.topic_expander.generate_response",
            AsyncMock(return_value={"text": "", "mode": "rate_limited"}),
        ):
            fallback_terms = await expand_topic_terms("컴퓨터 부품")
        self.assertIn("컴퓨터", fallback_terms)
        self.assertNotIn("부품", fallback_terms)

        # 3. Compact article payload trims count & excerpt length while prioritizing known companies
        raw_articles = [
            {"id": f"a{i}", "title": f"기사 {i}", "excerpt": "가" * 500}
            for i in range(25)
        ]
        raw_articles.append({"id": "target", "title": "다온식품 신제품", "excerpt": "나" * 400})
        compact = _compact_articles_for_llm(raw_articles, ("다온식품",), max_articles=10, max_excerpt=220)
        self.assertEqual(len(compact), 10)
        self.assertEqual(compact[0]["id"], "target")
        self.assertLessEqual(len(compact[0]["excerpt"]), 221)

        # 4. process_chat_message attaches executionTrace with steps and module paths
        conversations = InMemoryConversationRepository()
        with patch("backend.services.chat.orchestrator.conversation_repo", conversations), \
                patch("backend.services.chat.orchestrator.analysis_result_repo", InMemoryAnalysisResultRepository()), \
                patch("backend.services.chat.casual_bridge.generate_response", AsyncMock(return_value=None)), \
                patch("backend.services.chat.context_resolver.search_krx_stock_sync", return_value=None):
            reply = await process_chat_message("오늘 너무 피곤하다", session_id="trace-e2e")
        trace = reply["message"].get("executionTrace")
        self.assertIsInstance(trace, dict)
        self.assertEqual(trace["question"], "오늘 너무 피곤하다")
        stages = [step["stage"] for step in trace["steps"]]
        self.assertIn("context", stages)
        self.assertIn("casual_bridge", stages)
        self.assertTrue(all(step.get("module") for step in trace["steps"]))

    async def test_web_search_respects_turn_cooldown_and_discovery_recovers_compound_and_dual_official(self):
        from backend.adapters import industry_web
        from backend.core.execution_trace import finish_turn_trace, reset_turn_trace, start_turn_trace
        from backend.core.provider_guard import record_rate_limit, reset_turn_cooldowns, restore_turn_cooldowns
        from backend.services.finance.business_evidence import find_official_activity

        # 1. Groq web search skips immediately when turn cooldown is active and records skipped trace step
        trace_tok = start_turn_trace("간편식 제조사 알려줘")
        cool_tok = reset_turn_cooldowns()
        try:
            record_rate_limit("groq", retry_after=20.0)
            with patch("backend.adapters.industry_web.groq_settings",
                       return_value=MagicMock(api_key="test", model="openai/gpt-oss-20b")), \
                    patch("backend.adapters.industry_web.httpx.AsyncClient") as client_cls:
                lookup = await industry_web.search_business_pages("간편식", "manufacturing")
            client_cls.assert_not_called()
            self.assertEqual((lookup.pages, lookup.manufacturers), ([], []))
            trace = finish_turn_trace(intent="explore", response_mode="industry_discovery")
            self.assertTrue(any(s["stage"] == "web_search" and s["status"] == "skipped" for s in trace["steps"]))
        finally:
            restore_turn_cooldowns(cool_tok)
            reset_turn_trace(trace_tok)

        # 2. Consolidated DART filing matches general manufacturing on compound '가정간편식'
        #    while NOT falsely passing standalone own_production=True
        long_consolidated = BusinessDocument(
            company_name="다온푸드",
            ticker="003230",
            corp_code="00112233",
            title="사업보고서 (2025.12)",
            receipt="20260320000222",
            published_on=date(2026, 3, 20),
            url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260320000222",
            paragraphs=(
                "당사 및 연결종속회사는 국내외 식품 시장을 기반으로 라면, 스낵, 음료, 소스류 및 "
                "가정간편식(HMR) 등 다양한 식품을 직접 제조·판매하고 있습니다.",
            ),
        )
        proof_general = find_official_activity(long_consolidated, "간편식", ("manufacturing",))
        self.assertIsNotNone(proof_general)
        self.assertTrue(proof_general.get("consolidatedScope"))
        self.assertIsNone(find_official_activity(long_consolidated, "간편식", ("manufacturing",), own_production=True))

        # 3. '컴퓨터 부품 관련 주식': even if LLM expansion returns niche terms with 0 KRX hits,
        #    head-noun fallback ('컴퓨터') recovers KRX compound '개인용컴퓨터'
        clear_topic_expansion_cache()
        krx_pc_rows = [
            {
                "name": "한성컴퓨팅",
                "ticker": "099001",
                "products": "개인용컴퓨터, 메인보드, 주변기기",
                "sector": "컴퓨터 및 주변장치 제조업",
                "field": "product",
                "matchPriority": 1,
            },
        ]

        async def _pc_krx_lookup(primary, *, expanded_patterns=()):
            if any(p.search("개인용컴퓨터") for p in expanded_patterns):
                return krx_pc_rows
            return []

        with patch("backend.services.chat.orchestrator.conversation_repo", InMemoryConversationRepository()), \
                patch("backend.services.chat.orchestrator.analysis_result_repo", InMemoryAnalysisResultRepository()), \
                patch("backend.services.chat.topic_expander.generate_response",
                      AsyncMock(return_value={"text": '{"terms": ["GPU", "파워서플라이"]}'})), \
                patch("backend.services.chat.industry_discovery.generate_response", AsyncMock(return_value=None)), \
                patch("backend.services.chat.industry_discovery.listed_product_candidates", AsyncMock(side_effect=_pc_krx_lookup)), \
                patch("backend.services.chat.industry_discovery.fetch_market_news",
                      AsyncMock(return_value=MarketNewsBatch([]))), \
                patch("backend.services.chat.industry_discovery.search_business_pages",
                      AsyncMock(return_value=industry_web.BusinessLookup([], []))), \
                patch("backend.services.chat.industry_discovery.dart_api_key", return_value=""), \
                patch("backend.services.chat.industry_discovery.search_krx_stock_sync", return_value=None), \
                patch("backend.services.chat.context_resolver.search_krx_stock_sync", return_value=None):
            pc_reply = await process_chat_message("컴퓨터 부품 관련 주식을 알려줘", session_id="pc-parts-e2e")
        self.assertEqual(pc_reply["message"]["responseMode"], "industry_discovery")
        self.assertIn("한성컴퓨팅", pc_reply["message"]["content"])

        # 4. Dual-official corroboration: KRX direct '가정간편식' + DART parent '면류 제조' succeeds even with 0 news hits
        krx_hmr_rows = [
            {
                "name": "다온푸드",
                "ticker": "003230",
                "products": "가정간편식(HMR), 면류",
                "sector": "식료품 제조업",
                "field": "product",
                "matchPriority": 0,
            },
        ]
        dart_noodle = BusinessDocument(
            company_name="다온푸드",
            ticker="003230",
            corp_code="00112233",
            title="사업보고서 (2025.12)",
            receipt="20260320000223",
            published_on=date(2026, 3, 20),
            url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260320000223",
            paragraphs=("당사는 면류 및 스낵을 제조·판매하고 있습니다.",),
        )
        clear_topic_expansion_cache()
        with patch("backend.services.chat.orchestrator.conversation_repo", InMemoryConversationRepository()), \
                patch("backend.services.chat.orchestrator.analysis_result_repo", InMemoryAnalysisResultRepository()), \
                patch("backend.services.chat.topic_expander.generate_response",
                      AsyncMock(return_value={"text": '{"terms": ["면류", "가공식품"]}'})), \
                patch("backend.services.chat.industry_discovery.generate_response", AsyncMock(return_value=None)), \
                patch("backend.services.chat.industry_discovery.listed_product_candidates",
                      AsyncMock(return_value=krx_hmr_rows)), \
                patch("backend.services.chat.industry_discovery.fetch_market_news",
                      AsyncMock(return_value=MarketNewsBatch([]))), \
                patch("backend.services.chat.industry_discovery.search_business_pages",
                      AsyncMock(return_value=industry_web.BusinessLookup([], []))), \
                patch("backend.services.chat.industry_discovery.dart_api_key", return_value="test-key"), \
                patch("backend.services.chat.industry_discovery.load_business_documents",
                      AsyncMock(return_value={"003230": dart_noodle})), \
                patch("backend.services.chat.industry_discovery.search_krx_stock_sync",
                      return_value={"name": "다온푸드", "ticker": "003230"}), \
                patch("backend.services.chat.context_resolver.search_krx_stock_sync", return_value=None):
            hmr_reply = await process_chat_message("간편식을 만드는 국내 상장사 알려줘", session_id="hmr-dual-official")
        self.assertEqual(hmr_reply["message"]["responseMode"], "industry_discovery")
        self.assertIn("다온푸드", hmr_reply["message"]["content"])
        self.assertEqual(hmr_reply["message"]["industryPresentation"]["items"][0]["roleLabel"], "제품 연관 확인")

    async def test_semantic_intent_router_infers_before_scope_clarification_and_broad_korean_routing(self):
        from backend.adapters import industry_web
        from backend.services.chat.context_resolver import resolve_context

        # 1. Broad Korean stock/discovery/concept/market phrasings never collapse to scope_clarification
        with patch("backend.services.chat.context_resolver.search_krx_stock_sync", return_value=None):
            for query, expected_intent, expected_mode in (
                ("거울 관련 주식 알려줄 수 있어?", "general", "industry_discovery"),
                ("거울 관련주 찾아봐줘", "general", "industry_discovery"),
                ("거울 테마 주식 있어?", "general", "industry_discovery"),
                ("거울 쪽 주식 있어?", "general", "industry_discovery"),
                ("라면 회사 주식 있어?", "general", "industry_discovery"),
                ("컴퓨터 부품 종목 추천해줘", "general", "industry_discovery"),
                ("금리가 오르면 주식은 어떻게 돼?", "concept", ""),
                ("배당주 투자할 때 뭘 봐야 해?", "concept", ""),
                ("공매도가 주가에 미치는 영향 알려줘", "concept", ""),
                ("코스피랑 코스닥 차이가 뭐야?", "concept", ""),
                ("요즘 국내 증시 흐름 어때?", "market_summary", ""),
                ("파란색과 빨간색 차이는?", "general", "scope_clarification"),
                ("야구 경기 분석해줘.", "general", "scope_clarification"),
            ):
                with self.subTest(query=query):
                    res = resolve_context(query, {})
                    self.assertEqual(res["intent"], expected_intent)
                    self.assertEqual(res.get("responseMode") or "", expected_mode)

        # 2. Creative phrasing outside regex fast-paths goes to LLM Semantic Router FIRST,
        #    and THEN runs deterministic KRX/DART verification
        krx_mirror = [
            {
                "name": "세광미러",
                "ticker": "099888",
                "products": "차량용거울, 광학유리",
                "sector": "유리 제조업",
                "field": "product",
                "matchPriority": 0,
            },
        ]
        clear_topic_expansion_cache()
        router_json = (
            '{"route":"industry_discovery","topic":"거울","role":"direct",'
            '"listedOnly":true,"ownProduction":false,"searchHints":["거울","미러","유리"]}'
        )
        with patch("backend.services.chat.orchestrator.conversation_repo", InMemoryConversationRepository()), \
                patch("backend.services.chat.orchestrator.analysis_result_repo", InMemoryAnalysisResultRepository()), \
                patch("backend.services.chat.intent_router.generate_response",
                      AsyncMock(return_value={"text": router_json, "provider": "gemini", "mode": "gemini"})), \
                patch("backend.services.chat.topic_expander.generate_response", AsyncMock(return_value=None)), \
                patch("backend.services.chat.industry_discovery.generate_response", AsyncMock(return_value=None)), \
                patch("backend.services.chat.industry_discovery.listed_product_candidates",
                      AsyncMock(return_value=krx_mirror)), \
                patch("backend.services.chat.industry_discovery.fetch_market_news",
                      AsyncMock(return_value=MarketNewsBatch([]))), \
                patch("backend.services.chat.industry_discovery.search_business_pages",
                      AsyncMock(return_value=industry_web.BusinessLookup([], []))), \
                patch("backend.services.chat.industry_discovery.dart_api_key", return_value=""), \
                patch("backend.services.chat.industry_discovery.search_krx_stock_sync", return_value=None), \
                patch("backend.services.chat.context_resolver.search_krx_stock_sync", return_value=None):
            reply = await process_chat_message(
                "집 인테리어 거울 쪽으로 눈여겨볼 만한 곳이 있을까?",
                session_id="semantic-router-e2e",
            )
        self.assertEqual(reply["message"]["responseMode"], "industry_discovery")
        self.assertIn("세광미러", reply["message"]["content"])
        stages = [step["stage"] for step in (reply["message"].get("executionTrace") or {}).get("steps", [])]
        self.assertIn("intent_route", stages)

        # 3. LLM Semantic Router infers financial_concept on arbitrary financial phrasing
        concept_json = '{"route":"financial_concept","topic":"","role":"direct","listedOnly":false,"ownProduction":false,"searchHints":[]}'
        with patch("backend.services.chat.orchestrator.conversation_repo", InMemoryConversationRepository()), \
                patch("backend.services.chat.orchestrator.analysis_result_repo", InMemoryAnalysisResultRepository()), \
                patch("backend.services.chat.intent_router.generate_response",
                      AsyncMock(return_value={"text": concept_json, "provider": "gemini", "mode": "gemini"})), \
                patch("backend.services.chat.orchestrator.generate_response",
                      AsyncMock(return_value={"text": "유상증자는 회사가 새 주식을 발행해 자금을 조달하는 방식입니다.", "mode": "gemini", "provider": "gemini"})), \
                patch("backend.services.chat.context_resolver.search_krx_stock_sync", return_value=None):
            concept_reply = await process_chat_message("신주 발행하면 기존 주주 지분이 희석되나?", session_id="semantic-concept")
        self.assertNotEqual(concept_reply["message"].get("responseMode"), "scope_clarification")
        self.assertIn("유상증자", concept_reply["message"]["content"])

    async def test_semantic_normalized_topic_grounding_and_downstream_matching_end_to_end(self):
        from backend.adapters import industry_web

        clear_topic_expansion_cache()
        question = "요즘 자영업자들이 힘든거 같은데 자영업자들을 돕는 기업들을 추천해줘"
        router_json = (
            '{"route":"industry_discovery","anchorSpan":"자영업자들을 돕는","topic":"자영업자 지원",'
            '"role":"direct","listedOnly":true,"ownProduction":false,'
            '"searchHints":["POS","결제 단말기","키오스크","소상공인"]}'
        )
        krx_pos = [
            {
                "name": "한빛결제",
                "ticker": "088123",
                "products": "POS 단말기, 키오스크, 소상공인 결제 솔루션",
                "sector": "컴퓨터 및 주변장치 제조업",
                "field": "product",
                "matchPriority": 1,
            },
        ]
        news_pos = [
            MarketArticle(
                title="한빛결제, 소상공인 매장용 키오스크·POS 단말기 공급 확대",
                excerpt="한빛결제는 소상공인 매장을 대상으로 키오스크와 POS 결제 단말기 사업을 영위하고 있다.",
                publisher="검수 경제지",
                published=datetime(2026, 11, 26, tzinfo=KST),
                url="https://example.com/news/pos-kiosk-1",
            ),
        ]

        async def _krx_lookup(primary, *, expanded_patterns=()):
            if any(p.search("POS 단말기, 키오스크, 소상공인 결제 솔루션") for p in expanded_patterns):
                return krx_pos
            return []

        with patch("backend.services.chat.orchestrator.conversation_repo", InMemoryConversationRepository()), \
                patch("backend.services.chat.orchestrator.analysis_result_repo", InMemoryAnalysisResultRepository()), \
                patch("backend.services.chat.intent_router.generate_response",
                      AsyncMock(return_value={"text": router_json, "provider": "groq", "mode": "groq"})), \
                patch("backend.services.chat.topic_expander.generate_response", AsyncMock(return_value=None)), \
                patch("backend.services.chat.industry_discovery.generate_response", AsyncMock(return_value=None)), \
                patch("backend.services.chat.industry_discovery.listed_product_candidates", AsyncMock(side_effect=_krx_lookup)), \
                patch("backend.services.chat.industry_discovery.fetch_market_news",
                      AsyncMock(return_value=MarketNewsBatch(news_pos))), \
                patch("backend.services.chat.industry_discovery.search_business_pages",
                      AsyncMock(return_value=industry_web.BusinessLookup([], []))), \
                patch("backend.services.chat.industry_discovery.dart_api_key", return_value=""), \
                patch("backend.services.chat.industry_discovery.search_krx_stock_sync",
                      return_value={"name": "한빛결제", "ticker": "088123"}), \
                patch("backend.services.chat.context_resolver.search_krx_stock_sync", return_value=None):
            reply = await process_chat_message(question, session_id="self-employed-e2e")

        self.assertEqual(reply["message"]["responseMode"], "industry_discovery")
        self.assertNotIn("어떤 관점으로 살펴볼까요", reply["message"]["content"])
        self.assertIn("한빛결제", reply["message"]["content"])
        trace = reply["message"].get("executionTrace") or {}
        intent_steps = [step for step in trace.get("steps", []) if step.get("stage") == "intent_route"]
        self.assertEqual(len(intent_steps), 1)
        self.assertEqual(intent_steps[0]["status"], "ok")
        self.assertEqual(intent_steps[0]["detail"].get("anchorSpan"), "자영업자들을 돕는")


if __name__ == "__main__":
    unittest.main()


