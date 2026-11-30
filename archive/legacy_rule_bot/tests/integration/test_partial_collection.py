"""P04 unit and regression tests for partial collection states across orchestrator, UI, and Excel."""
from __future__ import annotations

import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from backend.adapters.market_client import _MARKET_CACHE, _build_live_snapshot, fetch_live_market_data
from backend.services.documents.excel_exporter import build_report_rows
from backend.services.finance.financial_service import calculate_financial_summary
from backend.services.chat.orchestrator import process_chat_message, synthesize_dynamic_financial_answer
from frontend.components.canvas_panel import CanvasPanelController
from frontend.components.chat_view import ChatViewController


class PartialCollectionTests(unittest.TestCase):
    def test_quote_missing_financials_present_never_renders_dash_won_or_zero_won(self):
        fin_rows = [
            {
                "period": "2023",
                "periodType": "annual",
                "basis": "CFS",
                "unit": "조 원",
                "revenue": 258.94,
                "operatingProfit": 6.57,
                "revenue100M": 2589400,
                "operatingProfit100M": 65700,
                "revenueFormatted": "258.94조 원",
                "operatingProfitFormatted": "6.57조 원",
                "operatingMargin": 2.5,
            },
            {
                "period": "2024",
                "periodType": "annual",
                "basis": "CFS",
                "unit": "조 원",
                "revenue": 300.87,
                "operatingProfit": 32.73,
                "revenue100M": 3008700,
                "operatingProfit100M": 327300,
                "revenueFormatted": "300.87조 원",
                "operatingProfitFormatted": "32.73조 원",
                "operatingMargin": 10.9,
            },
        ]
        partial_quote = {
            "ticker": "005930",
            "companyId": "samsung-elec",
            "companyName": "삼성전자",
            "currentPrice": "-",
            "changePrice": "-",
            "changeRate": "-",
            "quoteAvailable": False,
            "marketCap": "350조 원",
            "per": "15.2배",
            "pbr": "1.2배",
            "roe": "9.1%",
            "debtRatio": "26.4%",
            "foreignRate": "51.2%",
            "fetchedAt": "2026.11.05 14:00",
            "missingSections": ["quote"],
        }
        evidence = {
            "companies": [{"id": "samsung-elec", "name": "삼성전자", "ticker": "005930", "roleTag": "종합반도체"}],
            "financials": fin_rows,
            "annualFinancials": fin_rows,
            "quarterlyFinancials": [],
            "financialSummary": calculate_financial_summary(fin_rows),
            "liveQuotes": {"samsung-elec": partial_quote},
            "news": [],
            "sources": [],
            "missingSections": ["quote", "news"],
            "collectionIssues": ["quote", "news"],
            "fetchFailed": False,
        }

        for q_text, intent in (
            ("삼성전자 현재 주가와 실적 분석해줘", "analyze"),
            ("삼성전자 투자 매력도 종합 평가해줘", "evaluate"),
        ):
            ans = synthesize_dynamic_financial_answer(q_text, intent, False, evidence)
            self.assertNotIn("-원", ans)
            self.assertNotIn("0원", ans)
            self.assertIn("미확인", ans)

        # Chat inline KPI strip check
        chat_labels = []
        fake_chat_ui = MagicMock()
        fake_chat_ui.label.side_effect = lambda text: chat_labels.append(str(text)) or MagicMock()
        chat_ctrl = ChatViewController(Mock(), Mock())
        with patch("frontend.components.chat_view.ui", fake_chat_ui):
            chat_ctrl._render_assistant_card({
                "intent": "analyze",
                "content": "실적 요약 본문입니다.",
                "companies": evidence["companies"],
                "financialSummary": evidence["financialSummary"],
                "liveQuotes": evidence["liveQuotes"],
                "missingSections": evidence["missingSections"],
            })
        self.assertIn("현재가 미확인", chat_labels)
        self.assertFalse(any("-원" in lbl for lbl in chat_labels), chat_labels)

        # Canvas price tab check
        canvas_labels = []
        fake_canvas_ui = MagicMock()
        fake_canvas_ui.label.side_effect = lambda text: canvas_labels.append(str(text)) or MagicMock()
        canvas_ctrl = CanvasPanelController(Mock())
        with patch("frontend.components.canvas_panel.ui", fake_canvas_ui):
            canvas_ctrl._render_price_tab(evidence["companies"][0], partial_quote, {"priceHistory": []})
        self.assertIn("현재가 미확인", canvas_labels)
        self.assertTrue(any("조회 시각:" in lbl for lbl in canvas_labels))
        self.assertFalse(any("-원" in lbl for lbl in canvas_labels), canvas_labels)

        # Excel exporter check
        excel_rows = build_report_rows(evidence)
        flat_excel = " | ".join(" ".join(r) for r in excel_rows)
        self.assertIn("현재가 미확인", flat_excel)
        self.assertNotIn("-원", flat_excel)

    def test_quote_present_financials_missing_reports_live_price_honestly(self):
        live_quote = {
            "ticker": "005930",
            "companyId": "samsung-elec",
            "companyName": "삼성전자",
            "currentPrice": "58,500",
            "changePrice": "500",
            "changeRate": "+0.86%",
            "quoteAvailable": True,
            "marketCap": "349조 원",
            "per": "14.8배",
            "pbr": "1.1배",
            "eps": "3,950원",
            "bps": "52,000원",
            "roe": "8.8%",
            "debtRatio": "26.0%",
            "operatingMarginLatest": "-",
            "foreignRate": "51.0%",
            "fetchedAt": "2026.11.05 14:10",
            "missingSections": ["financials", "annualFinancials"],
        }
        evidence = {
            "companies": [{"id": "samsung-elec", "name": "삼성전자", "ticker": "005930"}],
            "financials": [],
            "annualFinancials": [],
            "quarterlyFinancials": [],
            "financialSummary": calculate_financial_summary([]),
            "liveQuotes": {"samsung-elec": live_quote},
            "news": [],
            "sources": [],
            "missingSections": ["financials", "annualFinancials"],
            "fetchFailed": False,
        }
        ans = synthesize_dynamic_financial_answer("삼성전자 분석해줘", "analyze", False, evidence)
        self.assertIn("58,500원", ans)
        self.assertIn("조회 시각 2026.11.05 14:10", ans)
        self.assertNotIn("조회 가능한 재무 데이터가 없습니다.", ans)

    def test_news_only_success_does_not_fail_entire_turn(self):
        evidence = {
            "companies": [{"id": "samsung-elec", "name": "삼성전자", "ticker": "005930"}],
            "financials": [],
            "annualFinancials": [],
            "quarterlyFinancials": [],
            "financialSummary": calculate_financial_summary([]),
            "liveQuotes": {},
            "news": [{"date": "2026.11.05", "title": "삼성전자 반도체 설비 투자 공시", "summary": "신규 라인 가동 준비를 발표했습니다.", "publisher": "한국경제"}],
            "sources": [],
            "missingSections": ["quote", "financials"],
            "fetchFailed": False,
        }
        ans = synthesize_dynamic_financial_answer("삼성전자 소식 알려줘", "analyze", False, evidence)
        self.assertIn("삼성전자 반도체 설비 투자 공시", ans)
        self.assertNotIn("시세와 재무 자료를 현재 조회하지 못했습니다", ans)

    def test_all_failed_returns_honest_failure_without_mock_numbers(self):
        evidence = {
            "companies": [{"id": "samsung-elec", "name": "삼성전자", "ticker": "005930"}],
            "financials": [],
            "annualFinancials": [],
            "quarterlyFinancials": [],
            "financialSummary": None,
            "liveQuotes": {},
            "news": [],
            "sources": [],
            "missingSections": ["quote", "financials", "news", "priceHistory"],
            "fetchFailed": True,
        }
        ans = synthesize_dynamic_financial_answer("삼성전자 분석해줘", "analyze", False, evidence)
        self.assertIn("현재 조회하지 못했습니다", ans)
        self.assertNotIn("-원", ans)

    def test_partial_cache_recovery_and_orchestrator_propagation(self):
        async def run():
            _MARKET_CACHE.clear()
            partial_snap = _build_live_snapshot(
                company_id="samsung-elec",
                ticker="005930",
                basic_data={"stockName": "삼성전자", "closePrice": "-"},
                integration_data={"totalInfos": [{"code": "marketValue", "value": "350조 원"}]},
                annual_data=None,
                quarter_data=None,
                news_data=[{"items": [{"title": "삼성전자 신제품 공개", "body": "삼성전자 신제품 발표", "datetime": "202611051000", "officeName": "매경"}]}],
                chart_data=None,
                price_list_data=None,
            )
            self.assertFalse(partial_snap["quoteAvailable"])
            self.assertIn("quote", partial_snap["missingSections"])
            self.assertEqual(partial_snap["sectionStatus"]["quote"], "missing")
            self.assertEqual(partial_snap["sectionStatus"]["news"], "ok")

            # Simulate expired partial cache followed by full quote recovery
            _MARKET_CACHE["005930"] = {"data": partial_snap, "expires_at": 0.0}

            async def fake_fetch_json(url, timeout=3.5, *, client=None):
                if "/basic" in url:
                    return {"stockName": "삼성전자", "closePrice": "61,000", "compareToPreviousClosePrice": "1,000", "fluctuationsRatio": "1.67"}
                return None

            with patch("backend.adapters.market_client._fetch_json_async", side_effect=fake_fetch_json), \
                 patch("backend.adapters.market_client._enrich_annual_basis", AsyncMock()):
                recovered = await fetch_live_market_data("samsung-elec", "삼성전자")
                self.assertIsNotNone(recovered)
                self.assertTrue(recovered["quoteAvailable"])
                self.assertEqual(recovered["currentPrice"], "61,000")
                self.assertNotIn("quote", recovered["missingSections"])

            # Verify orchestrator preserves missingSections and collectionIssues on message and result
            ev = {
                "companies": [{"id": "samsung-elec", "name": "삼성전자", "ticker": "005930"}],
                "financials": [],
                "annualFinancials": [],
                "quarterlyFinancials": [],
                "priceHistory": [],
                "financialSummary": calculate_financial_summary([]),
                "news": partial_snap["news"],
                "sources": partial_snap["sources"],
                "liveQuotes": {"samsung-elec": partial_snap},
                "isLive": True,
                "fetchFailed": False,
                "missingSections": ["quote", "financials"],
                "collectionIssues": ["quote", "financials"],
            }
            with patch("backend.services.chat.orchestrator.plan_evidence", AsyncMock(return_value=ev)), \
                 patch("backend.services.chat.orchestrator.generate_response", AsyncMock(return_value=None)):
                out = await process_chat_message("삼성전자 최근 소식과 현황 알려줘")
                self.assertEqual(out["message"]["missingSections"], ["quote", "financials"])
                self.assertEqual(out["result"]["missingSections"], ["quote", "financials"])

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
