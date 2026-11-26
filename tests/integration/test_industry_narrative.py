from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, patch
import json

from backend.llm.answer_validation import validate_generated_answer
from backend.llm.industry_narrative import read_industry_narrative
from backend.services.chat.industry_answer import build_industry_reply, write_industry_answer


_SOURCE = {
    "sourceId": "supported-device",
    "publisher": "제조사",
    "title": "청람 영상기기 제품 소개",
    "url": "https://example.org/products/device",
    "snippet": "청람 영상기기는 ‘글로우 A3’를 출시했습니다. 야간 점검용 열화상 카메라를 탑재했습니다.",
}
_REQUEST = {"topic": "점검용 영상기기", "role": "direct", "listedOnly": False}
_COMPANY = {"name": "청람 영상기기", "role": "release", "product": "글로우 A3", "evidence": _SOURCE}
_QUOTE = "야간 점검용 열화상 카메라를 탑재했습니다."
_TEXT = "출시한 ‘글로우 A3’에는 야간 점검용 열화상 카메라가 들어 있어요."


def build_reply():
    return build_industry_reply(_REQUEST, {"mode": "rule_based"}, [_COMPANY], {"request": _REQUEST})


def proposal(text=_TEXT, *, source="supported-device", quote=_QUOTE):
    return json.dumps({"items": [{"id": "1", "source": source, "quote": quote, "text": text}]}, ensure_ascii=False)


class IndustryNarrativeValidationTests(TestCase):
    def test_accepts_reworded_explanation_with_matching_source(self):
        request = build_reply()["industryNarrativeRequest"]
        output, findings = read_industry_narrative(proposal(), request)
        self.assertEqual(findings, [])
        self.assertEqual(output, {"1": (_TEXT, "supported-device")})

    def test_rejects_wrong_company_source_or_strengthened_claim(self):
        evidence = {"industryNarrative": build_reply()["industryNarrativeRequest"]}
        for draft in (
            proposal(source="foreign-document"),
            proposal(quote="다른 회사의 발췌입니다."),
            proposal("야간 점검용 ‘글로우 A3’를 직접 생산하고 있어요."),
            proposal("청람 영상기기는 제조 기업으로 야간 점검용 ‘글로우 A3’를 출시했어요."),
            proposal("야간 점검용 ‘글로우 A4’에는 열화상 카메라가 있어요."),
            proposal("야간 점검용 ‘글로우 A3’는 2028년 출시 제품이에요."),
            proposal("‘글로우 A3’에 열화상 카메라를 넣었어요. 수익성이 뛰어나요."),
        ):
            self.assertTrue(validate_generated_answer(draft, evidence), draft)

    def test_specific_product_usage_must_remain_in_the_generated_answer(self):
        request = build_reply()["industryNarrativeRequest"]
        request["candidates"][0]["usage"] = "야간 점검"
        self.assertEqual(read_industry_narrative(proposal(), request)[1], [])
        incomplete = proposal("‘글로우 A3’에는 열화상 카메라가 들어 있어요.")
        self.assertEqual(read_industry_narrative(incomplete, request)[1], ["industry_narrative_missing_usage"])


class IndustryNarrativeReplyTests(IsolatedAsyncioTestCase):
    async def test_structured_reply_carries_accepted_text_and_clickable_source(self):
        result = build_reply()
        with patch("backend.services.chat.industry_answer.generate_response",
                   AsyncMock(return_value={"mode": "gemini", "provider": "gemini", "text": proposal()})):
            await write_industry_answer("어느 회사 제품이야?", result)
        self.assertIn(_TEXT, result["industryAnswer"])
        self.assertEqual(result["industryGeneration"]["reason"], "industry_evidence_narrative")
        self.assertEqual(result["industryPresentation"]["items"][0]["sourceIds"], ["supported-device"])
        self.assertEqual(result["sources"][0]["url"], _SOURCE["url"])
        self.assertNotIn("industryNarrativeRequest", result)

    async def test_missing_model_text_preserves_role_and_partial_limitation(self):
        result = build_industry_reply(
            _REQUEST, {"mode": "rule_based"}, [_COMPANY], {"request": _REQUEST},
            partial="직접 제조는 확인되지 않았어요.",
        )
        with patch("backend.services.chat.industry_answer.generate_response",
                   AsyncMock(return_value={"mode": "provider_error"})):
            await write_industry_answer("어느 회사 제품이야?", result)
        self.assertIn("출시", result["industryAnswer"])
        self.assertIn("직접 제조는 확인되지 않았어요.", result["industryAnswer"])
        self.assertEqual(result["industryGeneration"]["narrativeStatus"], "provider_error")
