"""Offline semantic binding checks; all counterexample values exist in evidence."""
from __future__ import annotations

import unittest

from backend.llm.answer_validation import validate_generated_answer
from backend.services.finance.financial_service import calculate_financial_summary


def evidence_fixture():
    def row(year, revenue, profit):
        return {"period": str(year), "periodType": "annual", "unit": "억 원",
                "revenue": revenue, "operatingProfit": profit,
                "revenue100M": revenue, "operatingProfit100M": profit,
                "operatingMargin": profit / revenue * 100}

    primary = [row(2023, 900, 72), row(2024, 1000, 100), row(2025, 1200, 180)]
    peer = [row(2024, 2000, 200), row(2025, 2200, 230)]
    return {"companies": [{"id": "alpha", "name": "한빛반도체"}, {"id": "beta", "name": "새롬메모리"}],
            "financials": primary, "peerFinancials": peer,
            "financialSummary": calculate_financial_summary(primary),
            "peerFinancialSummary": calculate_financial_summary(peer)}


def actual_review_shape_fixture():
    # Self-contained raw amounts preserve the real response's rounding edge.
    rows = [
        {"period": "2024.12", "periodType": "annual", "unit": "조 원",
         "revenue": 300.87, "operatingProfit": 32.73,
         "revenue100M": 3008709, "operatingProfit100M": 327260, "operatingMargin": 10.88},
        {"period": "2025.12", "periodType": "annual", "unit": "조 원",
         "revenue": 333.61, "operatingProfit": 43.60,
         "revenue100M": 3336059, "operatingProfit100M": 436011, "operatingMargin": 13.07},
    ]
    return {"companies": [{"id": "samsung-elec", "name": "삼성전자"}], "financials": rows,
            "financialSummary": calculate_financial_summary(rows)}


