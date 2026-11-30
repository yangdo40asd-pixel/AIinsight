"""P08 end-to-end multi-turn scenario flow, provider failure recovery, and source usage distinction tests."""
from __future__ import annotations

import asyncio
import os
import unittest
from unittest.mock import AsyncMock, MagicMock, Mock, patch

try:
    import httpx
except ImportError:
    from backend.llm.groq_engine import httpx  # type: ignore[no-redef]

from backend.llm.groq_engine import generate_groq_response
from backend.services.chat.answer_presentation import build_comparison_table_view, partition_turn_sources
from backend.services.documents.excel_exporter import export_report_csv
from backend.services.finance.financial_service import _build_dynamic_comparison, calculate_financial_summary
from backend.services.chat.orchestrator import process_chat_message
from db.repositories import InMemoryAnalysisResultRepository, InMemoryConversationRepository
from frontend.components.canvas_panel import CanvasPanelController
from frontend.components.chat_view import ChatViewController


def _make_company_rows(rev_2023: float, op_2023: float, rev_2024: float, op_2024: float, src_id: str) -> list[dict]:
    return [
        {
            "period": "2023",
            "periodType": "annual",
            "basis": "CFS",
            "unit": "조 원",
            "currency": "KRW",
            "revenue": rev_2023,
            "operatingProfit": op_2023,
            "netIncome": round(op_2023 * 0.85, 2),
            "revenue100M": round(rev_2023 * 10000),
            "operatingProfit100M": round(op_2023 * 10000),
            "revenueFormatted": f"{rev_2023:.2f}조 원",
            "operatingProfitFormatted": f"{op_2023:.2f}조 원",
            "netIncomeFormatted": f"{op_2023 * 0.85:.2f}조 원",
            "operatingMargin": round(op_2023 / rev_2023 * 100, 1),
            "basisEvidence": {"status": "confirmed", "basis": "CFS", "sourceId": src_id},
        },
        {
            "period": "2024",
            "periodType": "annual",
            "basis": "CFS",
            "unit": "조 원",
            "currency": "KRW",
            "revenue": rev_2024,
            "operatingProfit": op_2024,
            "netIncome": round(op_2024 * 0.85, 2),
            "revenue100M": round(rev_2024 * 10000),
            "operatingProfit100M": round(op_2024 * 10000),
            "revenueFormatted": f"{rev_2024:.2f}조 원",
            "operatingProfitFormatted": f"{op_2024:.2f}조 원",
            "netIncomeFormatted": f"{op_2024 * 0.85:.2f}조 원",
            "operatingMargin": round(op_2024 / rev_2024 * 100, 1),
            "basisEvidence": {"status": "confirmed", "basis": "CFS", "sourceId": src_id},
        },
    ]


