"""Offline regression checks for the generated-answer boundary (no API calls)."""
from __future__ import annotations

import asyncio
import os
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

try:
    import httpx
except ImportError:
    from backend.llm.groq_engine import httpx  # type: ignore[no-redef]

from backend.llm.answer_validation import validate_generated_answer
from backend.llm.groq_engine import generate_groq_response
from backend.services.finance.financial_service import calculate_financial_summary


def evidence_fixture():
    def row(year, revenue, profit):
        return {"period": str(year), "periodType": "annual", "basis": "CFS", "unit": "억 원",
                "revenue": revenue, "operatingProfit": profit, "netIncome": None,
                "revenue100M": revenue, "operatingProfit100M": profit,
                "operatingMargin": profit / revenue * 100}
    primary = [row(2023, 900, 72), row(2024, 1000, 100), row(2025, 1200, 180)]
    peer = [row(2024, 2000, 200), row(2025, 2200, 230)]
    return {"companies": [{"id": "alpha", "name": "한빛반도체"}, {"id": "beta", "name": "새롬메모리"}],
            "financials": primary, "peerFinancials": peer,
            "financialSummary": calculate_financial_summary(primary),
            "peerFinancialSummary": calculate_financial_summary(peer),
            "liveQuotes": {"alpha": {"companyName": "한빛반도체", "ticker": "000001", "fetchedAt": "2026-11-04",
                                       "currentPrice": "25,000", "changePrice": "0", "changeRate": "0%",
                                       "marketCap": "1조 원", "per": "12.5배", "pbr": "1.2배",
                                       "roe": "10%", "debtRatio": "30%", "foreignRate": "20%"}}, "news": []}


class GeneratedAnswerEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.evidence = evidence_fixture()

    def test_valid_annual_intervals_and_amounts_are_accepted(self):
        text = ("한빛반도체는 2024년 매출 1,000억 원에서 2025년 1,200억 원으로 20% 증가했습니다.\n"
                "한빛반도체 영업이익은 2024년 100억 원에서 2025년 180억 원으로 80% 증가했습니다.")
        self.assertEqual(validate_generated_answer(text, self.evidence), [])

    def test_previous_interval_percentage_cannot_be_used_for_multi_year_growth(self):
        text = "한빛반도체의 2023년 대비 2025년 영업이익은 80% 증가했습니다."
        reasons = validate_generated_answer(text, self.evidence)
        self.assertTrue(any(r.startswith("period_growth_mismatch:") for r in reasons), reasons)

    def test_correct_multi_year_growth_is_accepted(self):
        text = "한빛반도체의 2023년 대비 2025년 영업이익은 150% 증가했습니다."
        self.assertEqual(validate_generated_answer(text, self.evidence), [])

    def test_unsupported_money_and_percentage_are_rejected(self):
        for text in ("한빛반도체 매출은 1,999억 원입니다.", "영업이익은 99.8% 늘었습니다."):
            with self.subTest(text=text):
                self.assertTrue(any(r.startswith("unsupported_quantity:") for r in validate_generated_answer(text, self.evidence)))

    def test_catalogue_company_metadata_does_not_authorize_financial_amount(self):
        self.evidence["companies"][0]["financialHighlight"] = "예시 매출 9,999억 원"
        self.evidence["companies"][0]["summary"] = "과거 매출 9,999억 원이라는 설명"
        reasons = validate_generated_answer("한빛반도체 매출은 9,999억 원입니다.", self.evidence)
        self.assertTrue(any(r.startswith("unsupported_quantity:") for r in reasons), reasons)
        self.assertEqual(validate_generated_answer("한빛반도체 매출은 1,200억 원입니다.", self.evidence), [])

    def test_previous_generated_answer_does_not_authorize_new_quantity(self):
        self.evidence["previousAnswer"] = "한빛반도체 매출은 9,999억 원입니다."
        reasons = validate_generated_answer("한빛반도체 매출은 9,999억 원입니다.", self.evidence)
        self.assertTrue(any(r.startswith("unsupported_quantity:") for r in reasons), reasons)
        self.assertEqual(validate_generated_answer("한빛반도체 매출은 1,200억 원입니다.", self.evidence), [])

    def test_values_cannot_be_swapped_between_companies(self):
        text = "한빛반도체의 2025년 매출은 2,200억 원입니다."
        reasons = validate_generated_answer(text, self.evidence)
        self.assertTrue(any(r.startswith("company_quantity_mismatch:") for r in reasons), reasons)

    def test_third_discovery_company_quotes_have_their_own_owner(self):
        self.evidence["companies"].append({"id": "gamma", "name": "정우장비"})
        self.evidence["liveQuotes"]["gamma"] = {"companyName": "정우장비", "currentPrice": "31,000"}
        self.assertEqual(validate_generated_answer("정우장비 현재가는 31,000원입니다.", self.evidence), [])
        self.assertTrue(any(r.startswith("company_quantity_mismatch:gamma:") for r in validate_generated_answer("정우장비 현재가는 25,000원입니다.", self.evidence)))

    def test_values_cannot_be_swapped_between_years(self):
        text = "한빛반도체의 2024년 매출은 1,200억 원입니다."
        reasons = validate_generated_answer(text, self.evidence)
        self.assertTrue(any(r.startswith("period_metric_mismatch:") for r in reasons), reasons)

    def test_multiple_company_comparison_in_one_sentence_is_accepted(self):
        for text in (
            "한빛반도체의 2025년 매출은 1,200억 원이며 새롬메모리의 2025년 매출은 2,200억 원입니다.",
            "한빛반도체와 새롬메모리의 매출은 각각 1,200억 원과 2,200억 원입니다.",
            "한빛반도체는 2024→2025 매출 20% 증가, 새롬메모리는 2024→2025 매출 10% 증가입니다.",
        ):
            with self.subTest(text=text):
                self.assertEqual(validate_generated_answer(text, self.evidence), [])

    def test_growth_rate_ownership_in_same_comparison_sentence(self):
        text = "한빛반도체는 2024→2025 매출 20% 증가, 새롬메모리는 2024→2025 매출 20% 증가입니다."
        self.assertTrue(any(r.startswith("period_growth_mismatch:beta:") for r in validate_generated_answer(text, self.evidence)))

    def test_rounding_and_money_unit_conversion_are_accepted(self):
        self.assertEqual(validate_generated_answer("한빛반도체 매출 0.12조 원, 현재 주가 2.5만 원, PER 12.5배입니다.", self.evidence), [])

    def test_non_numeric_financial_interpretation_is_not_blanket_rejected(self):
        text = "매출 증가와 함께 영업이익률도 높아져 수익성이 개선됐습니다."
        self.assertEqual(validate_generated_answer(text, self.evidence), [])

    def test_ratio_level_does_not_establish_mispricing_or_industry_average(self):
        for text in ("PER 12.5배로 저평가되어 있습니다.", "PER과 PBR이 평균 수준이므로 투자 매력도가 높습니다."):
            with self.subTest(text=text):
                self.assertTrue(any(r.startswith("unsupported_valuation_") for r in validate_generated_answer(text, self.evidence)))
        self.assertEqual(validate_generated_answer("PER이 낮다는 사실만으로 저평가라고 단정하기 어렵습니다.", self.evidence), [])
        self.assertEqual(validate_generated_answer("PER이 낮다고 반드시 저평가를 뜻하지는 않습니다.", self.evidence), [])

    def test_trading_advice_is_rejected_but_relative_multiple_explanation_is_allowed(self):
        self.assertIn("trade_recommendation", validate_generated_answer("보수적 매수를 권장합니다.", self.evidence))
        self.assertEqual(validate_generated_answer("순이익 대비 주가 배수가 상대적으로 낮습니다.", self.evidence), [])

    def test_ratio_values_do_not_prove_stable_reasonable_or_attractive_price(self):
        for text in (
            "PER 12.5배, PBR 1.2배 등 비교적 안정적인 수준입니다.",
            "PER 12.5배이므로 합리적인 가격입니다.",
            "PBR 1.2배로 매력적인 가격입니다.",
        ):
            with self.subTest(text=text):
                self.assertIn("unsupported_valuation_assessment", validate_generated_answer(text, self.evidence))

    def test_ratio_fact_and_explicit_assessment_deferral_remain_available(self):
        for text in (
            "PER 12.5배, PBR 1.2배입니다.",
            "PER과 PBR만으로 안정적인 수준이라고 판단하기 어렵습니다.",
            "PER만으로 합리적인 가격이라고 단정할 수 없습니다.",
            "PBR만으로 매력적인 가격인지는 추가 확인이 필요합니다.",
        ):
            with self.subTest(text=text):
                self.assertEqual(validate_generated_answer(text, self.evidence), [])

    def test_financial_data_does_not_prove_operating_cause(self):
        text = "한빛반도체의 영업이익이 증가한 이유는 공급망 최적화와 원가 절감 덕분입니다."
        reasons = validate_generated_answer(text, self.evidence)
        self.assertTrue(any(r.startswith("unsupported_operating_cause:") for r in reasons), reasons)

    def test_keyword_mention_in_news_is_not_causal_evidence(self):
        self.evidence["news"] = [{"companyName": "한빛반도체", "title": "자동화 기술 전시", "summary": "자동화 신제품을 소개했습니다."}]
        reasons = validate_generated_answer("한빛반도체는 자동화 덕분에 영업이익이 증가했습니다.", self.evidence)
        self.assertTrue(any(r.startswith("unsupported_operating_cause:") for r in reasons), reasons)

    def test_verbatim_reported_cause_and_explicit_limits_are_accepted(self):
        sentence = "한빛반도체는 자동화 덕분에 영업이익이 증가했습니다"
        self.evidence["news"] = [{"companyName": "한빛반도체", "title": "한빛반도체 실적", "summary": sentence}]
        self.assertEqual(validate_generated_answer(sentence + ".", self.evidence), [])
        self.assertEqual(validate_generated_answer("자동화가 이익 증가의 원인인지는 추가 확인이 필요합니다.", self.evidence), [])

    def test_other_company_source_does_not_approve_cause(self):
        sentence = "한빛반도체는 자동화 덕분에 영업이익이 증가했습니다"
        self.evidence["news"] = [{"companyName": "새롬메모리", "title": "", "summary": sentence}]
        self.assertTrue(validate_generated_answer(sentence, self.evidence))


class GroqGenerationBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.evidence = evidence_fixture()

    def _call(self, responses):
        client = MagicMock()
        client.post = AsyncMock(side_effect=responses)
        manager = MagicMock()
        manager.__aenter__ = AsyncMock(return_value=client)
        manager.__aexit__ = AsyncMock(return_value=False)
        with patch.dict(os.environ, {"GROQ_API_KEY": "unit-test-only", "GROQ_MODEL": "unit-test-model"}), \
             patch("backend.llm.groq_engine.HAS_HTTPX", True), \
             patch("backend.llm.groq_engine.httpx.AsyncClient", return_value=manager):
            output = asyncio.run(generate_groq_response("분석해줘", "analyze", False, self.evidence))
        return output, client.post.call_count

    def test_valid_response_is_returned_without_retry(self):
        response = httpx.Response(200, json={"choices": [{"message": {"content": "한빛반도체 매출은 1,200억 원입니다."}}]})
        out, calls = self._call([response])
        self.assertEqual(out["mode"], "groq")
        self.assertEqual(calls, 1)

    def test_invalid_response_is_not_exposed_or_retried(self):
        response = httpx.Response(200, json={"choices": [{"message": {"content": "한빛반도체 매출은 9,999억 원입니다."}}]})
        out, calls = self._call([response])
        self.assertEqual(out["mode"], "validation_rejected")
        self.assertEqual(out["text"], "")
        self.assertTrue(out["validationErrors"])
        self.assertEqual(calls, 1)

    def test_rate_limit_stops_model_loop_and_preserves_retry_after(self):
        out, calls = self._call([httpx.Response(429, headers={"retry-after": "18"})])
        self.assertEqual(out["mode"], "rate_limited")
        self.assertEqual(out["retryAfter"], "18")
        self.assertEqual(calls, 1)

    def test_shared_credential_failure_does_not_try_more_models(self):
        out, calls = self._call([httpx.Response(401)])
        self.assertEqual(out["mode"], "provider_error")
        self.assertEqual(calls, 1)


if __name__ == "__main__":
    unittest.main()
