"""Integration & UI contract tests for Plan 14 Stages A-D (expansion, KRX ranking, filings, presentation, incremental render)."""
from __future__ import annotations

from dataclasses import replace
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
from backend.services.chat.industry_discovery import _compact_articles_for_llm, discover_industry_companies
from backend.services.chat.orchestrator import process_chat_message
from backend.services.chat.topic_expander import (
    clear_topic_expansion_cache,
    expand_topic_terms,
    parse_expanded_terms,
)
from backend.services.finance.business_evidence import _issuer_production_record, find_official_activity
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

    async def test_manufacturing_uses_parent_and_product_evidence_only_as_partial_context(self):
        question = "휴대용 정수기를 만드는 국내 상장사 알려줘"
        request = {"topic": "휴대용 정수기", "role": "manufacturing", "listedOnly": True}
        rows = tuple((f"품목업체{i}", f"{i:06}", "정수기", "가전 제조업") for i in range(1, 10)) + (
                ("가람전자", "123456", "정수기", "가전 제조업"),
                ("나래기기", "654321", "정수기", "기기 제조업"),
                ("다온전자", "123457", "정수기", "가전 제조업"))
        articles = [
            MarketArticle("휴대용 정수기 시장 동향", sentence, "검수 보도",
                          datetime(2026, 11, 25, tzinfo=KST), f"https://example.org/news/{index}")
            for index, sentence in enumerate((
                "가람전자의 대표 휴대용 정수기 ‘가람클린’이 소비자 사이에서 꾸준한 호응을 얻고 있다.",
                "나래기기의 휴대용 정수기 ‘나래클린’은 정기 전시회에서 소개됐다.",
                "다온전자는 휴대용 정수기 시장의 성장세를 관찰했다.",
            ))
        ]
        filing = BusinessDocument("123456", "가람전자", "01234567", "r1", "사업보고서", date(2026, 3, 1),
                                  "https://example.org/filing", ("당사는 정수기를 직접 제조하고 있습니다.",))
        module = "backend.services.chat.industry_discovery"
        with patch.object(listed_products, "_cache", rows), patch.object(listed_products, "_expires", float("inf")), \
                patch(f"{module}.expand_topic_terms", AsyncMock(return_value=("정수기",))) as expand, \
                patch(f"{module}.fetch_market_news", AsyncMock(return_value=MarketNewsBatch(articles))), \
                patch(f"{module}.search_business_pages", AsyncMock(return_value=BusinessLookup([], []))), \
                patch(f"{module}.generate_response", AsyncMock(return_value=None)), \
                patch(f"{module}.dart_api_key", return_value="configured"), \
                patch(f"{module}.load_business_documents", AsyncMock(return_value={"123456": filing})) as filings:
            result = await discover_industry_companies(question, request)
            items = result["industryPresentation"]["items"]
            self.assertEqual([item["listing"]["name"] for item in items], ["가람전자", "나래기기"])
            self.assertTrue(all(item["listing"]["activity"] == "제품 연관 확인" for item in items))
            self.assertTrue(all(len(item["sourceIds"]) == 2 for item in items))
            self.assertIn("제조 여부는 확인하지 못했어요", result["industryAnswer"])
            self.assertIn("공시에서 ‘정수기’의 제조를 확인", result["industryAnswer"])
            self.assertIn("한국거래소 상장법인 목록", result["industryAnswer"])
            self.assertNotIn("industryNarrativeRequest", result)
            self.assertEqual(result["industryGeneration"]["diagnostics"]["krxMatched"], len(rows))
            self.assertEqual(next(filings.await_args_list[0].args[0]), "123456")
            expand.assert_awaited_once()

            for strict in ({"ownProduction": True}, {"onlyMatching": True}):
                verified = await discover_industry_companies(question, {**request, **strict})
                self.assertEqual(verified["industryPresentation"]["items"], [])

    def test_parse_expanded_terms_filters_stock_picks_and_caps_count(self):
        parsed = parse_expanded_terms(
            '{"terms": ["제조업", "제조 업체", "제품", "유도무기", "방위산업", "수혜주", "005930", "항공엔진", "전차", "장갑차", "레이더", "초과항목"]}',
            "방산",
        )
        self.assertNotIn("수혜주", parsed)
        self.assertNotIn("005930", parsed)
        self.assertNotIn("방산", parsed)
        self.assertTrue({"제조업", "제조 업체", "제품"}.isdisjoint(parsed))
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

    async def test_failed_expansion_does_not_block_retry(self):
        provider = AsyncMock(side_effect=[{"text": "", "status": 429}, {"text": '{"terms":["자동포장"]}'}])
        with patch("backend.services.chat.topic_expander.generate_response", provider):
            fallback = await expand_topic_terms("진공포장")
            recovered = await expand_topic_terms("진공포장")
            cached = await expand_topic_terms("진공포장")
        self.assertNotIn("자동포장", fallback)
        self.assertEqual(recovered, ("자동포장",))
        self.assertEqual(cached, recovered)
        self.assertEqual(provider.await_count, 2)

        with patch("backend.services.chat.topic_expander.generate_response", AsyncMock(return_value={"mode": "rate_limited"})):
            self.assertIn("컴퓨터", await expand_topic_terms("컴퓨터 부품"))

    def test_model_gets_a_bounded_news_sample_with_original_source_ids(self):
        subject = industry_subject_pattern("정수기")
        original = [{"id": str(i), "title": "일반 제품", "excerpt": "가" * 300} for i in range(12)]
        original[-1]["excerpt"] += " 정수기를 생산하고 있다."
        sent = _compact_articles_for_llm(original, subject)
        self.assertEqual(len(sent), 10)
        self.assertEqual(sent[0]["id"], original[-1]["id"])
        self.assertIn("정수기", sent[0]["excerpt"])
        self.assertTrue(all(len(row["excerpt"]) <= 220 for row in sent))
        self.assertGreater(len(original[-1]["excerpt"]), 220)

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

    def test_filing_activity_and_table_alone_have_bounded_scope(self):
        doc = BusinessDocument("123456", "가람전자", "01234567", "r1", "사업보고서", date(2026, 3, 1),
                               "https://example.org/filing", ())
        for sentence in ("당사는 자전거를 제조·판매하는 종합기업입니다.",
                         "당사의 주요 사업은 자전거 제조 및 판매입니다."):
            self.assertIsNotNone(find_official_activity(replace(doc, paragraphs=(sentence,)), "자전거", ("manufacturing",)))
        third_party = replace(doc, paragraphs=("당사는 자전거를 제조·판매하는 종합기업의 지분을 보유합니다.",))
        self.assertIsNone(find_official_activity(third_party, "자전거", ("manufacturing",)))
        table = replace(doc, paragraphs=("품목 | 생산능력 | 생산실적 | 가동률", "자전거 | 120 | 100 | 83%"))
        self.assertEqual(find_official_activity(table, "자전거", ("manufacturing",))["product"], "자전거")
        self.assertIsNone(find_official_activity(table, "자전거", ("manufacturing",), own_production=True))
        subsidiary = replace(table, paragraphs=("종속회사 생산실적", *table.paragraphs))
        self.assertIsNone(find_official_activity(subsidiary, "자전거", ("manufacturing",)))

        group = replace(doc, paragraphs=("당사 및 주요 종속회사는 자전거를 제조·판매하고 있습니다.",))
        activity = find_official_activity(group, "자전거", ("manufacturing",))
        self.assertIn("연결 범위", activity["businessSummary"])
        self.assertFalse(activity["ownsProduction"])
        self.assertIsNone(find_official_activity(group, "자전거", ("manufacturing",), own_production=True))
        other = replace(doc, paragraphs=("당사의 종속회사는 자전거를 제조·판매하고 있습니다.",))
        self.assertIsNone(find_official_activity(other, "자전거", ("manufacturing",)))


