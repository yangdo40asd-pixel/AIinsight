"""End-to-end integration tests for Plan 15: AI-first theme matching, single-call budget, and altAxes follow-up."""
from __future__ import annotations

from datetime import datetime
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from backend.adapters import industry_web
from backend.adapters.world_market import MarketArticle, MarketNewsBatch
from backend.core.time import KST
from backend.services.chat.orchestrator import process_chat_message
from backend.services.chat.topic_expander import clear_topic_expansion_cache
from db.repositories import InMemoryAnalysisResultRepository, InMemoryConversationRepository


class Plan15AiFirstThemeInferenceE2ETests(IsolatedAsyncioTestCase):
    async def test_catalog_theme_semantic_match_maps_datacenter_power_shortage_to_power_infra(self):
        router_json = (
            '{"route":"catalog_theme","anchorSpan":"전기가 부족","catalogThemeId":"power-infra",'
            '"themeRationale":"AI 데이터센터 확산으로 전력망과 변압기 수요가 커지는 전력설비 테마와 연결됩니다."}'
        )
        fake_evidence = {
            "intent": "explore",
            "theme": {"id": "power-infra", "name": "전력설비", "description": "변압기 및 전력망"},
            "companies": [
                {"id": "hd-hyundai-electric", "name": "HD현대일렉트릭", "ticker": "267260", "roleTag": "변압기"},
                {"id": "ls-electric", "name": "LS일렉트릭", "ticker": "010120", "roleTag": "배전·전력기기"},
            ],
            "financials": [],
            "news": [],
            "sources": [],
            "liveQuotes": {},
            "isLive": False,
        }
        with patch("backend.services.chat.orchestrator.conversation_repo", InMemoryConversationRepository()), \
                patch("backend.services.chat.orchestrator.analysis_result_repo", InMemoryAnalysisResultRepository()), \
                patch("backend.services.chat.intent_router.generate_response",
                      AsyncMock(return_value={"text": router_json, "provider": "gemini", "mode": "gemini"})), \
                patch("backend.services.chat.orchestrator.plan_evidence", AsyncMock(return_value=fake_evidence)), \
                patch("backend.services.chat.orchestrator.generate_response", AsyncMock(return_value=None)), \
                patch("backend.services.chat.context_resolver.search_krx_stock_sync", return_value=None):
            reply = await process_chat_message(
                "AI 데이터센터 때문에 전기가 부족하다는데 관련 기업 있어?",
                session_id="plan15-catalog-power",
            )

        self.assertNotEqual(reply["message"].get("responseMode"), "scope_clarification")
        self.assertEqual(reply["context"].get("themeId"), "power-infra")
        self.assertEqual(reply["context"].get("intent"), "explore")
        self.assertIn("전력설비", reply["message"]["content"])
        self.assertIn("AI 데이터센터 확산으로 전력망", reply["message"]["content"])
        trace = reply["message"].get("executionTrace") or {}
        context_steps = [s for s in trace.get("steps", []) if s.get("stage") == "context"]
        self.assertEqual(context_steps[0]["detail"]["routingMode"], "ai_first")

    async def test_situational_query_single_call_budget_rationale_and_alt_axis_chip_followup(self):
        clear_topic_expansion_cache()
        question = "요즘 자영업자들이 힘든거 같은데 자영업자들을 돕는 기업들을 추천해줘"
        router_json = (
            '{"route":"industry_discovery","anchorSpan":"자영업자들을 돕는","catalogThemeId":null,'
            '"topic":"결제 단말기·매장 운영 플랫폼",'
            '"themeRationale":"소상공인 매장 운영 부담을 줄이는 결제 단말기·무인 키오스크 분야와 연결됩니다.",'
            '"role":"manufacturing","listedOnly":true,"ownProduction":false,'
            '"searchHints":["POS","결제 단말기","키오스크","전자결제"],'
            '"altAxes":[{"topic":"식자재 유통","searchHints":["식자재","급식","식품유통"],"label":"식자재 유통 상장사 보기"}]}'
        )
        krx_pos = [
            {
                "name": "한빛결제",
                "ticker": "088123",
                "products": "POS 단말기, 키오스크, 전자결제",
                "sector": "컴퓨터 및 주변장치 제조업",
                "field": "product",
                "matchPriority": 1,
            },
            {"name": "푸른결제", "ticker": "088124", "products": "POS 단말기",
             "sector": "컴퓨터 및 주변장치 제조업", "field": "product", "matchPriority": 1},
        ]
        krx_food = [
            {
                "name": "다온식자재",
                "ticker": "088456",
                "products": "식자재 유통, 단체급식, 식품유통",
                "sector": "음식료품 도매업",
                "field": "product",
                "matchPriority": 1,
            },
        ]
        news_pos = [
            MarketArticle(
                title="한빛결제, 소상공인 매장용 키오스크·POS 단말기 공급 확대",
                excerpt="한빛결제는 소상공인 매장에 POS 결제 단말기를 공급하고 있다.",
                publisher="검수 경제지",
                published=datetime(2026, 11, 27, tzinfo=KST),
                url="https://example.com/news/pos-plan15",
            ),
        ]
        news_food = [
            MarketArticle(
                title="다온식자재, 외식 자영업자 대상 식자재 유통 확대",
                excerpt="다온식자재는 외식업 매장 대상 식자재 유통 사업을 영위하고 있다.",
                publisher="검수 경제지",
                published=datetime(2026, 11, 27, tzinfo=KST),
                url="https://example.com/news/food-plan15",
            ),
        ]

        async def _krx_lookup(primary, *, expanded_patterns=()):
            if any(p.search("POS 단말기, 키오스크, 전자결제") for p in expanded_patterns):
                return krx_pos
            if primary.search("식자재 유통") or any(p.search("식자재 유통, 단체급식") for p in expanded_patterns):
                return krx_food
            return []

        async def _news_lookup(*args, **kwargs):
            joined = " ".join(str(x) for x in args)
            if "식자재" in joined or "급식" in joined:
                return MarketNewsBatch(news_food)
            return MarketNewsBatch(news_pos)

        stock_map = {
            "한빛결제": {"name": "한빛결제", "ticker": "088123"},
            "다온식자재": {"name": "다온식자재", "ticker": "088456"},
        }
        conversations = InMemoryConversationRepository()
        with patch("backend.services.chat.orchestrator.conversation_repo", conversations), \
                patch("backend.services.chat.orchestrator.analysis_result_repo", InMemoryAnalysisResultRepository()), \
                patch("backend.services.chat.intent_router.generate_response",
                      AsyncMock(return_value={"text": router_json, "provider": "groq", "mode": "groq"})) as router_llm, \
                patch("backend.services.chat.topic_expander.generate_response", AsyncMock(return_value=None)) as expand_llm, \
                patch("backend.services.chat.industry_answer.generate_response", AsyncMock(return_value=None)), \
                patch("backend.services.chat.industry_discovery.generate_response", AsyncMock(return_value=None)), \
                patch("backend.services.chat.industry_discovery.listed_product_candidates", AsyncMock(side_effect=_krx_lookup)), \
                patch("backend.services.chat.industry_discovery.fetch_market_news", AsyncMock(side_effect=_news_lookup)), \
                patch("backend.services.chat.industry_discovery.search_business_pages",
                      AsyncMock(return_value=industry_web.BusinessLookup([], []))), \
                patch("backend.services.chat.industry_discovery.dart_api_key", return_value=""), \
                patch("backend.services.chat.industry_discovery.search_krx_stock_sync", side_effect=stock_map.get), \
                patch("backend.services.chat.context_resolver.search_krx_stock_sync", return_value=None):
            first = await process_chat_message(question, session_id="plan15-alt-axis")
            # Single-call budget: intent_router ran once, topic_expander was NOT called
            self.assertEqual(router_llm.await_count, 1)
            expand_llm.assert_not_awaited()
            self.assertEqual(first["message"]["responseMode"], "industry_discovery")
            self.assertEqual(first["context"]["industryDiscoveryFocus"]["request"]["role"], "direct")
            self.assertEqual(first["context"]["industryDiscoveryFocus"]["request"]["topic"], "결제 단말기")
            self.assertIn("한빛결제", first["message"]["content"])
            self.assertIn("결제 단말기·무인 키오스크", first["message"]["content"])
            alt_chips = [s for s in first["message"]["suggestions"] if s.get("id") == "alt-axis-1"]
            self.assertEqual(len(alt_chips), 1)
            self.assertEqual(alt_chips[0]["label"], "식자재 유통 상장사 보기")

            # Turn 2: clicking the alt-axis chip runs immediately without calling intent_router again
            second = await process_chat_message(
                alt_chips[0]["text"], first["conversationId"], session_id="plan15-alt-axis",
            )
            self.assertEqual(router_llm.await_count, 1)
            self.assertEqual(second["message"]["responseMode"], "industry_discovery")
            self.assertIn("다온식자재", second["message"]["content"])
            self.assertIsNone(second["context"].get("pendingAxisChoices"))
            self.assertFalse(any(step["stage"] == "llm" and step["status"] != "skipped"
                                 for step in second["message"]["executionTrace"]["steps"]))

    async def test_descriptive_discovery_topic_is_normalized_by_ai_first(self):
        clear_topic_expansion_cache()
        router_json = (
            '{"route":"industry_discovery","anchorSpan":"불 끄는 장비","catalogThemeId":null,'
            '"topic":"소방 장비","themeRationale":"화재 진압·예방용 소방 기기와 소화기 제조 분야입니다.",'
            '"role":"manufacturing","listedOnly":true,"ownProduction":false,"searchHints":["소방","소화기"]}'
        )
        krx_fire = [
            {
                "name": "세이프소방",
                "ticker": "077999",
                "products": "소방 장비, 소화기, 화재감지기",
                "sector": "기계 제조업",
                "field": "product",
                "matchPriority": 0,
            },
        ]
        news_fire = [
            MarketArticle(
                title="세이프소방, 산업용 소방 장비·소화기 국내 생산 확대",
                excerpt="세이프소방은 소방 장비를 제조하고 있다.",
                publisher="검수 경제지",
                published=datetime(2026, 11, 27, tzinfo=KST),
                url="https://example.com/news/fire-plan15",
            ),
        ]
        with patch("backend.services.chat.orchestrator.conversation_repo", InMemoryConversationRepository()), \
                patch("backend.services.chat.orchestrator.analysis_result_repo", InMemoryAnalysisResultRepository()), \
                patch("backend.services.chat.intent_router.generate_response",
                      AsyncMock(return_value={"text": router_json, "provider": "gemini", "mode": "gemini"})) as router_llm, \
                patch("backend.services.chat.topic_expander.generate_response", AsyncMock(return_value=None)), \
                patch("backend.services.chat.industry_answer.generate_response", AsyncMock(return_value=None)), \
                patch("backend.services.chat.industry_discovery.generate_response", AsyncMock(return_value=None)), \
                patch("backend.services.chat.industry_discovery.listed_product_candidates", AsyncMock(return_value=krx_fire)), \
                patch("backend.services.chat.industry_discovery.fetch_market_news",
                      AsyncMock(return_value=MarketNewsBatch(news_fire))), \
                patch("backend.services.chat.industry_discovery.search_business_pages",
                      AsyncMock(return_value=industry_web.BusinessLookup([], []))), \
                patch("backend.services.chat.industry_discovery.dart_api_key", return_value=""), \
                patch("backend.services.chat.industry_discovery.search_krx_stock_sync",
                      return_value={"name": "세이프소방", "ticker": "077999"}), \
                patch("backend.services.chat.context_resolver.search_krx_stock_sync", return_value=None):
            reply = await process_chat_message("불 끄는 장비 만드는 회사 알려줘", session_id="plan15-fire")

        router_llm.assert_awaited_once()
        self.assertEqual(reply["message"]["responseMode"], "industry_discovery")
        self.assertIn("세이프소방", reply["message"]["content"])
        self.assertIn("소방", reply["message"]["content"])

    async def test_fast_path_queries_skip_intent_router(self):
        fake_evidence = {
            "intent": "explore",
            "theme": {"id": "semiconductor", "name": "반도체", "description": "반도체"},
            "companies": [{"id": "samsung-elec", "name": "삼성전자", "ticker": "005930", "roleTag": "종합 반도체"}],
            "financials": [],
            "news": [],
            "sources": [],
            "liveQuotes": {},
            "isLive": False,
        }
        with patch("backend.services.chat.orchestrator.conversation_repo", InMemoryConversationRepository()), \
                patch("backend.services.chat.orchestrator.analysis_result_repo", InMemoryAnalysisResultRepository()), \
                patch("backend.services.chat.intent_router.generate_response", AsyncMock()) as router_llm, \
                patch("backend.services.chat.orchestrator.plan_evidence", AsyncMock(return_value=fake_evidence)), \
                patch("backend.services.chat.orchestrator.generate_response", AsyncMock(return_value=None)), \
                patch("backend.services.chat.context_resolver.search_krx_stock_sync", return_value=None):
            reply = await process_chat_message("반도체 관련주 알려줘", session_id="plan15-fast-path")
            visual = await process_chat_message("이모티콘을 두 개 그려줄래?", session_id="plan15-visual")
            self.assertEqual(visual["message"]["responseMode"], "out_of_scope")

        router_llm.assert_not_awaited()
        trace = reply["message"].get("executionTrace") or {}
        context_steps = [s for s in trace.get("steps", []) if s.get("stage") == "context"]
        self.assertEqual(context_steps[0]["detail"]["routingMode"], "fast_path")


    async def test_manufacturing_synonym_expansion_unblocks_uav_to_drone_match(self):
        """'무인항공기를 만드는 국내 상장사 알려줘' expands to '드론'/'무인기' across KRX and news."""
        from backend.adapters.listed_products import match_listed_products

        krx_rows = (
            ("스카이드론", "091234", "산업용드론, 무인기 시스템", "항공기 제조업"),
        )
        news_drone = [
            MarketArticle(
                title="스카이드론, 산업용 드론 자체 양산 확대",
                excerpt="스카이드론은 산업용 드론을 제조·생산하고 있다.",
                publisher="검수 경제지",
                published=datetime(2026, 11, 27, tzinfo=KST),
                url="https://example.com/news/drone-mfg",
            ),
        ]

        async def _krx_lookup(primary, *, expanded_patterns=()):
            return match_listed_products(krx_rows, primary, expanded_patterns)

        with patch("backend.services.chat.orchestrator.conversation_repo", InMemoryConversationRepository()), \
                patch("backend.services.chat.orchestrator.analysis_result_repo", InMemoryAnalysisResultRepository()), \
                patch("backend.services.chat.topic_expander.generate_response",
                      AsyncMock(return_value={"text": '{"terms":["드론","무인기","항공기"]}', "provider": "gemini", "mode": "gemini"})), \
                patch("backend.services.chat.industry_discovery.generate_response", AsyncMock(return_value=None)), \
                patch("backend.services.chat.industry_discovery.listed_product_candidates", side_effect=_krx_lookup), \
                patch("backend.services.chat.industry_discovery.fetch_market_news",
                      AsyncMock(return_value=MarketNewsBatch(news_drone))), \
                patch("backend.services.chat.industry_discovery.search_business_pages",
                      AsyncMock(return_value=industry_web.BusinessLookup([], []))), \
                patch("backend.services.chat.industry_discovery.dart_api_key", return_value=""), \
                patch("backend.services.chat.industry_discovery.search_krx_stock_sync",
                      return_value={"name": "스카이드론", "ticker": "091234"}), \
                patch("backend.services.chat.context_resolver.search_krx_stock_sync", return_value=None):
            reply = await process_chat_message("무인항공기를 만드는 국내 상장사 알려줘", session_id="plan15-uav-mfg")
            strict = await process_chat_message("무인항공기를 직접 제조하는 국내 상장사만 알려줘", session_id="plan15-uav-own")
            self.assertFalse(strict["message"]["industryPresentation"]["items"])

        self.assertEqual(reply["message"]["responseMode"], "industry_discovery")
        self.assertIn("스카이드론", reply["message"]["content"])
        self.assertIn("제조 여부는 확인하지 못했어요", reply["message"]["content"])
        item, = reply["message"]["industryPresentation"]["items"]
        self.assertEqual(item["listing"]["activity"], "제품 연관 확인")
        self.assertEqual(len(item["sourceIds"]), 2)

    async def test_cold_weather_evaluative_theme_query_routes_to_ai_and_decomposes_hints(self):
        """'날씨가 추워졌을때 살만한 테마주' skips fake '살만한' topic, routes to AI, and matches KRX via hints."""
        from datetime import date
        from backend.adapters.dart_business import BusinessDocument
        from backend.adapters.listed_products import match_listed_products

        router_json = (
            '{"route":"industry_discovery","anchorSpan":"날씨가 추워졌을때","catalogThemeId":null,'
            '"topic":"난방기기",'
            '"themeRationale":"기온 하락에 따른 계절적 난방·도시가스 수요와 연결되는 산업입니다.",'
            '"role":"direct","listedOnly":true,"ownProduction":false,'
            '"searchHints":["가정용 보일러","도시가스"],'
            '"altAxes":[{"topic":"방한 의류","searchHints":["패딩","의류"],"label":"방한 의류 상장사 보기"}]}'
        )
        krx_rows = (
            ("따뜻보일러", "081111", "콘덴싱보일러, 온수매트", "가정용 기기 제조업"),
            ("대한도시가스", "082222", "도시가스 공급", "연료용 가스 제조 및 배관공급업"),
        )

        filing = BusinessDocument("081111", "따뜻보일러", "01010101", "r1", "사업보고서", date(2026, 3, 1),
                                  "https://example.com/filing/winter", ("당사는 난방기기를 제조하고 있습니다.",))

        async def _krx_lookup(primary, *, expanded_patterns=()):
            return match_listed_products(krx_rows, primary, expanded_patterns)

        with patch("backend.services.chat.orchestrator.conversation_repo", InMemoryConversationRepository()), \
                patch("backend.services.chat.orchestrator.analysis_result_repo", InMemoryAnalysisResultRepository()), \
                patch("backend.services.chat.intent_router.generate_response",
                      AsyncMock(return_value={"text": router_json, "provider": "gemini", "mode": "gemini"})) as router_llm, \
                patch("backend.services.chat.topic_expander.generate_response", AsyncMock(return_value=None)) as expander, \
                patch("backend.services.chat.industry_discovery.generate_response", AsyncMock(return_value=None)), \
                patch("backend.services.chat.industry_discovery.listed_product_candidates", side_effect=_krx_lookup), \
                patch("backend.services.chat.industry_discovery.fetch_market_news",
                      AsyncMock(return_value=MarketNewsBatch([]))), \
                patch("backend.services.chat.industry_discovery.search_business_pages",
                      AsyncMock(return_value=industry_web.BusinessLookup([], []))), \
                patch("backend.services.chat.industry_discovery.dart_api_key", return_value="configured"), \
                patch("backend.services.chat.industry_discovery.load_business_documents", AsyncMock(return_value={"081111":filing})), \
                patch("backend.services.chat.industry_answer.generate_response", AsyncMock(return_value=None)), \
                patch("backend.services.chat.context_resolver.search_krx_stock_sync", return_value=None):
            reply = await process_chat_message(
                "날씨가 추워졌는데 날씨가 추워졌을때 살만한 테마주를 알려줘",
                session_id="plan15-cold-weather",
            )

        router_llm.assert_awaited_once()
        content = reply["message"]["content"]
        self.assertNotIn("살만한", content)
        self.assertIn("따뜻보일러", content)
        self.assertNotIn("대한도시가스", content)
        self.assertEqual(reply["message"]["responseMode"], "industry_discovery")
        expander.assert_not_awaited()
        route = next(step for step in reply["message"]["executionTrace"]["steps"] if step["stage"] == "context")
        self.assertEqual(route["detail"]["routingReason"], "situational_broad_theme")


    async def test_single_krx_hit_still_expands_and_records_candidate_audit(self):
        """When searchHints only hit 1 KRX company (< expected_count), topic_expander runs and filter trace records candidateAudit + llmRejectedCandidates."""
        clear_topic_expansion_cache()
        from datetime import date
        from backend.adapters.listed_products import match_listed_products
        from backend.services.finance.business_evidence import BusinessDocument

        router_json = (
            '{"route":"industry_discovery","anchorSpan":"자영업자들을 돕는","catalogThemeId":null,'
            '"topic":"무인 주문",'
            '"themeRationale":"매장 인건비 절감을 돕는 무인 주문·결제 단말기 산업과 연결됩니다.",'
            '"role":"direct","listedOnly":true,"ownProduction":false,'
            '"searchHints":["키오스크","테이블오더"],'
            '"altAxes":[{"topic":"상업용 식자재 유통","searchHints":["식자재"],"label":"상업용 식자재 유통 상장사 보기"}]}'
        )
        krx_rows = (
            ("포스뱅크", "276240", "POS, 키오스크 단말기", "컴퓨터 및 주변장치 제조업"),
            ("한국결제", "276999", "전자결제, PG 솔루션", "소프트웨어 개발 및 공급업"),
        )
        docs = {
            "276240": BusinessDocument(
                ticker="276240",
                company_name="포스뱅크",
                corp_code="01122334",
                receipt="20260331000010",
                title="사업보고서 (2025.12)",
                published_on=date(2026, 3, 31),
                url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260331000010",
                paragraphs=("당사는 글로벌 매장에 POS 및 키오스크 서비스를 제공하고 있습니다.",),
            ),
            "276999": BusinessDocument(
                ticker="276999",
                company_name="한국결제",
                corp_code="01122335",
                receipt="20260331000011",
                title="사업보고서 (2025.12)",
                published_on=date(2026, 3, 31),
                url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260331000011",
                paragraphs=("당사는 일반 투자지주 업무를 수행합니다.",),
            ),
        }
        news_articles = [
            MarketArticle(
                title="포스뱅크, 소상공인 매장 키오스크 솔루션 보급",
                publisher="매일경제",
                published=datetime(2026, 3, 20, 10, 0, tzinfo=KST),
                url="https://example.com/kiosk-1",
                excerpt="포스뱅크는 전국 소상공인 매장에 키오스크 솔루션을 제공하고 있다.",
            ),
        ]

        async def _krx_lookup(primary, *, expanded_patterns=()):
            return match_listed_products(krx_rows, primary, expanded_patterns)

        def _stock_lookup(name):
            for n, t, _, _ in krx_rows:
                if n == name:
                    return {"name": n, "ticker": t}
            return None

        with patch("backend.services.chat.orchestrator.conversation_repo", InMemoryConversationRepository()), \
                patch("backend.services.chat.orchestrator.analysis_result_repo", InMemoryAnalysisResultRepository()), \
                patch("backend.services.chat.intent_router.generate_response",
                      AsyncMock(return_value={"text": router_json, "provider": "gemini", "mode": "gemini"})), \
                patch("backend.services.chat.topic_expander.generate_response",
                      AsyncMock(return_value={"text": '{"terms":["전자결제","POS"]}', "provider": "gemini", "mode": "gemini"})) as expand_llm, \
                patch("backend.services.chat.industry_discovery.generate_response", AsyncMock(return_value=None)), \
                patch("backend.services.chat.industry_discovery.listed_product_candidates", side_effect=_krx_lookup), \
                patch("backend.services.chat.industry_discovery.fetch_market_news",
                      AsyncMock(return_value=MarketNewsBatch(news_articles))), \
                patch("backend.services.chat.industry_discovery.search_business_pages",
                      AsyncMock(return_value=industry_web.BusinessLookup([], []))), \
                patch("backend.services.chat.industry_discovery.dart_api_key", return_value="test-dart-key"), \
                patch("backend.services.chat.industry_discovery.load_business_documents",
                      AsyncMock(return_value=docs)), \
                patch("backend.services.chat.industry_discovery.search_krx_stock_sync", side_effect=_stock_lookup), \
                patch("backend.services.chat.context_resolver.search_krx_stock_sync", return_value=None):
            reply = await process_chat_message(
                "요즘 자영업자들이 힘든거 같은데 자영업자들을 돕는 기업들을 추천해줘",
                session_id="plan15-single-krx-expand-audit",
            )

        # Single KRX hit (1 < expected_count=2) must trigger topic_expander instead of skipping
        expand_llm.assert_awaited_once()
        content = reply["message"]["content"]
        self.assertIn("포스뱅크", content)
        self.assertNotIn("한국결제", content)

        trace = reply["message"].get("executionTrace") or {}
        filter_step = next((s for s in trace.get("steps", []) if s.get("stage") == "filter"), None)
        self.assertIsNotNone(filter_step)
        items = {row.get("ticker"): row for row in filter_step["detail"]["candidateAudit"]}
        self.assertEqual(items["276240"]["dartStatus"], "matched_expanded_term")
        self.assertEqual(items["276240"]["finalOutcome"], "selected")
        self.assertEqual(items["276240"]["finalRole"], "product_context")
        self.assertEqual(items["276999"]["dartStatus"], "no_matching_clause")
        self.assertEqual(items["276999"]["finalOutcome"], "dropped_no_matching_clause")
        self.assertIn("llmRejectedCandidates", filter_step["detail"])


if __name__ == "__main__":
    unittest.main()
