"""Market briefing data, routing, partial coverage and conversation restore."""
import json
import unittest
from datetime import datetime
from decimal import Decimal
from unittest.mock import AsyncMock, patch

from backend.adapters.world_market import IndexMove, MarketArticle, fetch_world_market
from backend.services.chat.context_resolver import resolve_context
from backend.core.time import KST
from backend.llm.answer_validation import validate_generated_answer
from backend.llm.response_prompt import build_chat_messages
from backend.services.market.market_brief import (
    WORLD_BRIEF_PROMPT, build_domestic_summary, build_market_brief, load_domestic_summary, market_brief_text,
)
from backend.services.market.market_generation import build_market_generation, merge_market_generation
from backend.services.chat.orchestrator import process_chat_message
from db.repositories import InMemoryAnalysisResultRepository, InMemoryConversationRepository


class MarketBriefTests(unittest.IsolatedAsyncioTestCase):
    async def test_market_question_replaces_prior_company_context(self):
        context = {"intent": "compare", "companyIds": ["samsung-elec", "sk-hynix"], "themeId": "semiconductor"}
        for message in ("오늘의 시장 세 줄 요약", "오늘 증권 이슈", "오늘 장 어때?", "세계 주요 증시 이슈 알려줘", "시황 알려줘"):
            with self.subTest(message=message):
                result = resolve_context(message, context)
                expected = "market_brief" if "세계" in message else "market_summary"
                self.assertEqual(result["intent"], expected)
                self.assertEqual(result["targetCompanyIds"], [])
        self.assertEqual(resolve_context("오늘 삼성전자 실적 알려줘", {})["intent"], "analyze")
        self.assertNotEqual(resolve_context("오늘 시장에서 주목받는 테마주 알려줘", {})["intent"], "market_brief")

    async def test_live_and_prior_sessions_are_distinct_and_bad_data_is_omitted(self):
        now = datetime(2026, 11, 18, 9, 20, tzinfo=KST)

        async def fetch(url):
            if "/worldstock/index/" in url:
                return {"datas": [
                    {"reutersCode": ".INX", "localTradedAt": "2026-11-17T16:00:00-05:00",
                     "marketStatus": "CLOSE", "fluctuationsRatio": "-1.10"},
                    {"reutersCode": ".N225", "localTradedAt": "2026-11-18T09:19:00+09:00",
                     "marketStatus": "OPEN", "fluctuationsRatio": "0.27"},
                    {"reutersCode": ".HSI", "localTradedAt": "2026-11-10T16:00:00+08:00",
                     "marketStatus": "CLOSE", "fluctuationsRatio": "-8.80"},
                ]}
            if "/domestic/index/" in url:
                return {"datas": [{"itemCode": "KOSPI", "localTradedAt": "2026-11-18T08:59:00+09:00",
                                   "marketStatus": "PREOPEN", "fluctuationsRatio": "8.99"}]}
            if "/KOSPI/price" in url:
                return [
                    {"localTradedAt": "2026-11-18", "fluctuationsRatio": "9.11"},
                    {"localTradedAt": "2026-11-17", "fluctuationsRatio": "-2.13"},
                ]
            if "/news/v1/foreign" in url:
                return {"items": [
                    {"title": "엔비디아 실적, 예상치를 상회", "datetime": "2026-11-18T08:00:00+09:00",
                     "articleId": "103", "officeName": "로이터"},
                    {"title": "유럽 증시 상승", "datetime": "2026-11-15T07:00:00+09:00",
                     "articleId": "102", "officeName": "로이터"},
                ]}
            return None

        with patch("backend.adapters.world_market._fetch_json_async", side_effect=fetch):
            regions, news = await fetch_world_market(now)
        brief = build_market_brief(regions, news)
        us, eu, asia = brief["issues"]
        self.assertEqual([item["region"] for item in brief["issues"]], ["미국", "유럽", "아시아·한국"])
        self.assertIn("시장 예상을 웃돌았다는 보도", us["analysis"])
        self.assertTrue(us["sources"][-1]["url"].endswith("/103"))
        self.assertEqual(eu["sources"], [])
        self.assertIn("장중 — 닛케이 225 +0.27%", asia["metrics"])
        self.assertIn("11월 17일 마감 — 코스피 -2.13%", asia["metrics"])
        self.assertIn("11월 17일 마감 — S&P 500 -1.10%", us["metrics"])
        self.assertIn("직접 비교하기", asia["analysis"])
        text = market_brief_text(brief)
        for invalid in ("8.99%", "8.80%", "9.11%", "2026", "11-18"):
            self.assertNotIn(invalid, text)

    async def test_unavailable_sources_never_fall_back_to_general_model(self):
        conversations = InMemoryConversationRepository()
        results = InMemoryAnalysisResultRepository()
        no_data = build_market_brief({}, [])
        with (
            patch("backend.services.chat.orchestrator.conversation_repo", conversations),
            patch("backend.services.chat.orchestrator.analysis_result_repo", results),
            patch("backend.services.chat.orchestrator.load_market_brief", AsyncMock(return_value=no_data)),
            patch("backend.services.chat.orchestrator.generate_response", AsyncMock()) as groq,
        ):
            response = await process_chat_message("세계 증시 알려줘", session_id="market-test")
        groq.assert_not_awaited()
        self.assertFalse(response["message"]["canvasAvailable"])
        self.assertIn("불러오지 못했습니다", response["message"]["content"])
        self.assertEqual(response["result"]["mode"], "unavailable")
        restored = conversations.restore_conversation_for_session(response["conversationId"], "market-test", results)
        result_id = response["result"]["resultId"]
        self.assertEqual(restored["resultsById"][result_id]["marketBrief"], no_data)

    async def test_domestic_summary_offers_an_explicit_second_turn_without_fetching_world_data(self):
        now = datetime(2026, 11, 18, 9, 30, tzinfo=KST)
        session_date = now.date()
        articles = [
            MarketArticle("코스피, 엔비디아 호실적에 상승", "삼성전자와 SK하이닉스가 장 초반 동반 반등했다.",
                          "업종 기사", now, "https://example.com/sector"),
            MarketArticle("코스피 장 초반 상승", "전날 외국인은 대거 순매도했다. 오전 9시 10분 기준 외국인은 순매수 중이다.",
                          "수급 기사", now, "https://example.com/flow"),
            MarketArticle("코스피 장 초반 상승", "달러·원 환율은 전일 종가 대비 2.5원 내린 1330.5원에 거래되고 있다.",
                          "외환 기사", now, "https://example.com/fx"),
        ]
        summary = build_domestic_summary([
            IndexMove("코스피", Decimal("0.55"), session_date, True, "https://example.com/kospi"),
            IndexMove("코스닥", Decimal("-0.20"), session_date, True, "https://example.com/kosdaq"),
        ], articles, now)
        request = build_market_generation(summary, max_lines=3)
        too_generic = json.dumps({"sections": [{
            "cardId": "market-0", "sourceIds": ["market-0-source-0"], "text": "코스피와 코스닥은 장중 거래됐습니다.",
        }]}, ensure_ascii=False)
        self.assertIn("market_issue_not_explained:market-0",
                      validate_generated_answer(too_generic, {"marketGeneration": request}))
        conversations = InMemoryConversationRepository()
        results = InMemoryAnalysisResultRepository()
        generated = json.dumps({"sections": [
            {"cardId": "market-0", "sourceIds": ["market-0-source-0"],
             "text": "보도에는 반도체 대형주가 함께 반등한 모습이 담겼습니다."},
            {"cardId": "market-1", "sourceIds": ["market-1-source-0"],
             "text": "초반 거래에서는 외국인 순매수 흐름이 확인됐습니다."},
        ]}, ensure_ascii=False)
        with (
            patch("backend.services.chat.orchestrator.conversation_repo", conversations),
            patch("backend.services.chat.orchestrator.analysis_result_repo", results),
            patch("backend.services.chat.orchestrator.load_domestic_summary", AsyncMock(return_value=summary)),
            patch("backend.services.chat.orchestrator.load_market_brief", AsyncMock(return_value=build_market_brief({}, []))) as world,
            patch("backend.services.chat.orchestrator.generate_response",
                  AsyncMock(return_value={"text": generated, "model": "test", "provider": "gemini"})) as model,
        ):
            first = await process_chat_message("오늘의 시장 세 줄 요약", session_id="market-flow")
            world.assert_not_awaited()
            message = first["message"]
            issues = message["marketSummary"]["issues"]
            self.assertEqual([item["region"] for item in issues], ["업종", "투자자 수급", "환율"])
            self.assertEqual([item["sources"][0]["url"] for item in issues], [article.url for article in articles])
            self.assertIn("순매수", issues[1]["title"])
            self.assertNotIn("순매도", issues[1]["analysis"])
            self.assertIn("1,330.5원", issues[2]["analysis"])
            self.assertEqual(message["suggestions"][0]["text"], WORLD_BRIEF_PROMPT)
            self.assertIn("장중 — 코스피 +0.55% · 코스닥 -0.20%", message["content"])
            self.assertEqual(len(message["content"].splitlines()), 3)
            self.assertIn("외국인 순매수 흐름이 확인됐습니다", message["content"])
            self.assertIn("함께 반등한 모습", issues[0]["analysis"])
            self.assertNotIn("https://example.com/fx", [s["url"] for s in message["marketSummary"]["compactSources"]])
            self.assertNotIn("marketBrief", message)
            self.assertEqual(resolve_context("응", first["context"])["intent"], "market_brief")
            second = await process_chat_message(WORLD_BRIEF_PROMPT, first["conversationId"], session_id="market-flow")
        world.assert_awaited_once()
        model.assert_awaited_once()
        self.assertEqual(first["conversationId"], second["conversationId"])
        self.assertEqual(len(second["message"]["marketBrief"]["issues"]), 3)
        restored = conversations.restore_conversation_for_session(first["conversationId"], "market-flow", results)
        self.assertEqual(restored["resultsById"][first["result"]["resultId"]]["marketSummary"], message["marketSummary"])

    async def test_market_refresh_keeps_scope_and_sources_reuse_the_saved_report(self):
        now = datetime(2026, 11, 22, 10, tzinfo=KST)
        close = now.replace(day=20, hour=16)
        domestic = build_domestic_summary(
            [IndexMove("코스피", Decimal("-5.21"), close.date(), False, "https://example.com/kospi", Decimal("4869.96"))],
            [MarketArticle("코스피 하락 마감", "삼성전자와 SK하이닉스가 함께 하락했다.",
                           "마감 보도", close, "https://example.com/report")],
            now,
        )
        world = build_market_brief(
            {"us": [IndexMove("S&P 500", Decimal("-1"), close.date(), False, "https://example.com/sp500")]}, []
        )
        generated = json.dumps({"sections": [
            {"cardId": "market-0", "sourceIds": ["market-0-source-0"],
             "text": "반도체 대형주인 삼성전자와 SK하이닉스가 함께 하락했다는 보도가 있었습니다."},
        ]}, ensure_ascii=False)
        conversations, results = InMemoryConversationRepository(), InMemoryAnalysisResultRepository()
        with (
            patch("backend.services.chat.orchestrator.conversation_repo", conversations),
            patch("backend.services.chat.orchestrator.analysis_result_repo", results),
            patch("backend.services.chat.orchestrator.load_domestic_summary", AsyncMock(return_value=domestic)) as local_load,
            patch("backend.services.chat.orchestrator.load_market_brief", AsyncMock(return_value=world)) as world_load,
            patch("backend.services.chat.orchestrator.generate_response", AsyncMock(side_effect=[
                {"text": generated, "model": "test", "provider": "gemini"}, None,
            ])) as groq,
        ):
            first = await process_chat_message("오늘 증권 이슈 알려줘", session_id="market-followups")
            self.assertIn("함께 하락했다는 보도가 있었습니다", first["message"]["content"])
            conv = first["conversationId"]
            for variant in ("더 최근 자료는 없어?", "최신 데이터 있는지 확인해줘"):
                refresh = await process_chat_message(variant, conv, session_id="market-followups")
                self.assertTrue(refresh["message"]["marketSummary"]["compactRepeat"])
                self.assertIn("이후의 국내 마감 자료는 아직 확인되지 않았습니다", refresh["message"]["content"])
            local_sources = await process_chat_message("자료 출처가 뭐야?", conv, session_id="market-followups")
            await process_chat_message(WORLD_BRIEF_PROMPT, conv, session_id="market-followups")
            world_sources = await process_chat_message("직전 브리핑 출처 보여줘", conv, session_id="market-followups")

        self.assertEqual(local_load.await_count, 3)
        world_load.assert_awaited_once()
        self.assertEqual([call.kwargs["intent"] for call in groq.await_args_list], ["market_summary", "market_brief"])
        self.assertEqual([source["url"] for source in local_sources["message"]["marketSummary"]["sources"]],
                         ["https://example.com/kospi", "https://example.com/report"])
        self.assertEqual([source["url"] for source in world_sources["message"]["marketBrief"]["sources"]],
                         ["https://example.com/sp500"])
        restored = conversations.restore_conversation_for_session(conv, "market-followups", results)
        self.assertEqual(
            restored["resultsById"][world_sources["result"]["resultId"]]["marketBrief"],
            world_sources["message"]["marketBrief"],
        )

    async def test_world_close_news_uses_exchange_date_and_requires_evidence_for_later_reports(self):
        us_close = datetime.fromisoformat("2026-11-20T16:30:00-05:00")
        eu_close = datetime.fromisoformat("2026-11-20T17:45:00+01:00")
        regions = {
            "us": [IndexMove("S&P 500", Decimal("-1"), us_close.date(), False, "https://example.com/us", traded_at=us_close)],
            "eu": [IndexMove("독일 DAX", Decimal("-1"), eu_close.date(), False, "https://example.com/eu", traded_at=eu_close)],
        }
        articles = [
            MarketArticle("뉴욕증시 급락 마감", "뉴욕증시 마감을 다룬 자료",
                           "미국 마감 보도", datetime(2026, 11, 21, 6, 45, tzinfo=KST), "https://example.com/us-close"),
            MarketArticle("뉴욕증시 금리 급락 동반", "한 주의 움직임을 다룬 자료",
                           "주간 보도", datetime(2026, 11, 22, 6, 45, tzinfo=KST), "https://example.com/week"),
            MarketArticle("유럽 장 초반 상승 출발", "유럽 증시는 상승 출발했다.",
                           "장중 보도", datetime(2026, 11, 20, 17, 45, tzinfo=KST), "https://example.com/eu-open"),
            MarketArticle("유럽 증시 하락 마감", "10월 20일 유럽 증시는 하락 마감했다.",
                           "다른 거래일", datetime(2026, 11, 22, 6, 45, tzinfo=KST), "https://example.com/eu-old"),
        ]
        us, eu, _ = build_market_brief(regions, articles)["issues"]
        self.assertIn("11월 20일 마감 — S&P 500 -1.00%", us["metrics"])
        self.assertEqual([source["url"] for source in us["sources"]], ["https://example.com/us", "https://example.com/us-close"])
        self.assertNotIn("‘뉴욕증시 급락 마감’", us["analysis"])
        self.assertEqual([source["url"] for source in eu["sources"]], ["https://example.com/eu"])

    def test_world_cards_separate_supported_drivers_from_same_day_background(self):
        now = datetime(2026, 11, 24, 11, tzinfo=KST)
        moves = {key: [IndexMove(name, Decimal("1.2"), now.date(), True, f"https://example.com/{key}")]
                 for key, name in {"us": "S&P 500", "eu": "독일 DAX", "asia": "코스피"}.items()}
        articles = [
            MarketArticle("뉴욕증시 주가 흐름", "기업 실적 호조에 힘입어 뉴욕증시가 상승했다.", "마감 뉴스", now,
                          "https://example.com/us-driver"),
            MarketArticle("유럽 증시와 ECB 금리 결정", "ECB가 새 기준금리를 발표했다.", "정책 뉴스", now,
                          "https://example.com/eu-background"),
            MarketArticle("아시아 증시 반도체 흐름", "반도체주 약세 여파로 아시아 증시가 급락했다.", "엇갈린 기사", now,
                          "https://example.com/asia-conflict"),
        ]
        brief = build_market_brief(moves, articles)
        us, eu, asia = brief["issues"]
        self.assertEqual([us["evidenceLevel"], eu["evidenceLevel"], asia["evidenceLevel"]],
                         ["driver", "background", "background"])
        self.assertIn("기업 실적 호조", us["analysis"])
        self.assertIn("직접적인 연결은 확인하기 어렵습니다", eu["analysis"])
        self.assertNotIn("급락했다", asia["analysis"])
        self.assertNotIn("관련 보도는 확인되지 않았습니다", market_brief_text(brief))

        cross_market = MarketArticle("뉴욕증시 영향으로 코스피 상승",
                                     "미국 나스닥 기술주 반등 영향으로 코스피가 올랐다.", "시장 뉴스", now,
                                     "https://example.com/cross-market")
        us, _, asia = build_market_brief(moves, [cross_market])["issues"]
        self.assertNotEqual(us["evidenceLevel"], "driver")
        self.assertEqual(asia["evidenceLevel"], "driver")

    def test_generated_world_draft_commits_only_valid_card_explanations(self):
        now = datetime(2026, 11, 24, 11, tzinfo=KST)
        brief = build_market_brief({
            "us": [IndexMove("S&P 500", Decimal("-1"), now.date(), False, "https://example.com/sp500")],
            "eu": [IndexMove("독일 DAX", Decimal("1"), now.date(), True, "https://example.com/dax")],
        }, [])
        request = build_market_generation(brief)
        self.assertEqual([card["cardId"] for card in request["cards"]], ["market-0", "market-1"])
        prompt = build_chat_messages("세계 증시 보여줘", "market_brief", False, {"marketGeneration": request},
                                     [{"role": "assistant", "content": "검증 전 시황"}])
        sent_card = json.loads(prompt[-1]["content"].split("[검증된 시황 자료]\n", 1)[-1])["cards"][0]
        self.assertEqual(sent_card["indexMoves"][0]["sessionDate"], "2026-11-24")
        self.assertNotIn("https://example.com", prompt[-1]["content"])
        self.assertEqual(len(prompt), 2)

        def section(card, sentence, source=None):
            return {"cardId": card, "text": sentence, "sourceIds": [source or f"{card}-source-0"]}

        def response(*sections):
            return json.dumps({"sections": sections}, ensure_ascii=False)

        valid = section("market-0", "확인된 미국 지수는 하락세로 거래를 마쳤습니다.")
        for reason, invalid in (
            ("market_direction_mismatch", section("market-1", "독일 DAX는 하락세로 움직였습니다.")),
            ("market_session_mismatch", section("market-1", "독일 DAX는 상승세로 마감했습니다.")),
            ("market_quantity_or_date", section("market-1", "독일 DAX는 45% 상승세를 보였습니다.")),
            ("market_source_mismatch", section("market-1", "독일 DAX는 상승세를 보였습니다.", "market-0-source-0")),
            ("market_region_mismatch", section("market-1", "프랑스 증시도 상승세를 보였습니다.")),
            ("market_unverified_background", section("market-1", "반도체 산업에 대한 소식도 전해졌습니다.")),
            ("market_unverified_cause", section("market-1", "새 정책에 힘입어 독일 DAX가 상승했습니다.")),
            ("market_unverified_forecast", section("market-1", "독일 DAX는 앞으로도 오를 전망입니다.")),
            ("market_unverified_comparison", section("market-1", "독일 DAX가 상승하지 않았습니다.")),
            ("market_unverified_comparison", section("market-1", "독일 DAX의 상승 폭이 가장 컸습니다.")),
            ("market_subject_missing", section("market-1", "날씨 정보가 자세히 표시되어 있습니다.")),
        ):
            with self.subTest(reason=reason):
                text = response(valid, invalid)
                self.assertEqual(validate_generated_answer(text, {"marketGeneration": request}), [])
                merged, findings = merge_market_generation(brief, text, request)
                self.assertIn(f"{reason}:market-1", findings)
                self.assertEqual(merged["issues"][0]["analysis"], valid["text"])
                self.assertEqual(merged["issues"][0]["metrics"], brief["issues"][0]["metrics"])
                self.assertEqual(merged["issues"][0]["sources"], brief["issues"][0]["sources"])
                self.assertEqual(merged["issues"][1:], brief["issues"][1:])
        duplicate = response(valid, valid)
        self.assertIn("market_duplicate_card:market-0", validate_generated_answer(duplicate, {"marketGeneration": request}))
        self.assertIs(merge_market_generation(brief, "not JSON", request)[0], brief)

    async def test_generated_world_explanation_is_the_saved_card_body(self):
        now = datetime(2026, 11, 24, 11, tzinfo=KST)
        source_url = "https://example.com/nikkei"
        brief = build_market_brief({
            "asia": [IndexMove("닛케이 225", Decimal("1"), now.date(), True, source_url)],
        }, [])
        sentence = "일본의 닛케이 225는 장중 오름세를 보였습니다."
        generated = json.dumps({"sections": [{"cardId": "market-2", "text": sentence,
                                              "sourceIds": ["market-2-source-0"]}]}, ensure_ascii=False)
        conversations, results = InMemoryConversationRepository(), InMemoryAnalysisResultRepository()
        with (
            patch("backend.services.chat.orchestrator.conversation_repo", conversations),
            patch("backend.services.chat.orchestrator.analysis_result_repo", results),
            patch("backend.services.chat.orchestrator.load_market_brief", AsyncMock(return_value=brief)),
            patch("backend.services.chat.orchestrator.generate_response", AsyncMock(return_value={
                "text": generated, "model": "test", "provider": "gemini",
            })) as model,
        ):
            response = await process_chat_message("세계 증시 알려줘", session_id="generated-market")
            sources = await process_chat_message("직전 브리핑 출처 보여줘", response["conversationId"], session_id="generated-market")
        model.assert_awaited_once()
        message = response["message"]
        self.assertIn(sentence, message["content"])
        self.assertEqual(message["marketBrief"]["issues"][2]["analysis"], sentence)
        self.assertEqual(response["result"]["marketBrief"], message["marketBrief"])
        self.assertEqual(sources["message"]["marketBrief"]["sources"][0]["url"], source_url)
        restore = conversations.restore_conversation_for_session(response["conversationId"], "generated-market", results)
        self.assertEqual(restore["resultsById"][response["result"]["resultId"]]["marketBrief"], message["marketBrief"])

    async def test_domestic_issue_cards_do_not_pad_weak_evidence_or_extrapolate_index_moves(self):
        now = datetime(2026, 11, 18, 9, 30, tzinfo=KST)
        moves = [IndexMove("코스피", Decimal("0.55"), now.date(), True, "https://example.com/kospi")]
        articles = [
            MarketArticle("코스피 장 초반 상승", "개장 직후 코스피는 상승했다. 전날 외국인은 순매도했다.",
                          "이전 거래 기사", now, "https://example.com/yesterday"),
            MarketArticle("코스피와 금리", "한국은행이 기준금리를 인상할 가능성이 제기됐다.",
                          "전망 기사", now, "https://example.com/forecast"),
        ]
        summary = build_domestic_summary(moves, articles, now)
        self.assertEqual(summary["issues"], [])
        self.assertIn("직접 연결해 설명할 보도", summary["lead"])

    async def test_weekend_summary_uses_last_session_close_and_matching_reports_even_after_36_hours(self):
        now = datetime(2026, 11, 22, 20, 0, tzinfo=KST)
        close = "2026-11-20T15:30:00+09:00"

        def news(article_id, published, title, excerpt):
            return {"datetime": published, "articleId": article_id, "officeId": "123", "officeName": "검수 기사",
                    "title": title, "body": excerpt}

        async def fetch(url):
            if "/domestic/index/" in url:
                return {"datas": [
                    {"itemCode": "KOSPI", "localTradedAt": close, "marketStatus": "CLOSE",
                     "fluctuationsRatio": "-5.21", "closePrice": "4,869.96"},
                    {"itemCode": "KOSDAQ", "localTradedAt": close, "marketStatus": "CLOSE",
                     "fluctuationsRatio": "-5.71", "closePrice": "645.68"},
                ]}
            return {"items": [
                news("01", "202611221745", "코스피 마감 전망", "유가증권시장에서 외국인과 기관은 순매수했다."),
                news("02", "202611201514", "코스피 마감 앞두고 환율 상승", "원·달러 환율은 8원 오른 1350원에 주간 거래를 마쳤다."),
                news("03", "202611191631", "코스피 마감", "삼성전자와 SK하이닉스가 함께 올랐다."),
                news("04", "202611201632", "코스피 하락 마감", "삼성전자와 SK하이닉스가 함께 하락했다."),
                news("05", "202611201634", "코스피 마감", "유가증권시장에서 외국인과 기관은 각각 순매도했다."),
                news("06", "202611201636", "원·달러 환율 상승", "원·달러 환율은 6.2원 오른 1336.2원에 주간 거래를 마쳤다."),
            ]}

        with (
            patch("backend.services.market.market_brief.datetime", wraps=datetime) as clock,
            patch("backend.adapters.world_market._fetch_json_async", side_effect=fetch),
        ):
            clock.now.return_value = now
            summary = await load_domestic_summary()

        self.assertEqual(summary["metrics"], "11월 20일 마감 — 코스피 4,869.96 (-5.21%) · 코스닥 645.68 (-5.71%)")
        self.assertEqual([issue["region"] for issue in summary["issues"]], ["업종", "투자자 수급", "환율"])
        self.assertEqual([issue["sources"][0]["url"].rsplit("/", 1)[-1] for issue in summary["issues"]], ["04", "05", "06"])
        self.assertIn("1,336.2원", summary["issues"][2]["analysis"])

    async def test_closed_market_reports_support_gains_but_reject_intraday_and_mixed_flow(self):
        close = datetime(2026, 11, 20, 16, 0, tzinfo=KST)
        now = datetime(2026, 11, 21, 18, 0, tzinfo=KST)
        moves = [IndexMove("코스피", Decimal("0.50"), close.date(), False, "https://example.com/kospi")]
        articles = [
            MarketArticle("코스피 상승 마감", "장중 삼성전자와 SK하이닉스가 하락했다.",
                          "장중 보도", close, "https://example.com/intraday"),
            MarketArticle("코스피 상승 마감", "삼성전자와 SK하이닉스가 함께 올랐다.",
                          "마감 보도", close, "https://example.com/closing"),
            MarketArticle("코스피 상승 마감", "유가증권시장에서 외국인과 기관은 각각 순매수, 순매도했다.",
                          "수급 보도", close, "https://example.com/mixed"),
        ]
        issues = build_domestic_summary(moves, articles, now)["issues"]
        self.assertEqual([issue["title"] for issue in issues], ["반도체 대형주 동반 상승"])
        self.assertEqual(issues[0]["sources"][0]["url"], "https://example.com/closing")

    async def test_close_context_requires_matching_market_and_consistent_closing_levels(self):
        close = datetime(2026, 11, 20, 17, 0, tzinfo=KST)
        now = datetime(2026, 11, 22, 18, 0, tzinfo=KST)
        kosdaq = IndexMove("코스닥", Decimal("-5.71"), close.date(), False, "https://example.com/index", Decimal("645.68"))
        articles = [
            MarketArticle("코스닥 마감", "코스닥은 5.71% 내린 684.81에 장을 마감했다. "
                          "삼성전자와 SK하이닉스가 함께 하락했다. 반도체 수출 규제 우려가 반도체주에 부담을 줬다.",
                          "종가 불일치 기사", close, "https://example.com/wrong"),
            MarketArticle("코스피와 코스닥 하락 마감", "코스닥은 5.71% 내린 645.68에 거래를 마쳤다. "
                          "삼성전자와 SK하이닉스가 함께 하락했다.",
                          "정규장 마감", close, "https://example.com/stocks"),
            MarketArticle("코스피 하락 배경", "미국 반도체주 급락 여파가 코스피에도 부담을 줬다.",
                          "시장 해설", close, "https://example.com/driver"),
            MarketArticle("코스피 외국인과 기관 순매도", "코스피는 하락 마감했다. 유가증권시장에서 외국인과 기관이 순매도했다.",
                          "수급 마감", close, "https://example.com/flow"),
            MarketArticle("코스피·코스닥 매도 사이드카 발동", "", "거래소 동향", close, "https://example.com/sidecar"),
        ]
        sector, flow = build_domestic_summary([kosdaq], articles, now)["issues"]
        self.assertIn("미국 기술주 약세", sector["analysis"])
        self.assertNotIn("수출 규제", sector["analysis"])
        self.assertEqual([source["url"] for source in sector["sources"]],
                         ["https://example.com/stocks", "https://example.com/driver"])
        self.assertIn("프로그램 매도 주문", flow["analysis"])
        self.assertEqual([source["url"] for source in flow["sources"]],
                         ["https://example.com/flow", "https://example.com/sidecar"])

    async def test_chat_surfaces_sourced_hbm_company_assessments_without_extra_cards(self):
        now = datetime(2026, 11, 20, 15, 45, tzinfo=KST)
        articles = [
            MarketArticle("삼성전자, HBM4 양산 출하", "", "첫 매체", now, "https://example.com/hbm-first"),
            MarketArticle("삼성전자가 HBM4 양산을 시작", "", "둘째 매체", now, "https://example.com/hbm-second"),
            MarketArticle("코스피 개장", "오전 9시 10분 기준 외국인은 순매수 중이다.", "수급", now, "https://example.com/flow"),
            MarketArticle("원달러 환율", "원·달러 환율은 2.5원 내린 1330.5원에 거래됐다.", "환율", now, "https://example.com/fx"),
            MarketArticle("코스피와 금리", "한국은행이 기준금리를 동결했다.", "금리", now, "https://example.com/rates"),
        ]
        conversations, results = InMemoryConversationRepository(), InMemoryAnalysisResultRepository()
        with (
            patch("backend.services.market.market_brief.datetime", wraps=datetime) as clock,
            patch("backend.services.market.market_brief.fetch_domestic_indices", AsyncMock(return_value=[])),
            patch("backend.services.market.market_brief.fetch_domestic_market_news", AsyncMock(return_value=articles)),
            patch("backend.services.chat.orchestrator.conversation_repo", conversations),
            patch("backend.services.chat.orchestrator.analysis_result_repo", results),
            patch("backend.services.chat.orchestrator.generate_response", AsyncMock(return_value=None)) as groq,
        ):
            clock.now.return_value = now
            response = await process_chat_message("오늘 증권 이슈 알려줘", session_id="hbm-flow")

        groq.assert_awaited_once()
        summary = response["message"]["marketSummary"]
        issue, *_ = summary["issues"]
        self.assertEqual([card["region"] for card in summary["issues"]], ["업종", "투자자 수급", "환율"])
        self.assertEqual({source["url"] for source in issue["sources"]}, {articles[0].url, articles[1].url})
        self.assertIn("직접 관련 · 삼성전자", response["message"]["content"])
        self.assertIn("간접 관련 · 삼성물산", response["message"]["content"])
        self.assertIn("보류 · SK하이닉스", response["message"]["content"])
        restored = conversations.restore_conversation_for_session(response["conversationId"], "hbm-flow", results)
        self.assertEqual(restored["resultsById"][response["result"]["resultId"]]["marketSummary"], summary)
