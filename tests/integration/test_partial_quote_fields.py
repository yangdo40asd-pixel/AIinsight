"""Offline checks for partial daily changes and malformed chart rows."""
import asyncio
from copy import deepcopy
import math
from unittest import TestCase
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from backend.adapters import market_client
from backend.adapters.market_client import _build_live_snapshot, quote_change_fields
from backend.services.documents.excel_exporter import build_report_rows
from frontend.components.canvas_panel import CanvasPanelController


COMPANY = {"id": "samsung-elec", "name": "삼성전자", "ticker": "005930"}


def snapshot(chart=None, fallback=None, basic=None):
    annual = {"financeInfo": {
        "trTitleList": [{"key": "y", "title": "2025.12", "isConsensus": "N"}],
        "rowList": [
            {"title": "매출액", "columns": {"y": {"value": "1,000"}}},
            {"title": "영업이익", "columns": {"y": {"value": "100"}}},
        ],
    }}
    return _build_live_snapshot(
        company_id=COMPANY["id"], ticker=COMPANY["ticker"],
        basic_data=basic or {"stockName": COMPANY["name"], "closePrice": "61,000"},
        integration_data={"totalInfos": [{"code": "per", "value": "12.5배"}]},
        annual_data=annual, quarter_data=None,
        news_data=[{"items": [{"title": "삼성전자 신제품 공개", "body": "삼성전자 신제품을 공개했습니다.",
                               "datetime": "202611051000", "officeName": "언론사"}]}],
        chart_data=chart, price_list_data=fallback,
    )


def result_for(quote):
    return dict(quote, companies=[COMPANY], liveQuotes={COMPANY["id"]: quote})


def quote_export_row(result):
    rows = build_report_rows(result)
    return next(rows[i + 1] for i, row in enumerate(rows) if row and row[0] == "종목명(종목코드)")


def canvas_labels(quote):
    labels = []
    fake_ui = MagicMock()

    def label(text):
        element = MagicMock()
        labels.append((str(text), element))
        return element

    fake_ui.label.side_effect = label
    with patch("frontend.components.canvas_panel.ui", fake_ui):
        CanvasPanelController(Mock())._render_price_tab(COMPANY, quote, {"priceHistory": []})
    return labels


