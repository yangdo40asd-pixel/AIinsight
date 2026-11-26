"""Request scope from intent through provider calls, displayed facts and saved evidence."""

from datetime import datetime
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from backend.adapters import market_client
from backend.core.time import KST
from backend.services.chat.orchestrator import process_chat_message
from db.repositories import InMemoryAnalysisResultRepository, InMemoryConversationRepository


class Plan12QuoteScopeTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.conversations = InMemoryConversationRepository()
        self.results = InMemoryAnalysisResultRepository()
        self.urls = []
        self.basic = {"closePrice": "61,000", "compareToPreviousClosePrice": "1,000",
                      "fluctuationsRatio": "1.67", "marketStatus": "CLOSE"}
        self.history = [
            {"localTradedAt": "2025-01-03", "closePrice": "61,000"},
            {"localTradedAt": "2025-01-02", "closePrice": "60,000"},
        ]
        self.enterContext(patch("backend.services.chat.orchestrator.conversation_repo", self.conversations))
        self.enterContext(patch("backend.services.chat.orchestrator.analysis_result_repo", self.results))
        self.generate = self.enterContext(patch(
            "backend.services.chat.orchestrator.generate_response", AsyncMock(return_value=None)
        ))
        self.enterContext(patch.object(market_client, "_fetch_json_async", side_effect=self.fetch))

    async def fetch(self, url, **kwargs):
        self.urls.append(url)
        if url.endswith("/basic"):
            return self.basic
        if "/price?" in url:
            return self.history
        if url.endswith("/integration"):
            return {"totalInfos": [{"code": "per", "value": "12.5배"}, {"code": "pbr", "value": "1.2배"}]}
        self.fail(f"Requested an endpoint outside the quote scope: {url}")

    async def test_line_count_limits_new_quote_and_previous_answer_stays_summarizable(self):
        prompts = ("삼성전자 주가만 한 줄로 알려줘", "SK하이닉스가 지금 얼마에 거래되는지 알려줘")
        for prompt in prompts:
            with self.subTest(prompt=prompt):
                self.urls.clear()
                response = await process_chat_message(prompt, session_id="narrow-quote")
                message, evidence = response["message"], response["result"]
                self.assertEqual(message["intent"], "analyze")
                self.assertEqual(message["responseMode"], "quote_lookup")
                self.assertIn("1월 3일 종가 61,000원", message["content"])
                self.assertNotIn("\n", message["content"])
                self.assertNotRegex(message["content"], r"PER|PBR|매출|외국인|등락률")
                self.assertFalse(message["canvasAvailable"])
                self.assertFalse(evidence["canvasAvailable"])
                self.assertEqual(evidence["resultId"], message["resultId"])
                self.assertEqual(list(evidence["liveQuotes"]), [message["companies"][0]["id"]])
                self.assertEqual({url.split("/")[-1].split("?")[0] for url in self.urls}, {"basic", "price"})
                self.generate.assert_not_awaited()

        self.urls.clear()
        summary = await process_chat_message("방금 답변을 한 줄로 다시 요약해줘", response["conversationId"],
                                             session_id="narrow-quote")
        self.assertEqual(summary["message"]["intent"], "summary")
        self.assertIn("61,000원", summary["message"]["content"])
        self.assertEqual(self.urls, [])

    async def test_follow_up_and_combined_lookup_use_the_same_company_and_only_requested_metrics(self):
        current = await process_chat_message("삼성전자 현재가 알려줘", session_id="quote-follow-up")
        for prompt in ("그 회사 PER도", "주가랑 PER 알려줘"):
            with self.subTest(prompt=prompt):
                self.urls.clear()
                reply = await process_chat_message(prompt, current["conversationId"], session_id="quote-follow-up")
                message = reply["message"]
                self.assertEqual(message["responseMode"], "quote_lookup")
                self.assertIn("삼성전자(005930)", message["content"])
                self.assertIn("PER 12.5배", message["content"])
                self.assertNotIn("PBR", message["content"])
                self.assertTrue(all("/005930/" in url for url in self.urls))
                self.assertEqual(any("/price?" in url for url in self.urls), "주가" in prompt)
                self.assertNotIn("PBR", str(message["sources"]))
                self.assertEqual(message["suggestions"][0]["label"], "주가 차트 보기")

    async def test_requested_change_rate_has_trade_basis_without_unrequested_price(self):
        response = await process_chat_message("SK하이닉스 전일 대비 등락률만 알려줘", session_id="quote-change-rate")
        message = response["message"]
        self.assertIn("1월 3일 종가 기준 등락률 +1.67%", message["content"])
        self.assertNotIn("61,000원", message["content"])
        self.assertNotIn("1,000원", message["content"])
        self.assertEqual(len(message["sources"][0]["citedFacts"]), 1)

    async def test_intraday_price_does_not_answer_todays_close(self):
        self.basic = {**self.basic, "marketStatus": "OPEN"}
        self.history.insert(0, {
            "localTradedAt": datetime.now(KST).date().isoformat(), "closePrice": "61,000",
        })
        response = await process_chat_message("SK하이닉스 오늘 종가만 알려줘", session_id="todays-close")
        self.assertIn("오늘 종가를 이번 조회에서 확인하지 못했습니다", response["message"]["content"])
        self.assertNotIn("61,000원", response["message"]["content"])
        self.assertEqual(response["message"]["sources"], [])