class ProviderTraceTests(IsolatedAsyncioTestCase):
    async def test_groq_429_from_web_lookup_skips_generation_until_next_turn(self):
        from types import SimpleNamespace
        from httpx import Response
        from backend.adapters.industry_web import search_business_pages
        from backend.core.execution_trace import finish_turn_trace, reset_turn_trace, start_turn_trace
        from backend.core.provider_guard import reset_turn_cooldowns, restore_turn_cooldowns
        from backend.llm.generation import generate_response

        with patch("backend.adapters.industry_web.groq_settings",
                   return_value=SimpleNamespace(api_key="fixture", model="openai/gpt-oss-20b")), \
                patch("backend.adapters.industry_web.httpx.AsyncClient") as client, \
                patch("backend.llm.generation.generate_gemini_response", AsyncMock(return_value=None)), \
                patch("backend.llm.generation.generate_groq_response",
                      AsyncMock(return_value={"text": "답변", "mode": "groq"})) as groq:
            post = client.return_value.__aenter__.return_value.post
            post.return_value = Response(429, headers={"Retry-After": "20"})
            trace_token, providers = start_turn_trace(), reset_turn_cooldowns()
            try:
                await search_business_pages("정수기", "manufacturing", verify_manufacturers=True)
                result = await generate_response("정수기", "general", False, {})
                self.assertTrue(result["cooldown"])
                groq.assert_not_awaited()
                post.assert_awaited_once()
                steps = finish_turn_trace()["steps"]
                self.assertEqual(steps[0]["error"], "HTTP 429")
                self.assertEqual(steps[-1]["status"], "skipped")
            finally:
                restore_turn_cooldowns(providers)
                reset_turn_trace(trace_token)
            next_result = await generate_response("다음 질문", "general", False, {})
            self.assertEqual(next_result["text"], "답변")
            groq.assert_awaited_once()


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
    async def test_casual_offer_uses_same_verified_search_for_acceptance_and_button(self):
        from backend.services.chat.casual_bridge import parse_casual_bridge_response

        self.assertIsNone(parse_casual_bridge_response('{"reply":"농심(004370) 수혜주 추천해요.","bridge":null}'))
        for message, broad_topic, expected in (("짜장면이 먹고 싶어", "짜장면", "간편식"),
                                               ("코코아가 마시고 싶어", "식품", "음료")):
            plan = parse_casual_bridge_response(
                f'{{"reply":"그럴 때가 있죠.","bridge":{{"topic":"{broad_topic}","role":"direct"}}}}',
                message=message,
            )
            self.assertEqual(plan.pending_action["topic"], expected)
        llm_bridge = {"text": (
            '{"reply":"갑자기 짜장면이 당길 때 있죠.",'
            '"bridge":{"topic":"짜장라면","searchHints":["면류","간편식"],"role":"manufacturing"}}'
        )}
        rows = (("가람", "123456", "면류", "식품 제조업"), ("나래", "654321", "간편식", "식품 제조업"))
        filing = BusinessDocument("123456", "가람", "01234567", "r1", "사업보고서", date(2026, 3, 1),
                                  "https://example.org/filing", ("당사는 짜장라면을 직접 제조하고 있습니다.",))
        module = "backend.services.chat.industry_discovery"

        with patch("backend.services.chat.orchestrator.conversation_repo", InMemoryConversationRepository()), \
                patch("backend.services.chat.orchestrator.analysis_result_repo", InMemoryAnalysisResultRepository()), \
                patch("backend.services.chat.casual_bridge.generate_response", AsyncMock(return_value=llm_bridge)), \
                patch("backend.services.chat.orchestrator.generate_response", AsyncMock(return_value=None)), \
                patch("backend.services.chat.context_resolver.search_krx_stock_sync", return_value=None), \
                patch.object(listed_products, "_cache", rows), patch.object(listed_products, "_expires", float("inf")), \
                patch(f"{module}.expand_topic_terms", AsyncMock(return_value=())), \
                patch(f"{module}.fetch_market_news", AsyncMock(return_value=MarketNewsBatch([]))) as news, \
                patch(f"{module}.search_business_pages", AsyncMock(return_value=BusinessLookup([], []))), \
                patch(f"{module}.dart_api_key", return_value="configured"), \
                patch(f"{module}.load_business_documents", AsyncMock(return_value={"123456": filing})):
            for index, accept in enumerate(("응", "궁금해", None)):
                session = f"casual-food-{index}"
                first = await process_chat_message("갑자기 짜장면이 먹고 싶어졌어", session_id=session)
                self.assertEqual(first["message"]["responseMode"], "out_of_scope")
                self.assertEqual(first["message"]["content"],
                                 "갑자기 짜장면이 당길 때 있죠. 혹시 짜장라면을 만드는 국내 상장사도 궁금하세요?")
                pending = first["context"]["pendingAction"]
                self.assertEqual(pending["searchHints"], ["면류", "간편식"])
                self.assertEqual(pending["role"], "manufacturing")
                choice = accept or first["message"]["suggestions"][0]["text"]
                second = await process_chat_message(choice, first["conversationId"], session_id=session)
                self.assertEqual(second["message"]["responseMode"], "industry_discovery")
                self.assertIn("가람", second["message"]["content"], msg=f"Acceptance: {choice}")
                self.assertNotIn("나래", second["message"]["content"])
                self.assertTrue(any("면류" in query for query in news.await_args.args[1]))
                self.assertIsNone(second["context"].get("pendingAction"))

    async def test_casual_reply_without_a_product_does_not_offer_a_search(self):
        with patch("backend.services.chat.orchestrator.conversation_repo", InMemoryConversationRepository()), \
                patch("backend.services.chat.orchestrator.analysis_result_repo", InMemoryAnalysisResultRepository()), \
                patch("backend.services.chat.casual_bridge.generate_response", AsyncMock(return_value=None)), \
                patch("backend.services.chat.context_resolver.search_krx_stock_sync", return_value=None):
            reply = await process_chat_message("오늘 너무 피곤하다", session_id="casual-tired")
        self.assertEqual(reply["message"]["responseMode"], "out_of_scope")
        self.assertIn("지치셨겠어요", reply["message"]["content"])
        self.assertIsNone(reply["context"].get("pendingAction"))
        self.assertEqual(reply["message"]["suggestions"], [])
        trace = reply["message"]["executionTrace"]
        self.assertEqual([step["stage"] for step in trace["steps"]], ["context", "fallback"])
        self.assertNotIn("오늘 너무 피곤하다", str(trace))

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