class PartialQuoteFieldsTests(TestCase):
    def test_closed_quote_labels_last_matching_regular_session_without_using_after_hours(self):
        basic = {"stockName": COMPANY["name"], "closePrice": "61,000", "marketStatus": "CLOSE",
                 "overMarketPriceInfo": {"localTradedAt": "2025-01-03T20:00:00+09:00", "overPrice": "61,500"}}
        older = {"localTradedAt": "2025-01-02", "closePrice": "61,000"}
        close = {"localTradedAt": "2025-01-03", "closePrice": "61,000"}
        complete = snapshot(basic=basic, fallback=[older, close])
        self.assertEqual(complete["quoteLabel"], "1월 3일 종가")
        self.assertIn("1월 3일 종가", [text for text, _ in canvas_labels(complete)])
        inconsistent = snapshot(basic=basic, fallback=[older, {**close, "closePrice": "62,000"}])
        self.assertEqual(inconsistent["quoteLabel"], "장 마감 시세")
        self.assertEqual(snapshot(basic={**basic, "marketStatus": "OPEN"})["quoteLabel"], "장중 시세")
        self.assertEqual(snapshot(basic={**basic, "marketStatus": None})["quoteLabel"], "조회 시세")

    def test_missing_changes_are_neutral_in_canvas_and_unknown_in_export(self):
        for missing in (None, "-", "N/A", "NaN", float("nan"), float("inf")):
            with self.subTest(missing=missing):
                quote = snapshot()
                quote.update(changePrice=missing, changeRate=missing)
                labels = canvas_labels(quote)
                self.assertIn("61,000원", [text for text, _ in labels])
                text, node = next(item for item in labels if item[0].startswith("전일대비"))
                self.assertEqual(text, "전일대비 미확인 (등락률 미확인)")
                self.assertIn("text-slate-500", node.classes.call_args.args[0])
                self.assertNotIn("text-rose", node.classes.call_args.args[0])
                self.assertNotIn("text-blue", node.classes.call_args.args[0])
                self.assertEqual(quote_export_row(result_for(quote))[1:4], ["61,000원", "미확인", "미확인"])

    def test_change_fields_are_independent_and_missing_field_does_not_hide_valid_one(self):
        for amount, rate, expected in (("100", None, ["100원", "미확인"]),
                                       (None, "+1.0%", ["미확인", "+1.0%"]),
                                       (0, None, ["0원", "미확인"])):
            with self.subTest(amount=amount, rate=rate):
                quote = snapshot()
                quote.update(changePrice=amount, changeRate=rate)
                self.assertEqual(quote_export_row(result_for(quote))[2:4], expected)
                _, node = next(item for item in canvas_labels(quote) if item[0].startswith("전일대비"))
                self.assertIn("text-slate-500", node.classes.call_args.args[0])

    def test_genuine_zero_change_is_preserved_and_neutral_without_mutation(self):
        quote = snapshot()
        quote.update(changePrice=0, changeRate="0.00%")
        original = deepcopy(quote)
        self.assertEqual(quote_change_fields(quote), {"changePrice": 0, "changeRate": "0.00%", "direction": 0})
        text, node = next(item for item in canvas_labels(quote) if item[0].startswith("전일대비"))
        self.assertEqual(text, "전일대비 0원 (0.00%)")
        self.assertIn("text-slate-500", node.classes.call_args.args[0])
        self.assertEqual(quote_export_row(result_for(quote))[2:4], ["0원", "0.00%"])
        self.assertEqual(quote, original)

    def test_complete_positive_and_negative_changes_keep_direction_and_values(self):
        for amount, rate, color in (("500", "+1.0%", "text-rose-600"),
                                    ("-500", "-1.0%", "text-blue-600")):
            with self.subTest(rate=rate):
                quote = snapshot()
                quote.update(changePrice=amount, changeRate=rate)
                text, node = next(item for item in canvas_labels(quote) if item[0].startswith("전일대비"))
                self.assertEqual(text, f"전일대비 {amount}원 ({rate})")
                self.assertIn(color, node.classes.call_args.args[0])
                self.assertEqual(quote_export_row(result_for(quote))[2:4], [f"{amount}원", rate])

    def test_bad_chart_rows_are_isolated_and_valid_prices_are_not_changed(self):
        chart = [
            {"localDate": "20261101", "closePrice": None},
            {"localDate": "20261102", "closePrice": "N/A"},
            {"localDate": "20261103", "closePrice": "NaN"},
            {"localDate": "20261104", "closePrice": "60,000", "openPrice": 0,
             "highPrice": "N/A", "lowPrice": None, "accumulatedTradingVolume": "NaN"},
            {"localDate": "20261105", "closePrice": 61000, "accumulatedTradingVolume": 0},
            None,
        ]
        original = deepcopy(chart)
        value = snapshot(chart)
        self.assertEqual([r["closePrice"] for r in value["priceHistory"]], [60000.0, 61000.0])
        self.assertEqual([r["date"] for r in value["priceHistory"]], ["2026.11.04", "2026.11.05"])
        self.assertEqual(value["priceHistory"][0]["openPrice"], 0)
        self.assertIsNone(value["priceHistory"][0]["highPrice"])
        self.assertIsNone(value["priceHistory"][0]["lowPrice"])
        self.assertIsNone(value["priceHistory"][0]["volume"])
        self.assertEqual(value["priceHistory"][1]["volume"], 0)
        self.assertEqual(chart, original)
        self.assertEqual(value["sectionStatus"]["priceHistory"], "ok")

    def test_only_invalid_chart_is_missing_while_other_collections_survive(self):
        for bad in (None, "N/A", "NaN", float("nan"), float("inf")):
            with self.subTest(close=bad):
                value = snapshot([{"localDate": "20261105", "closePrice": bad}])
                self.assertTrue(value["quoteAvailable"])
                self.assertEqual(value["currentPrice"], "61,000")
                self.assertEqual(value["priceHistory"], [])
                self.assertEqual(value["sectionStatus"]["priceHistory"], "missing")
                self.assertIn("priceHistory", value["missingSections"])
                self.assertEqual(value["annualFinancials"][0]["revenue100M"], 1000)
                self.assertEqual(len(value["news"]), 1)
                self.assertEqual(value["per"], "12.5배")

    def test_invalid_primary_chart_uses_valid_daily_fallback_without_fake_rows(self):
        fallback = [{"localTradedAt": "2026-11-05", "closePrice": "61,000", "accumulatedTradingVolume": 0},
                    {"localTradedAt": "2026-11-04", "closePrice": None},
                    {"localTradedAt": "2026-11-03", "closePrice": "60,000"}]
        value = snapshot([{"localDate": "20261105", "closePrice": "N/A"}], fallback)
        self.assertEqual([r["closePrice"] for r in value["priceHistory"]], [60000.0, 61000.0])
        self.assertEqual([r["date"] for r in value["priceHistory"]], ["2026.11.03", "2026.11.05"])
        self.assertTrue(all(math.isfinite(r["closePrice"]) for r in value["priceHistory"]))
        self.assertIsNone(value["priceHistory"][0]["openPrice"])

    def test_explicit_zero_price_history_value_is_not_treated_as_a_missing_value(self):
        value = snapshot([{"localDate": "20261105", "closePrice": 0, "accumulatedTradingVolume": 0}])
        self.assertEqual(value["priceHistory"][0]["closePrice"], 0.0)
        self.assertEqual(value["priceHistory"][0]["volume"], 0)

    def test_fetch_keeps_quote_when_chart_response_contains_malformed_numbers(self):
        fetch = AsyncMock(side_effect=[
            {"stockName": COMPANY["name"], "closePrice": "61,000"},
            None, None, None, [], [{"localDate": "20261105", "closePrice": "N/A"}], [],
        ])
        with patch.dict(market_client._MARKET_CACHE, {}, clear=True), \
                patch.object(market_client, "_fetch_json_async", fetch), \
                patch.object(market_client, "_enrich_annual_basis", AsyncMock()):
            value = asyncio.run(market_client.fetch_live_market_data(COMPANY["id"], COMPANY["name"]))
        self.assertEqual(fetch.await_count, 7)
        self.assertTrue(value["quoteAvailable"])
        self.assertEqual(value["currentPrice"], "61,000")
        self.assertEqual(value["priceHistory"], [])
        self.assertIn("priceHistory", value["missingSections"])
