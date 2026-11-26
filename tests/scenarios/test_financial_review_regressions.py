"""Financial evidence regressions; every external request is replaced by a test double."""
import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from backend.adapters.catalog import _make_period_rows, get_normalized_source
from backend.adapters import market_client
from backend.adapters.market_client import (
    _parse_financial_sheet, _parse_num, _build_live_snapshot, is_relevant_company_news,
)
from backend.services.finance.financial_service import (
    _load_company_bundle, _build_dynamic_comparison, calculate_financial_summary,
)


def row(period, revenue=100, profit=10, **metadata):
    return dict(period=period, revenue=revenue, operatingProfit=profit,
                revenue100M=revenue, operatingProfit100M=profit,
                operatingMargin=profit / revenue * 100 if revenue else 0,
                unit="억 원", basis="CFS", currency="KRW", **metadata)


def bundle(name, rows):
    return {"company": {"id": name, "name": name, "themeId": None},
            "financials": rows, "sources": []}


def compare(rows_a, rows_b):
    return _build_dynamic_comparison(bundle("A", rows_a), bundle("B", rows_b),
                                    calculate_financial_summary(rows_a),
                                    calculate_financial_summary(rows_b), "동종기업")


def sheet(basis=None):
    info = {"trTitleList": [{"key": "p", "title": "2025.12", "isConsensus": "N"}],
            "rowList": [
                {"title": "영업이익률", "columns": {"p": {"value": "10"}}},
                {"title": "매출액", "columns": {"p": {"value": "1,000"}}},
                {"title": "영업이익", "columns": {"p": {"value": "100"}}},
            ]}
    if basis is not None:
        info["basis"] = basis
    return {"financeInfo": info}


