import os
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import httpx

from backend.llm import generation


class GenerationProvidersTests(IsolatedAsyncioTestCase):
    async def test_gemini_selects_visible_answer_and_does_not_invoke_groq(self):
        def respond(request):
            self.assertEqual(request.url.host, "generativelanguage.googleapis.com")
            self.assertEqual(request.headers.get("x-goog-api-key"), "placeholder")
            self.assertNotIn("key", request.url.params)
            return httpx.Response(200, json={"candidates": [{
                "finishReason": "STOP",
                "content": {"parts": [{"text": "숨은 추론", "thought": True}, {"text": "확인된 내용을 설명합니다."}]},
            }]})

        client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        with patch.dict(os.environ, {"GEMINI_API_KEY": "placeholder"}), \
             patch("backend.llm.gemini_engine.httpx.AsyncClient", return_value=client), \
             patch("backend.llm.generation.generate_groq_response", AsyncMock()) as groq:
            result = await generation.generate_response("질문", "analyze", False, {})
        self.assertEqual(result["provider"], "gemini")
        self.assertEqual(result["text"], "확인된 내용을 설명합니다.")
        groq.assert_not_awaited()

    async def test_rate_limit_and_rejected_financial_values_use_groq(self):
        for response, reason in [
            (httpx.Response(401), "provider_error"),
            (httpx.Response(429), "rate_limited"),
            (httpx.Response(200, json={"candidates": [{"finishReason": "STOP", "content": {
                "parts": [{"text": "확인되지 않은 거래는 9,999억 원입니다."}],
            }}]}), "validation_rejected"),
        ]:
            with self.subTest(reason=reason):
                client = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: response))
                with patch.dict(os.environ, {"GEMINI_API_KEY": "placeholder"}), \
                     patch("backend.llm.gemini_engine.httpx.AsyncClient", return_value=client), \
                     patch("backend.llm.generation.generate_groq_response", AsyncMock(return_value={
                         "text": "근거를 확인했습니다.", "mode": "groq", "model": "test-groq",
                     })) as groq:
                    result = await generation.generate_response("질문", "analyze", False, {})
                groq.assert_awaited_once()
                self.assertEqual(result["provider"], "groq")
                self.assertEqual(result["fallbackReason"], reason)

    async def test_missing_key_and_timeout_fall_back_to_groq(self):
        def timeout(request):
            raise httpx.ReadTimeout("test timeout", request=request)

        for key, reason in [("", "missing_api_key"), ("placeholder", "provider_error")]:
            with self.subTest(reason=reason):
                client = httpx.AsyncClient(transport=httpx.MockTransport(timeout))
                self.addAsyncCleanup(client.aclose)
                with patch.dict(os.environ, {"GEMINI_API_KEY": key}), \
                     patch("backend.llm.gemini_engine.httpx.AsyncClient", return_value=client) as connect, \
                     patch("backend.llm.generation.generate_groq_response", AsyncMock(return_value={
                         "text": "확인된 답변입니다.", "mode": "groq", "model": "test-groq",
                     })) as groq:
                    result = await generation.generate_response("질문", "general", False, {})
                groq.assert_awaited_once()
                self.assertEqual(result["fallbackReason"], reason)
                self.assertEqual(connect.call_count, int(bool(key)))

    async def test_provider_content_block_does_not_resubmit_to_groq(self):
        response = httpx.Response(200, json={"promptFeedback": {"blockReason": "PROHIBITED_CONTENT"}})
        client = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: response))
        with patch.dict(os.environ, {"GEMINI_API_KEY": "placeholder"}), \
             patch("backend.llm.gemini_engine.httpx.AsyncClient", return_value=client), \
             patch("backend.llm.generation.generate_groq_response", AsyncMock()) as groq:
            result = await generation.generate_response("질문", "general", False, {})
        self.assertEqual(result["mode"], "provider_blocked")
        groq.assert_not_awaited()