class SemanticIntentRoutingTests(IsolatedAsyncioTestCase):
    def test_offline_routes_keep_market_company_and_concept_distinct(self):
        from backend.services.chat.context_resolver import resolve_context

        cases = (
            ("거울 관련 주식 알려줄 수 있어?", "general", "industry_discovery", "거울"),
            ("거울 관련주 찾아봐줘", "general", "industry_discovery", "거울"),
            ("휴대용 정수기 테마 주식 있어?", "general", "industry_discovery", "휴대용 정수기"),
            ("라면 회사 주식 있어?", "general", "industry_discovery", "라면"),
            ("금리가 오르면 주식은 어떻게 돼?", "concept", "", None),
            ("배당주 투자할 때 뭘 봐야 해?", "concept", "", None),
            ("코스피랑 코스닥 차이가 뭐야?", "concept", "", None),
            ("요즘 국내 증시 흐름 어때?", "market_summary", "", None),
            ("삼성전자 주식 알려줘", "analyze", "", None),
        )
        for question, intent, mode, topic in cases:
            with self.subTest(question=question):
                resolved = resolve_context(question, {})
                self.assertEqual(resolved["intent"], intent)
                self.assertEqual(resolved.get("responseMode", ""), mode)
                self.assertEqual((resolved.get("industryDiscovery") or {}).get("topic"), topic)

    async def test_model_topic_reaches_verification_and_cannot_confirm_company(self):
        question = "거울을 주력으로 하는 회사를 좀 추려볼래?"
        module = "backend.services.chat.industry_discovery"
        rows = (("가람", "123456", "유리 소재", "유리 제조업"),
                ("나래", "654321", "유리 소재", "유리 제조업"))
        filing = BusinessDocument("123456", "가람", "01234567", "r1", "사업보고서", date(2026, 3, 1),
                                  "https://example.org/filing", ("당사는 거울을 직접 제조하고 있습니다.",))
        generated = {
            "provider": "gemini",
            "text": ('{"route":"industry_discovery","topic":"거울","role":"direct",'
                     '"searchHints":["유리 소재","123456","수혜주"]}'),
        }
        with (
                patch("backend.services.chat.orchestrator.conversation_repo", InMemoryConversationRepository()),
                patch("backend.services.chat.orchestrator.analysis_result_repo", InMemoryAnalysisResultRepository()),
                patch("backend.services.chat.intent_router.generate_response", AsyncMock(return_value=generated)) as router,
                patch("backend.services.chat.industry_answer.generate_response", AsyncMock(return_value=None)),
                patch("backend.services.chat.orchestrator.generate_response", AsyncMock(return_value=None)),
                patch(f"{module}.generate_response", AsyncMock(return_value=None)),
                patch(f"{module}.fetch_market_news", AsyncMock(return_value=MarketNewsBatch([]))),
                patch(f"{module}.search_business_pages", AsyncMock(return_value=BusinessLookup([], []))),
                patch(f"{module}.dart_api_key", return_value="configured"),
                patch(f"{module}.load_business_documents", AsyncMock(return_value={"123456": filing})),
                patch.object(listed_products, "_cache", rows), patch.object(listed_products, "_expires", float("inf")),
        ):
            result = await process_chat_message(question, session_id="semantic-evidence")
        router.assert_awaited_once_with(question, "intent_route", False, {"intentRouting": True})
        self.assertNotIn("error", result)
        answer = result["message"]
        self.assertEqual(answer["responseMode"], "industry_discovery")
        items = answer["industryPresentation"]["items"]
        self.assertEqual([item["listing"]["ticker"] for item in items], ["123456"])
        self.assertEqual(result["context"]["industryDiscoveryFocus"]["request"]["searchHints"], ["유리 소재"])
        route, = [step for step in answer["executionTrace"]["steps"] if step["stage"] == "intent_route"]
        self.assertEqual(route["detail"], {"outcome": "industry_discovery", "provider": "gemini"})
        self.assertNotIn(question, str(route))

    async def test_ambiguity_guard_and_model_failure_keep_existing_resolution(self):
        from backend.services.chat.context_resolver import resolve_context
        from backend.services.chat.intent_router import infer_ambiguous_intent

        with patch("backend.services.chat.intent_router.generate_response", AsyncMock()) as router:
            for question in ("PER이 뭐야?", "감자칩 칼로리가 궁금해", "드론 관련주 알려줘"):
                baseline = resolve_context(question, {})
                self.assertEqual(await infer_ambiguous_intent(question, {}, baseline), (baseline, {}))
            router.assert_not_awaited()

            cases = (
                ("거울을 주력으로 하는 회사를 좀 추려볼래?",
                 '{"route":"industry_discovery","topic":"로봇","role":"direct"}', "unbound_route"),
                ("거울을 직접제조해 파는 국내 상장사 후보를 살펴볼래?",
                 '{"route":"industry_discovery","topic":"거울","role":"direct"}', "unbound_route"),
                ("거울을 직접제조해 파는 국내 상장사 후보를 살펴볼래?",
                 '{"route":"industry_discovery","topic":"거울","role":"development"}', "unbound_route"),
                ("거울을 주력으로 하는 회사를 좀 추려볼래?", '{"route":"unknown_action"}', "invalid_route"),
                ("거울을 주력으로 하는 회사를 좀 추려볼래?", "", "rate_limited"),
                ("거울을 주력으로 하는 회사를 좀 추려볼래?", "", "validation_rejected"),
            )
            for question, body, outcome in cases:
                with self.subTest(question=question, outcome=outcome):
                    baseline = resolve_context(question, {})
                    self.assertEqual(baseline.get("responseMode"), "scope_clarification")
                    router.return_value = {"text": body, "provider": "groq", "mode": outcome}
                    result, metadata = await infer_ambiguous_intent(question, {}, baseline)
                    expected = baseline if outcome == "unbound_route" else {**baseline, "responseMode": "intent_unavailable"}
                    self.assertEqual(result, expected)
                    self.assertEqual(metadata["outcome"], outcome)

    async def test_groq_has_its_own_time_after_gemini_timeout(self):
        import asyncio

        from backend.core.execution_trace import finish_turn_trace, reset_turn_trace, start_turn_trace
        from backend.llm import generation

        async def slow_response(*args):
            await asyncio.Event().wait()

        groq_reply = {"text": '{"route":"market_brief"}', "mode": "groq"}
        trace_token = start_turn_trace()
        try:
            with (
                patch.object(generation, "_INTENT_ROUTE_TIMEOUTS", {"gemini": 0.01, "groq": 0.1}),
                patch.object(generation, "generate_gemini_response", AsyncMock(side_effect=slow_response)),
                patch.object(generation, "generate_groq_response", AsyncMock(return_value=groq_reply)) as groq,
            ):
                result = await generation.generate_response("해외 증시 흐름", "intent_route", False, {"intentRouting": True})
            self.assertEqual(result["text"], groq_reply["text"])
            self.assertEqual(result["provider"], "groq")
            self.assertEqual(result["fallbackReason"], "timeout")
            groq.assert_awaited_once()
            step, = finish_turn_trace()["steps"]
            self.assertEqual(step["detail"]["fallbackReason"], "timeout")
            self.assertEqual(step["detail"]["provider"], "groq")
        finally:
            reset_turn_trace(trace_token)

    async def test_provider_failure_is_reported_without_financial_menu(self):
        import asyncio

        from backend.llm import generation

        async def slow_response(*args):
            await asyncio.Event().wait()

        question = "상권 분석 서비스를 주력으로 하는 회사들을 좀 추려볼래?"
        with (
            patch("backend.services.chat.orchestrator.conversation_repo", InMemoryConversationRepository()),
            patch("backend.services.chat.orchestrator.analysis_result_repo", InMemoryAnalysisResultRepository()),
            patch.object(generation, "_INTENT_ROUTE_TIMEOUTS", {"gemini": 0.01, "groq": 0.01}),
            patch.object(generation, "generate_gemini_response", AsyncMock(side_effect=slow_response)),
            patch.object(generation, "generate_groq_response", AsyncMock(side_effect=slow_response)) as groq,
            patch("backend.services.chat.orchestrator.discover_industry_companies", AsyncMock()) as discover,
        ):
            result = await process_chat_message(question, session_id="intent-timeout-budget")
        groq.assert_awaited_once()
        discover.assert_not_awaited()
        answer = result["message"]
        self.assertEqual(answer["responseMode"], "intent_unavailable")
        self.assertIn("같은 질문을 다시", answer["content"])
        steps = answer["executionTrace"]["steps"]
        provider_call, = [step for step in steps if step["stage"] == "llm"]
        self.assertEqual(provider_call["detail"]["fallbackReason"], "timeout")
        self.assertEqual(provider_call["detail"]["mode"], "timeout")

    async def test_global_request_keeps_region_and_detaches_prior_industry(self):
        from backend.services.chat.context_resolver import resolve_context
        from backend.services.chat.intent_router import infer_ambiguous_intent

        question = "여러 나라의 주요 주식 시장은 요사이 어떤 형편이야?"
        context = {"industryDiscoveryFocus": {"request": {"topic": "거울"}}, "intent": "general"}
        baseline = resolve_context(question, context)
        with patch("backend.services.chat.intent_router.generate_response", AsyncMock()) as router:
            router.return_value = {"text": '{"route":"market_summary"}', "provider": "gemini"}
            self.assertEqual((await infer_ambiguous_intent(question, context, baseline))[0], baseline)
            router.return_value["text"] = '{"route":"market_brief"}'
            resolved, metadata = await infer_ambiguous_intent(question, context, baseline)
        self.assertEqual(metadata["outcome"], "market_brief")
        self.assertEqual(resolved["intent"], "market_brief")
        self.assertIsNone(resolved["nextContext"]["industryDiscoveryFocus"])