class FinancialReviewRegressions(unittest.TestCase):
    def fetch_with_responses(self, responses):
        fetch = AsyncMock(side_effect=responses)
        with patch.dict(market_client._MARKET_CACHE, {}, clear=True), patch.object(market_client, "_fetch_json_async", fetch):
            result = asyncio.run(market_client.fetch_live_market_data("samsung-elec", "삼성전자"))
        self.assertEqual(fetch.await_count, 7)
        return result

    def test_basic_failure_still_collects_real_financial_response(self):
        result = self.fetch_with_responses([None, None, sheet("CFS"), None, [], [], None])
        self.assertEqual(result["currentPrice"], "-")
        self.assertEqual(result["changeRate"], "-")
        self.assertFalse(result["quoteAvailable"])
        self.assertEqual(result["annualFinancials"][0]["operatingProfit100M"], 100)
        self.assertIn("quote", result["missingSections"])
        self.assertNotIn("financials", result["missingSections"])
        with patch("backend.services.finance.financial_service.fetch_live_market_data", new=AsyncMock(return_value=result)):
            bundle_result = asyncio.run(_load_company_bundle("samsung-elec"))
        self.assertFalse(bundle_result["fetchFailed"])
        self.assertEqual(bundle_result["financials"][0]["revenue100M"], 1000)

    def test_basic_failure_still_collects_price_history_without_inventing_quote(self):
        chart = [{"localDate": "20251104", "closePrice": 100, "accumulatedTradingVolume": 200}]
        result = self.fetch_with_responses([None, None, None, None, [], chart, None])
        self.assertEqual(result["currentPrice"], "-")
        self.assertEqual(result["changePrice"], "-")
        self.assertEqual(result["priceHistory"][0]["closePrice"], 100)

    def test_basic_failure_still_collects_company_news(self):
        news = [{"items": [{"title": "삼성전자 공급계약 공시", "body": "삼성전자 신규 제품 공급", "datetime": "20251104120000", "officeId": "001", "articleId": "123"}]}]
        result = self.fetch_with_responses([None, None, None, None, news, [], None])
        self.assertEqual(result["news"][0]["title"], "삼성전자 공급계약 공시")
        self.assertEqual(result["companyName"], "삼성전자")
        self.assertFalse(result["quoteAvailable"])

    def test_all_market_regions_failure_returns_none(self):
        self.assertIsNone(self.fetch_with_responses([None] * 7))

    def test_empty_json_payloads_are_not_reported_as_market_success(self):
        self.assertIsNone(self.fetch_with_responses([{}, {}, {}, {}, [], [], []]))

    def test_valuation_response_survives_missing_basic_quote(self):
        result = self.fetch_with_responses([None, {"totalInfos": [{"code": "pbr", "value": "1.2배"}]}, None, None, [], [], None])
        self.assertEqual(result["pbr"], "1.2배")
        self.assertFalse(result["quoteAvailable"])

    def test_one_actual_period_does_not_invent_growth_from_forecast(self):
        result = calculate_financial_summary([row("2025", 100), row("2026(E)", 150, isConsensus=True)])
        self.assertEqual(result["latestPeriod"], "2025")
        self.assertFalse(result["revenueGrowthAvailable"])
        self.assertEqual(result["periodTransitions"], [])
        self.assertNotIn("50.0%", result["trendSummary"])

    def test_forecast_without_suffix_is_not_treated_as_actual(self):
        result = calculate_financial_summary([row("2026", isConsensus=True)])
        self.assertEqual(result["latestPeriod"], "-")

    def test_growth_uses_each_rows_unit_and_chronological_period(self):
        first = row("2024", 1, 0.1)
        first.pop("revenue100M")
        first.pop("operatingProfit100M")
        first["unit"] = "조 원"
        result = calculate_financial_summary([row("2025", 12000, 1500), first])
        self.assertEqual(result["revenueGrowthRate"], 20.0)
        self.assertEqual(result["opProfitGrowthRate"], 50.0)
        self.assertEqual(result["periodTransitions"][0]["label"], "2024 → 2025")

    def test_zero_base_is_not_presented_as_zero_percent_growth(self):
        result = calculate_financial_summary([row("2024", 0, 0), row("2025", 100, 20)])
        self.assertFalse(result["revenueGrowthAvailable"])
        self.assertIn("증감률 산출 불가", result["periodTransitions"][0]["summaryText"])
        self.assertIn("증감률 산출 불가", result["trendSummary"])

    def test_loss_reduction_has_no_zero_percent_growth(self):
        result = calculate_financial_summary([row("2024", 100, -20), row("2025", 120, -10)])
        self.assertIsNone(result["opProfitGrowthRate"])
        self.assertEqual(result["opProfitStatusText"], "적자 축소")

    def test_summary_does_not_mix_separate_and_consolidated_rows(self):
        separate = row("2024", 100)
        separate["basis"] = "OFS"
        result = calculate_financial_summary([separate, row("2025", 150)])
        self.assertFalse(result["revenueGrowthAvailable"])

    def test_unknown_accounting_basis_cannot_be_assumed_consolidated(self):
        a, b = row("2025"), row("2025")
        a.pop("basis")
        b.pop("basis")
        result = compare([a], [b])
        self.assertFalse(result["comparable"])
        self.assertIn("미확인", result["mismatchReason"])

    def test_same_label_annual_and_quarter_cannot_be_compared(self):
        result = compare([row("2025.12", periodType="annual")],
                         [row("2025.12", periodType="quarter")])
        self.assertFalse(result["comparable"])

    def test_confirmed_period_cannot_be_compared_to_estimate(self):
        self.assertFalse(compare([row("2025")], [row("2025", isConsensus=True)])["comparable"])

    def test_growth_rank_requires_same_start_period(self):
        result = compare([row("2023"), row("2025", 140)],
                         [row("2024"), row("2025", 130)])
        self.assertTrue(result["comparable"])
        self.assertFalse(result["growthComparable"])
        self.assertFalse(any(m["metricName"].startswith("매출 성장률") for m in result["metrics"]))

    def test_existing_real_company_fetch_failure_does_not_return_its_fixture(self):
        with patch("backend.services.finance.financial_service.fetch_live_market_data", new=AsyncMock(return_value=None)):
            result = asyncio.run(_load_company_bundle("samsung-elec"))
        self.assertEqual(result["financials"], [])
        self.assertEqual(result["priceHistory"], [])
        self.assertTrue(result["fetchFailed"])

    def test_price_success_financial_failure_preserves_price(self):
        live = {"currentPrice": "100,000", "financials": [], "sources": [], "news": []}
        with patch("backend.services.finance.financial_service.fetch_live_market_data", new=AsyncMock(return_value=live)):
            result = asyncio.run(_load_company_bundle("samsung-elec"))
        self.assertEqual(result["liveSnapshot"]["currentPrice"], "100,000")
        self.assertEqual(result["financials"], [])
        self.assertIn("financials", result["missingSections"])
        self.assertFalse(result["fetchFailed"])

    def test_explicit_virtual_fixture_remains_available(self):
        with patch("backend.services.finance.financial_service.fetch_live_market_data", new=AsyncMock(side_effect=AssertionError("network"))):
            result = asyncio.run(_load_company_bundle("hanbit-semi"))
        self.assertTrue(result["financials"])
        self.assertFalse(result["isLive"])

    def test_parser_exact_profit_match_and_missing_net_income(self):
        result = _parse_financial_sheet(sheet(), "annual")["financials"][0]
        self.assertEqual(result["operatingProfit100M"], 100)
        self.assertIsNone(result["netIncome100M"])
        self.assertEqual(result["basis"], "UNKNOWN")
        self.assertEqual(result["periodType"], "annual")

    def test_parser_preserves_explicit_separate_basis(self):
        self.assertEqual(_parse_financial_sheet(sheet("IFRS(별도)"))["financials"][0]["basis"], "OFS")

    def test_profit_margin_cannot_replace_a_missing_operating_profit(self):
        data = sheet()
        data["financeInfo"]["rowList"] = [r for r in data["financeInfo"]["rowList"] if r["title"] != "영업이익"]
        self.assertEqual(_parse_financial_sheet(data)["financials"], [])

    def test_virtual_fixture_does_not_guess_net_income(self):
        result = _make_period_rows([{"period": "2025", "rev100M": 100, "op100M": 20}])[0]
        self.assertIsNone(result["netIncome"])

    def test_relevance_blocks_other_company_and_nearby_apartment_ad(self):
        self.assertFalse(is_relevant_company_news("SK하이닉스 HBM 수주 확대", "매출 성장", "삼성전자"))
        self.assertFalse(is_relevant_company_news("평택 삼성캠퍼스 5km 아파트 공급", "삼성전자 근처 견본주택", "삼성전자"))
        self.assertTrue(is_relevant_company_news("삼성전자 HBM 양산 발표", "메모리 공급", "삼성전자"))

    def test_real_housing_contract_and_management_news_are_not_dropped(self):
        self.assertTrue(is_relevant_company_news("삼성물산 아파트 공사계약 수주", "분양 단지 공사", "삼성물산"))
        self.assertTrue(is_relevant_company_news("삼성전자 스마트 아파트 공급계약 체결", "IoT 솔루션", "삼성전자"))
        self.assertTrue(is_relevant_company_news("삼성전자 임원 인사 발표", "신규 대표 선임", "삼성전자"))

    def test_unknown_source_does_not_return_first_company_source(self):
        result = get_normalized_source("missing-source")
        self.assertEqual(result["sourceId"], "missing-source")
        self.assertIsNone(result["url"])
        self.assertEqual(result["citedFacts"], [])

    def test_nonfinite_numbers_are_missing(self):
        self.assertIsNone(_parse_num("NaN"))
        self.assertIsNone(_parse_num("Infinity"))

    def test_high_per_warning_does_not_claim_measured_earnings_cause(self):
        snap = _build_live_snapshot("A", "000001", {"stockName": "기업A", "closePrice": "100"},
                                   {"totalInfos": [{"code": "per", "value": "100배"}]},
                                   None, None, [], [], [])
        self.assertIn("이유는 이 값만으로 확인되지", snap["perWarning"])
        self.assertNotIn("영향으로 높게 산출된 수치", snap["perWarning"])


if __name__ == "__main__":
    unittest.main()