class NumericBindingTests(unittest.TestCase):
    def setUp(self):
        self.evidence = evidence_fixture()

    def assertAccepted(self, text):
        self.assertEqual(validate_generated_answer(text, self.evidence), [], text)

    def assertRejected(self, text, reason):
        reasons = validate_generated_answer(text, self.evidence)
        self.assertIn(reason, reasons, (text, reasons))
        # These regressions must be caught by semantic binding, not by banning
        # a number absent from all collected records.
        self.assertFalse(any(r.startswith("unsupported_quantity:") for r in reasons), reasons)

    def test_parallel_metric_growth_rates_are_bound_in_order(self):
        for text in (
            "한빛반도체의 2024년 대비 2025년 매출과 영업이익은 각각 20%, 80% 증가했습니다.",
            "한빛반도체의 2024년 대비 2025년 매출과 영업이익은 20%, 80% 증가했습니다.",
            "한빛반도체의 2024년 대비 2025년 영업이익과 매출은 각각 80%, 20% 증가했습니다.",
        ):
            with self.subTest(text=text):
                self.assertAccepted(text)

    def test_parallel_growth_cannot_reuse_profit_rate_for_revenue(self):
        self.assertRejected(
            "한빛반도체의 2024년 대비 2025년 매출과 영업이익은 각각 80%, 80% 증가했습니다.",
            "period_growth_mismatch:alpha:2024->2025:revenueGrowthRate")

    def test_parallel_growth_cannot_swap_rates(self):
        text = "한빛반도체의 2024년 대비 2025년 매출과 영업이익은 각각 80%, 20% 증가했습니다."
        self.assertRejected(text, "period_growth_mismatch:alpha:2024->2025:revenueGrowthRate")
        self.assertRejected(text, "period_growth_mismatch:alpha:2024->2025:opProfitGrowthRate")

    def test_actual_review_shape_without_company_name(self):
        evidence = {"companies": [{"id": "samsung-elec", "name": "삼성전자"}],
                    "financialSummary": {"revenueGrowthRate": 10.9, "opProfitGrowthRate": 33.2,
                                         "periodTransitions": [{"fromPeriod": "2024.12", "toPeriod": "2025.12",
                                                                "revenueGrowthRate": 10.9, "opProfitGrowthRate": 33.2}]}}
        self.assertEqual(validate_generated_answer(
            "2024년 대비 2025년 매출과 영업이익은 각각 10.9%, 33.2% 증가했습니다.", evidence), [])
        self.assertEqual(validate_generated_answer(
            "2024년 대비 2025년 매출과 영업이익은 각각 33.2%, 33.2% 증가했습니다.", evidence),
            ["period_growth_mismatch:target:2024->2025:revenueGrowthRate"])

    def test_parallel_money_amounts_with_and_without_respectively(self):
        for marker in ("", "각각 "):
            self.assertAccepted(f"한빛반도체의 2025년 매출과 영업이익은 {marker}1,200억 원과 180억 원입니다.")
            self.assertAccepted(f"한빛반도체의 2025년 영업이익과 매출은 {marker}180억 원과 1,200억 원입니다.")

    def test_parallel_money_cannot_swap_metrics(self):
        for marker in ("", "각각 "):
            text = f"한빛반도체의 2025년 매출과 영업이익은 {marker}180억 원과 1,200억 원입니다."
            self.assertRejected(text, "period_metric_mismatch:alpha:2025:revenue")
            self.assertRejected(text, "period_metric_mismatch:alpha:2025:operatingProfit")

    def test_separate_metric_clauses_keep_their_own_quantities(self):
        self.assertAccepted("한빛반도체의 2024년 대비 2025년 매출은 20%, 영업이익은 80% 증가했습니다.")
        self.assertAccepted("한빛반도체의 2025년 매출은 1,200억 원, 영업이익은 180억 원입니다.")
        self.assertRejected("한빛반도체의 2024년 대비 2025년 매출은 80%, 영업이익은 80% 증가했습니다.",
                            "period_growth_mismatch:alpha:2024->2025:revenueGrowthRate")

    def test_reverse_year_comparison_has_the_same_growth_direction(self):
        for base in ("2024년 대비", "2024년보다", "2024년에 비해"):
            with self.subTest(base=base):
                self.assertAccepted(f"한빛반도체의 2025년 영업이익은 {base} 80% 증가했습니다.")
                self.assertRejected(f"한빛반도체의 2025년 영업이익은 {base} 20% 증가했습니다.",
                                    "period_growth_mismatch:alpha:2024->2025:opProfitGrowthRate")

    def test_reverse_year_parallel_growth_is_bound_by_metric(self):
        self.assertAccepted("한빛반도체의 2025년 매출과 영업이익은 2024년 대비 각각 20%, 80% 증가했습니다.")
        self.assertRejected("한빛반도체의 2025년 매출과 영업이익은 2024년 대비 각각 80%, 80% 증가했습니다.",
                            "period_growth_mismatch:alpha:2024->2025:revenueGrowthRate")

    def test_reverse_comparison_money_belongs_to_target_year(self):
        self.assertAccepted("한빛반도체의 2025년 매출은 2024년 대비 증가한 1,200억 원입니다.")
        self.assertRejected("한빛반도체의 2025년 매출은 2024년 대비 증가한 1,000억 원입니다.",
                            "period_metric_mismatch:alpha:2025:revenue")

    def test_margin_levels_are_not_profit_growth_rates(self):
        self.assertAccepted("한빛반도체의 2024년 대비 2025년 영업이익률은 10%에서 15%로 상승했습니다.")
        self.assertAccepted("한빛반도체의 2025년 영업이익률은 2024년 10%에서 15%로 상승했습니다.")
        self.assertAccepted("한빛반도체의 2024년 대비 2025년 영업이익은 80% 증가했고 영업이익률은 15%입니다.")
        self.assertAccepted("한빛반도체의 2024년 대비 2025년 영업이익률은 5%p 상승했습니다.")
        self.assertRejected("한빛반도체의 2024년 대비 2025년 영업이익률은 7%p 상승했습니다.",
                            "period_growth_mismatch:alpha:2024->2025:marginChangePpt")

    def test_sentence_boundary_does_not_mix_unrelated_years(self):
        for boundary in (". ", "。", "! ", "\n"):
            text = f"한빛반도체의 2023년 실적을 확인했습니다{boundary}2024년 대비 2025년 영업이익은 80% 증가했습니다."
            with self.subTest(boundary=boundary):
                self.assertAccepted(text)
        # Without a second-year comparison the later percentage has no annual
        # interval. The earlier sentence must not fabricate 2023 -> 2025.
        self.assertAccepted("한빛반도체의 2023년 실적입니다. 2025년 영업이익 증가율은 80%입니다.")

    def test_sentence_boundary_does_not_mix_unrelated_metrics(self):
        self.assertAccepted("한빛반도체의 2024년 매출입니다. 2025년 현재 자산은 180억 원입니다.")
        self.assertRejected("한빛반도체의 2024년 매출입니다. 2025년 매출은 180억 원입니다.",
                            "period_metric_mismatch:alpha:2025:revenue")

    def test_company_context_survives_sentence_boundary(self):
        self.assertRejected("한빛반도체의 실적입니다. 2025년 매출은 2,200억 원입니다.",
                            "company_quantity_mismatch:alpha:2,200억 원")

    def test_parallel_company_amounts_keep_explicit_ownership(self):
        self.assertAccepted("한빛반도체와 새롬메모리의 2025년 매출은 각각 1,200억 원과 2,200억 원입니다.")
        text = "한빛반도체와 새롬메모리의 2025년 매출은 각각 2,200억 원과 1,200억 원입니다."
        self.assertRejected(text, "company_quantity_mismatch:alpha:2,200억 원")
        self.assertRejected(text, "company_quantity_mismatch:beta:1,200억 원")

    def test_parallel_company_growth_keeps_explicit_ownership(self):
        self.assertAccepted("한빛반도체와 새롬메모리의 2024년 대비 2025년 매출은 각각 20%, 10% 증가했습니다.")
        self.assertRejected("한빛반도체와 새롬메모리의 2024년 대비 2025년 매출은 각각 10%, 20% 증가했습니다.",
                            "period_growth_mismatch:alpha:2024->2025:revenueGrowthRate")

    def test_period_and_company_cannot_be_swapped_after_respectively_clause(self):
        self.assertRejected("한빛반도체와 새롬메모리의 2024년 매출은 각각 1,200억 원과 2,000억 원입니다.",
                            "period_metric_mismatch:alpha:2024:revenue")

    def test_header_interval_binds_from_to_money_with_or_without_company_name(self):
        evidence = actual_review_shape_fixture()
        for owner in ("", "삼성전자는 "):
            for claim in (
                "2024년 12월 대비 2025년 12월에 매출액은 300.9조 원에서 333.6조 원으로 10.9% 증가했습니다.",
                "2024년 12월 대비 2025년 12월에 영업이익은 32.73조 원에서 43.60조 원으로 33.2% 증가했습니다.",
                "2024→2025 매출액은 300.9조 원 → 333.6조 원으로 10.9% 증가했습니다.",
                "2025년 매출액은 2024년 대비 300.9조 원에서 333.6조 원으로 10.9% 증가했습니다.",
            ):
                with self.subTest(owner=owner, claim=claim):
                    self.assertEqual(validate_generated_answer(owner + claim, evidence), [])

    def test_header_interval_cannot_swap_from_to_money_even_without_company_name(self):
        evidence = actual_review_shape_fixture()
        for owner in ("", "삼성전자는 "):
            for metric, before, after, rate, field in (
                ("매출액", "300.9", "333.6", "10.9", "revenue"),
                ("영업이익", "32.73", "43.60", "33.2", "operatingProfit"),
            ):
                text = f"{owner}2024년 12월 대비 2025년 12월에 {metric}은 {after}조 원에서 {before}조 원으로 {rate}% 증가했습니다."
                reasons = validate_generated_answer(text, evidence)
                with self.subTest(owner=owner, metric=metric):
                    self.assertIn(f"period_metric_mismatch:samsung-elec:2024:{field}", reasons)
                    self.assertIn(f"period_metric_mismatch:samsung-elec:2025:{field}", reasons)
                    self.assertFalse(any(r.startswith("unsupported_quantity:") for r in reasons), reasons)

    def test_amounts_with_their_own_years_keep_their_direct_period_bindings(self):
        evidence = actual_review_shape_fixture()
        for owner in ("", "삼성전자는 "):
            for metric, before, after, rate, field in (
                ("매출액", "300.9", "333.6", "10.9", "revenue"),
                ("영업이익", "32.73", "43.60", "33.2", "operatingProfit"),
            ):
                correct = f"{owner}{metric}은 2024년 {before}조 원에서 2025년 {after}조 원으로 {rate}% 증가했습니다."
                wrong = f"{owner}{metric}은 2024년 {after}조 원에서 2025년 {before}조 원으로 {rate}% 증가했습니다."
                with self.subTest(owner=owner, metric=metric):
                    self.assertEqual(validate_generated_answer(correct, evidence), [])
                    self.assertIn(f"period_metric_mismatch:samsung-elec:2024:{field}",
                                  validate_generated_answer(wrong, evidence))

    def test_single_company_without_name_still_checks_metric_and_period(self):
        evidence = actual_review_shape_fixture()
        self.assertEqual(validate_generated_answer("2024년 매출액은 333.6조 원입니다.", evidence),
                         ["period_metric_mismatch:samsung-elec:2024:revenue"])


if __name__ == "__main__":
    unittest.main()