class P08EndToEndAndResilienceTests(unittest.TestCase):
    def test_p08_v1_eight_stage_conversational_loop_and_canvas_export(self):
        async def run():
            conversations = InMemoryConversationRepository()
            results = InMemoryAnalysisResultRepository()

            samsung_rows = _make_company_rows(258.94, 6.57, 300.87, 32.73, "src-fin-samsung")
            hynix_rows = _make_company_rows(32.77, -7.73, 66.19, 23.47, "src-fin-hynix")
            samsung_sum = calculate_financial_summary(samsung_rows)
            hynix_sum = calculate_financial_summary(hynix_rows)

            samsung_comp = {"id": "samsung-elec", "name": "삼성전자", "ticker": "005930", "themeId": "semiconductor", "roleTag": "종합반도체", "SelectReason": "메모리·파운드리 선도"}
            hynix_comp = {"id": "sk-hynix", "name": "SK하이닉스", "ticker": "000660", "themeId": "semiconductor", "roleTag": "HBM 메모리", "SelectReason": "HBM3E 주도"}

            sources = [
                {"sourceId": "src-fin-samsung", "companyId": "samsung-elec", "companyName": "삼성전자", "type": "financial_statement", "title": "삼성전자 사업보고서", "shortLabel": "삼성전자 · 사업보고서", "publisher": "DART", "date": "2025.03"},
                {"sourceId": "src-fin-hynix", "companyId": "sk-hynix", "companyName": "SK하이닉스", "type": "financial_statement", "title": "SK하이닉스 사업보고서", "shortLabel": "SK하이닉스 · 사업보고서", "publisher": "DART", "date": "2025.03"},
                {"sourceId": "src-news-samsung", "companyId": "samsung-elec", "companyName": "삼성전자", "type": "news", "title": "삼성전자 차세대 메모리 양산", "shortLabel": "삼성전자 뉴스 · 한경", "publisher": "한경", "date": "2026.11.04"},
            ]

            live_quotes = {
                "samsung-elec": {"companyName": "삼성전자", "ticker": "005930", "currentPrice": "58,000", "changePrice": "500", "changeRate": "+0.87%", "quoteAvailable": True, "marketCap": "346조 원", "per": "14.5배", "pbr": "1.1배", "roe": "9.0%", "debtRatio": "26.1%", "foreignRate": "51.0%", "fetchedAt": "2026.11.05 14:00"},
                "sk-hynix": {"companyName": "SK하이닉스", "ticker": "000660", "currentPrice": "195,000", "changePrice": "3,000", "changeRate": "+1.56%", "quoteAvailable": True, "marketCap": "141조 원", "per": "10.2배", "pbr": "2.1배", "roe": "21.4%", "debtRatio": "54.2%", "foreignRate": "54.1%", "fetchedAt": "2026.11.05 14:00"},
            }

            async def fake_plan(intent, target_theme_id, target_company_ids, candidate_company_ids=None, request_message=""):
                if intent == "broad_theme":
                    return {"theme": None, "companies": [], "financials": [], "annualFinancials": [], "quarterlyFinancials": [], "priceHistory": [], "news": [], "sources": [], "liveQuotes": {}, "isLive": True}
                if intent == "explore":
                    return {
                        "theme": {"id": "semiconductor", "name": "AI 반도체", "description": "고대역폭 메모리 및 첨단 패키징 생태계"},
                        "companies": [samsung_comp, hynix_comp],
                        "financials": samsung_rows,
                        "annualFinancials": samsung_rows,
                        "quarterlyFinancials": [],
                        "priceHistory": [],
                        "financialSummary": samsung_sum,
                        "news": [],
                        "sources": sources[:2],
                        "liveQuotes": live_quotes,
                        "isLive": True,
                        "fetchFailed": False,
                    }
                if intent == "compare":
                    comp_obj = _build_dynamic_comparison(
                        {"company": samsung_comp, "financials": samsung_rows, "sources": [sources[0]], "liveSnapshot": live_quotes["samsung-elec"]},
                        {"company": hynix_comp, "financials": hynix_rows, "sources": [sources[1]], "liveSnapshot": live_quotes["sk-hynix"]},
                        samsung_sum, hynix_sum, "AI 반도체", request_message=request_message,
                    )
                    return {
                        "theme": {"id": "semiconductor", "name": "AI 반도체"},
                        "companies": [samsung_comp, hynix_comp],
                        "financials": samsung_rows,
                        "annualFinancials": samsung_rows,
                        "quarterlyFinancials": [],
                        "priceHistory": [],
                        "financialSummary": samsung_sum,
                        "peerFinancials": hynix_rows,
                        "peerFinancialSummary": hynix_sum,
                        "peerPriceHistory": [],
                        "primaryNews": [{"date": "2026.11.04", "title": "삼성전자 차세대 메모리 양산", "summary": "신제품 양산 개시", "sourceId": "src-news-samsung"}],
                        "peerNews": [],
                        "news": [{"date": "2026.11.04", "title": "삼성전자 차세대 메모리 양산", "summary": "신제품 양산 개시", "sourceId": "src-news-samsung"}],
                        "comparison": comp_obj,
                        "sources": sources,
                        "liveQuotes": live_quotes,
                        "isLive": True,
                        "fetchFailed": False,
                    }
                return {
                    "theme": {"id": "semiconductor", "name": "AI 반도체"},
                    "companies": [samsung_comp],
                    "financials": samsung_rows,
                    "annualFinancials": samsung_rows,
                    "quarterlyFinancials": [],
                    "priceHistory": [],
                    "financialSummary": samsung_sum,
                    "news": [{"date": "2026.11.04", "title": "삼성전자 차세대 메모리 양산", "summary": "신제품 양산 개시", "sourceId": "src-news-samsung"}],
                    "sources": [sources[0], sources[2]],
                    "liveQuotes": {"samsung-elec": live_quotes["samsung-elec"]},
                    "isLive": True,
                    "fetchFailed": False,
                }

            with patch("backend.services.chat.orchestrator.conversation_repo", conversations), \
                 patch("backend.services.chat.orchestrator.analysis_result_repo", results), \
                 patch("backend.services.chat.orchestrator.plan_evidence", side_effect=fake_plan), \
                 patch("backend.services.chat.orchestrator.generate_response", AsyncMock(return_value=None)):

                # 1. Explore Theme
                t1 = await process_chat_message("반도체 테마 대표 상장주 알려줘")
                conv_id = t1["conversationId"]
                self.assertEqual(t1["message"]["intent"], "explore")
                self.assertEqual(len(t1["message"]["companies"]), 2)

                # 2. Single Company Analyze
                t2 = await process_chat_message("삼성전자 현재 주가와 실적 분석해줘", conv_id)
                self.assertEqual(t2["message"]["intent"], "analyze")
                self.assertTrue(t2["message"]["resultId"].startswith("res-"))

                # 3. Why Profit Changed (Calculated Financial Change)
                t3 = await process_chat_message("삼성전자 영업이익이 왜 늘었어?", conv_id)
                self.assertEqual(t3["message"]["generationMeta"]["reason"], "calculated_financial_change")
                self.assertIn("2023 대비 2024", t3["message"]["content"])

                # 4. Evaluate
                t4 = await process_chat_message("삼성전자 투자 매력도 종합 평가해줘", conv_id)
                self.assertEqual(t4["message"]["intent"], "evaluate")
                self.assertIn("58,000원", t4["message"]["content"])

                # 5. Compare two companies on 2024 financials
                t5 = await process_chat_message("삼성전자와 SK하이닉스 2024년 실적 비교해줘", conv_id)
                self.assertEqual(t5["message"]["intent"], "compare")
                table_view = build_comparison_table_view(
                    t5["message"]["comparison"],
                    message=t5["message"]["question"],
                    live_quotes=t5["message"]["liveQuotes"],
                    companies=t5["message"]["companies"],
                )
                self.assertEqual(table_view["columns"], ["지표", "삼성전자", "SK하이닉스"])
                self.assertTrue(all("시가총액" not in r["metricName"] for r in table_view["rows"]))

                # 6. Summary (reuses snapshot)
                t6 = await process_chat_message("방금 비교한 내용 세 줄로 요약해줘", conv_id)
                self.assertEqual(t6["message"]["intent"], "summary")
                self.assertLessEqual(len(t6["message"]["content"].splitlines()), 3)

                # 7. Canvas Switcher + Selected-Company Export + Close
                canvas = CanvasPanelController(Mock())
                canvas_box = MagicMock()
                canvas.bind_container(canvas_box)
                with patch("frontend.components.canvas_panel.ui", MagicMock()):
                    canvas.open_result(t5["result"])
                    canvas._set_company_idx(1)
                    active_peer = canvas._resolve_active_company_data(t5["result"])
                    self.assertEqual(active_peer["company"]["id"], "sk-hynix")
                    csv_bytes, fname, _ = export_report_csv(t5["result"], company_id="sk-hynix")
                    self.assertIn("SK하이닉스", fname)
                    self.assertIn("66.19조 원", csv_bytes.decode("utf-8-sig"))
                    canvas.close()
                    canvas_box.set_visibility.assert_called_with(False)

                # 8. Topic switch & New Chat reset
                t8 = await process_chat_message("요즘 관심 가질 만한 테마주 알려줘", conv_id)
                self.assertEqual(t8["context"]["companyIds"], [])
                self.assertIsNone(t8["context"]["themeId"])

                chat_ctrl = ChatViewController(Mock(), Mock())
                chat_ctrl.conversation_id = conv_id
                chat_ctrl.messages = [t1["message"], t2["message"]]
                chat_ctrl.render_stream = Mock()
                chat_ctrl.render_context_bar = Mock()
                chat_ctrl.reset_chat()
                self.assertIsNone(chat_ctrl.conversation_id)
                self.assertEqual(chat_ctrl.messages, [])

        asyncio.run(run())

    def test_p08_v2_provider_failure_recovery_429_401_and_timeout(self):
        async def run():
            ev = {
                "companies": [{"id": "samsung-elec", "name": "삼성전자", "ticker": "005930", "roleTag": "반도체"}],
                "financials": _make_company_rows(258.94, 6.57, 300.87, 32.73, "src-fin-samsung"),
                "annualFinancials": _make_company_rows(258.94, 6.57, 300.87, 32.73, "src-fin-samsung"),
                "quarterlyFinancials": [],
                "priceHistory": [],
                "financialSummary": calculate_financial_summary(_make_company_rows(258.94, 6.57, 300.87, 32.73, "src-fin-samsung")),
                "news": [],
                "sources": [],
                "liveQuotes": {},
                "isLive": True,
                "fetchFailed": False,
            }

            for status_code, expected_mode in ((429, "rate_limited"), (401, "provider_error")):
                client = MagicMock()
                client.post = AsyncMock(return_value=httpx.Response(status_code, headers={"retry-after": "12"}))
                manager = MagicMock()
                manager.__aenter__ = AsyncMock(return_value=client)
                manager.__aexit__ = AsyncMock(return_value=False)

                with patch.dict(os.environ, {"GROQ_API_KEY": "test-key", "GROQ_MODEL": "test-model"}), \
                     patch("backend.llm.groq_engine.HAS_HTTPX", True), \
                     patch("backend.llm.groq_engine.httpx.AsyncClient", return_value=manager):
                    out = await generate_groq_response("삼성전자 실적 분석해줘", "analyze", False, ev)
                    self.assertEqual(out["mode"], expected_mode)
                    self.assertEqual(client.post.call_count, 1)

                # Orchestrator falls back cleanly to deterministic financial answer without exposing raw error codes
                with patch("backend.services.chat.orchestrator.plan_evidence", AsyncMock(return_value=ev)), \
                     patch("backend.services.chat.orchestrator.generate_response", AsyncMock(return_value=out)):
                    reply = await process_chat_message("삼성전자 실적 분석해줘")
                    self.assertEqual(reply["message"]["generationMeta"]["mode"], "rule_based")
                    self.assertEqual(reply["message"]["generationMeta"]["reason"], expected_mode)
                    self.assertIn("300.87조 원", reply["message"]["content"])
                    self.assertNotIn("429", reply["message"]["content"])
                    self.assertNotIn("401", reply["message"]["content"])

        asyncio.run(run())

    def test_p08_v5_source_usage_distinction_preserves_snapshot_and_marks_reference_sources(self):
        msg = {
            "intent": "analyze",
            "question": "삼성전자 2024년 실적 분석해줘",
            "content": "2024년 매출은 300.87조 원, 영업이익은 32.73조 원입니다.",
            "answerSections": [
                {"role": "conclusion", "text": "2024년 매출과 영업이익이 모두 증가했습니다."},
                {"role": "financials", "title": "실적 흐름", "text": "매출액 300.87조 원, 영업이익 32.73조 원입니다."},
            ],
            "sources": [
                {"sourceId": "src-fin-1", "type": "financial_statement", "shortLabel": "삼성전자 · 재무/시세", "title": "삼성전자 사업보고서"},
                {"sourceId": "src-news-1", "type": "news", "shortLabel": "삼성전자 뉴스 · 한경", "title": "삼성전자 신제품 전시회 개최"},
            ],
        }
        used, extra = partition_turn_sources(msg)
        self.assertEqual([s["sourceId"] for s in used], ["src-fin-1"])
        self.assertEqual([s["sourceId"] for s in extra], ["src-news-1"])
        # Original snapshot sources list is untouched
        self.assertEqual(len(msg["sources"]), 2)

        labels, buttons = [], []
        fake_ui = MagicMock()
        fake_ui.label.side_effect = lambda text: labels.append(str(text)) or MagicMock()
        fake_ui.button.side_effect = lambda text=None, **kw: buttons.append(text) or MagicMock()
        ctrl = ChatViewController(Mock(), Mock())
        with patch("frontend.components.chat_view.ui", fake_ui):
            ctrl._render_assistant_card(msg)

        self.assertIn("삼성전자 · 재무/시세", buttons)
        self.assertNotIn("삼성전자 뉴스 · 한경", buttons)
        self.assertIn("스냅샷 참고 출처 +1건", labels)


if __name__ == "__main__":
    unittest.main()
