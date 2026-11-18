"""Market briefing data, routing, partial coverage and conversation restore."""
import unittest
from datetime import datetime
from decimal import Decimal
from unittest.mock import AsyncMock, patch

from backend.adapters.world_market import IndexMove, MarketArticle, fetch_world_market
from backend.services.context_resolver import resolve_context
from backend.services.conversation_history import KST
from backend.services.market_brief import WORLD_BRIEF_PROMPT, build_domestic_summary, build_market_brief, market_brief_text
from backend.services.orchestrator import process_chat_message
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
        self.assertIn("마감 거래 — 코스피 -2.13%", asia["metrics"])
        self.assertIn("직접 비교하기", asia["analysis"])
        text = market_brief_text(brief)
        for invalid in ("8.99%", "8.80%", "9.11%", "2026", "11-18"):
            self.assertNotIn(invalid, text)

    async def test_unavailable_sources_never_fall_back_to_general_model(self):
        conversations = InMemoryConversationRepository()
        results = InMemoryAnalysisResultRepository()
        no_data = build_market_brief({}, [])
        with (
            patch("backend.services.orchestrator.conversation_repo", conversations),
            patch("backend.services.orchestrator.analysis_result_repo", results),
            patch("backend.services.orchestrator.load_market_brief", AsyncMock(return_value=no_data)),
            patch("backend.services.orchestrator.generate_groq_response", AsyncMock()) as groq,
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
        conversations = InMemoryConversationRepository()
        results = InMemoryAnalysisResultRepository()
        with (
            patch("backend.services.orchestrator.conversation_repo", conversations),
            patch("backend.services.orchestrator.analysis_result_repo", results),
            patch("backend.services.orchestrator.load_domestic_summary", AsyncMock(return_value=summary)),
            patch("backend.services.orchestrator.load_market_brief", AsyncMock(return_value=build_market_brief({}, []))) as world,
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
            self.assertNotIn("marketBrief", message)
            self.assertEqual(resolve_context("응", first["context"])["intent"], "market_brief")
            second = await process_chat_message(WORLD_BRIEF_PROMPT, first["conversationId"], session_id="market-flow")
        world.assert_awaited_once()
        self.assertEqual(first["conversationId"], second["conversationId"])
        self.assertEqual(len(second["message"]["marketBrief"]["issues"]), 3)
        restored = conversations.restore_conversation_for_session(first["conversationId"], "market-flow", results)
        self.assertEqual(restored["resultsById"][first["result"]["resultId"]]["marketSummary"], summary)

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
