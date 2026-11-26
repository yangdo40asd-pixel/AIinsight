"""P06 unit and chart/table contract tests for confirmed vs (E) forecast separation and unit normalization."""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, Mock, patch

from backend.services.finance.result_data import (
    build_financial_chart_options,
    format_financial_period_label,
    is_forecast_row,
    normalize_financial_rows_unit,
    select_chart_financial_rows,
)
from frontend.components.canvas_panel import CanvasPanelController


class FinancialChartContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.mixed_rows = [
            {
                "period": "2022",
                "periodType": "annual",
                "basis": "CFS",
                "unit": "억 원",
                "revenue": 8500,
                "operatingProfit": 850,
                "revenue100M": 8500,
                "operatingProfit100M": 850,
                "operatingMargin": 10.0,
                "isConsensus": False,
            },
            {
                "period": "2023",
                "periodType": "annual",
                "basis": "CFS",
                "unit": "조 원",
                "revenue": 1.10,
                "operatingProfit": 0.11,
                "revenue100M": 11000,
                "operatingProfit100M": 1100,
                "operatingMargin": 10.0,
                "isConsensus": False,
            },
            {
                "period": "2024",
                "periodType": "annual",
                "basis": "CFS",
                "unit": "조 원",
                "revenue": 1.35,
                "operatingProfit": 0.18,
                "revenue100M": 13500,
                "operatingProfit100M": 1800,
                "operatingMargin": 13.3,
                "isConsensus": False,
            },
            {
                "period": "2025(E)",
                "periodType": "annual",
                "basis": "CFS",
                "unit": "조 원",
                "revenue": 1.60,
                "operatingProfit": 0.24,
                "revenue100M": 16000,
                "operatingProfit100M": 2400,
                "operatingMargin": 15.0,
                "isConsensus": True,
            },
        ]

    def test_forecast_detection_and_period_label_formatting(self):
        self.assertFalse(is_forecast_row(self.mixed_rows[0]))
        self.assertTrue(is_forecast_row(self.mixed_rows[3]))
        self.assertEqual(format_financial_period_label(self.mixed_rows[0]), "2022")
        self.assertEqual(format_financial_period_label(self.mixed_rows[3]), "2025(E) 예상")

    def test_default_selection_excludes_forecast_until_requested(self):
        default_rows = select_chart_financial_rows(self.mixed_rows, count=4, include_forecast=False)
        self.assertEqual([r["period"] for r in default_rows], ["2022", "2023", "2024"])

        with_forecast = select_chart_financial_rows(self.mixed_rows, count=4, include_forecast=True)
        self.assertEqual([r["period"] for r in with_forecast], ["2022", "2023", "2024", "2025(E)"])

    def test_unit_normalization_unifies_mixed_100m_and_trillion_rows(self):
        norm_rows, unit = normalize_financial_rows_unit(self.mixed_rows[:3])
        self.assertEqual(unit, "조 원")
        self.assertEqual([r["normalizedRevenue"] for r in norm_rows], [0.85, 1.1, 1.35])
        self.assertEqual([r["normalizedOperatingProfit"] for r in norm_rows], [0.09, 0.11, 0.18])

    def test_echart_options_separate_confirmed_and_forecast_series_and_keep_all_xaxis_labels(self):
        bundle = build_financial_chart_options(self.mixed_rows)
        self.assertTrue(bundle["hasForecast"])
        opts = bundle["echartOptions"]

        # x-axis label interval must be 0 so no period label is skipped
        self.assertEqual(opts["xAxis"]["axisLabel"]["interval"], 0)
        self.assertFalse(opts["xAxis"]["axisLabel"]["hideOverlap"])
        self.assertEqual(opts["xAxis"]["data"], ["2022", "2023", "2024", "2025(E) 예상"])

        # 4 distinct series: confirmed revenue/profit + forecast (E) revenue/profit
        series = opts["series"]
        self.assertEqual(len(series), 4)
        self.assertEqual(series[0]["data"], [0.85, 1.1, 1.35, None])
        self.assertEqual(series[2]["data"], [None, None, None, 1.6])
        self.assertEqual(series[2]["itemStyle"]["borderType"], "dashed")
        self.assertEqual(series[3]["itemStyle"]["borderType"], "dashed")

    def test_canvas_financials_tab_toggles_annual_quarter_count_and_forecast(self):
        echart_calls = []
        table_calls = []
        fake_ui = MagicMock()
        fake_ui.echart.side_effect = lambda opts: echart_calls.append(opts) or MagicMock()
        fake_ui.table.side_effect = lambda **kwargs: table_calls.append(kwargs) or MagicMock()

        ctrl = CanvasPanelController(Mock())
        active_data = {
            "annualFinancials": self.mixed_rows,
            "quarterlyFinancials": [
                {"period": "2024.3Q", "periodType": "quarter", "basis": "CFS", "unit": "억 원", "revenue": 3200, "operatingProfit": 410, "revenue100M": 3200, "operatingProfit100M": 410, "operatingMargin": 12.8},
                {"period": "2024.4Q(E)", "periodType": "quarter", "basis": "CFS", "unit": "억 원", "revenue": 3500, "operatingProfit": 450, "revenue100M": 3500, "operatingProfit100M": 450, "operatingMargin": 12.9, "isConsensus": True},
            ],
        }

        with patch("frontend.components.canvas_panel.ui", fake_ui):
            # 1) Default annual: separates confirmed actuals and 2025(E) 예상 into distinct series
            ctrl._render_financials_tab({"name": "테스트반도체"}, None, active_data)
            self.assertEqual(echart_calls[-1]["xAxis"]["data"], ["2022", "2023", "2024", "2025(E) 예상"])
            self.assertEqual(len(echart_calls[-1]["series"]), 4)
            self.assertEqual([r["kind"] for r in table_calls[-1]["rows"]], ["확정", "확정", "확정", "예상(E)"])

            # 2) Toggle to confirmed-only -> excludes 2025(E)
            ctrl.include_forecast = False
            ctrl._render_financials_tab({"name": "테스트반도체"}, None, active_data)
            self.assertEqual(echart_calls[-1]["xAxis"]["data"], ["2022", "2023", "2024"])
            self.assertEqual([r["kind"] for r in table_calls[-1]["rows"]], ["확정", "확정", "확정"])

            # 3) Re-enable forecast and switch to 3 periods
            ctrl.include_forecast = True
            ctrl.fin_count = 3
            ctrl._render_financials_tab({"name": "테스트반도체"}, None, active_data)
            self.assertEqual(echart_calls[-1]["xAxis"]["data"], ["2023", "2024", "2025(E) 예상"])

            # 4) Switch to quarterly mode
            ctrl.fin_mode = "quarter"
            ctrl._render_financials_tab({"name": "테스트반도체"}, None, active_data)
            self.assertEqual(echart_calls[-1]["xAxis"]["data"], ["2024.3Q", "2024.4Q(E) 예상"])
            self.assertEqual(echart_calls[-1]["yAxis"]["name"], "단위: 억 원")


if __name__ == "__main__":
    unittest.main()
