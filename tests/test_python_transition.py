"""
Comprehensive Unit & Contract Tests for the Python · NiceGUI · FastAPI Transition (`tests/test_python_transition.py`).
Verifies:
1. Database session manager In-Memory fallback when `DB_HOST` is unset (respecting `dbsrl` DB boundary).
2. Multi-turn context resolution & intent classification (`explore`, `analyze`, `compare`, `evaluate`, anaphora resolution).
3. Financial summary calculation & dynamic comparison metrics.
4. Markdown emphasis sanitizer (`sanitize_answer_text` strips `**`, `__`, `#`, `*`).
5. End-to-end async conversational orchestrator (`process_chat_message`) & `resultId` persistence.
6. 7-section pivoted CSV/Excel report export (`export_report_csv`) with UTF-8 BOM `\ufeff`.
"""
from __future__ import annotations
import asyncio
import os
import unittest

from db.session import db_manager
from db.repositories import conversation_repo, analysis_result_repo
from backend.services.context_resolver import resolve_context
from backend.services.financial_service import calculate_financial_summary
from backend.services.orchestrator import (
    sanitize_answer_text,
    process_chat_message,
)
from backend.services.excel_exporter import export_report_csv


class PythonTransitionTestSuite(unittest.TestCase):
    def test_01_db_boundary_in_memory_fallback(self) -> None:
        """Ensure DB session defaults cleanly to In-Memory fallback when DB_HOST is not set."""
        os.environ.pop("DB_HOST", None)
        db_manager.initialize()
        status = db_manager.status_dict()
        self.assertEqual(status["mode"], "in-memory-fallback")
        self.assertFalse(status["connected"])

    def test_02_context_resolver_intents_and_multi_turn(self) -> None:
        """Verify explore -> analyze -> evaluate -> compare multi-turn context transitions."""
        ctx0 = {"companyIds": [], "intent": "explore"}

        # Step 1: Explore theme
        r1 = resolve_context("AI 반도체 테마 관련주 알려줘", ctx0)
        self.assertEqual(r1["intent"], "explore")
        self.assertEqual(r1["targetThemeId"], "semiconductor")

        # Step 2: Analyze specific company
        r2 = resolve_context("삼성전자 최근 실적과 주가 분석해줘", r1["nextContext"])
        self.assertEqual(r2["intent"], "analyze")
        self.assertEqual(r2["targetCompanyIds"], ["samsung-elec"])

        # Step 3: Contextual follow-up evaluation (anaphora without repeating company name)
        r3 = resolve_context("그럼 지금 투자 매력도는 어때?", r2["nextContext"])
        self.assertEqual(r3["intent"], "evaluate")
        self.assertEqual(r3["targetCompanyIds"], ["samsung-elec"])

        # Step 4: Compare two companies
        r4 = resolve_context("삼성전자와 SK하이닉스 실적 비교해줘", r3["nextContext"])
        self.assertEqual(r4["intent"], "compare")
        self.assertIn("samsung-elec", r4["targetCompanyIds"])
        self.assertIn("sk-hynix", r4["targetCompanyIds"])

    def test_03_financial_summary_calculation(self) -> None:
        """Verify growth rate and margin bps calculation."""
        sample = [
            {"period": "2023", "revenue": 100.0, "operatingProfit": 10.0, "netIncome": 8.0, "operatingMargin": 10.0},
            {"period": "2025", "revenue": 150.0, "operatingProfit": 30.0, "netIncome": 24.0, "operatingMargin": 20.0},
        ]
        summary = calculate_financial_summary(sample)
        self.assertEqual(summary["latestPeriod"], "2025")
        self.assertEqual(summary["revenueGrowthRate"], 50.0)
        self.assertEqual(summary["opProfitGrowthRate"], 200.0)
        self.assertEqual(summary["marginChangeBps"], 1000)

    def test_04_markdown_noise_sanitizer(self) -> None:
        """Verify Harness Engineering Rule #2: strip **, __, #, * emphasis symbols."""
        dirty = "### **삼성전자 실적 분석**\n* __영업이익__이 **크게 증가**했습니다."
        clean = sanitize_answer_text(dirty)
        self.assertNotIn("**", clean)
        self.assertNotIn("__", clean)
        self.assertNotIn("###", clean)
        self.assertIn("- 영업이익이 크게 증가했습니다.", clean)

    def test_05_orchestrator_and_excel_csv_export(self) -> None:
        """Verify end-to-end async orchestration, resultId storage, and 7-section CSV export."""
        async def _run() -> None:
            resp = await process_chat_message("한미반도체와 네오세미텍 비교해줘")
            self.assertIn("conversationId", resp)
            msg = resp["message"]
            self.assertEqual(msg["intent"], "compare")
            self.assertTrue(msg.get("resultId"))
            self.assertNotIn("**", msg["content"])

            stored = await analysis_result_repo.get_result(msg["resultId"])
            self.assertIsNotNone(stored)
            self.assertEqual(stored["intent"], "compare")

            csv_bytes, filename, media_type = export_report_csv(stored)
            self.assertTrue(filename.endswith(".csv"))
            self.assertIn("text/csv", media_type)
            decoded = csv_bytes.decode("utf-8")
            self.assertTrue(decoded.startswith("\ufeff"))
            self.assertIn("[1. AI 금융 리서치 인사이트 리포트 헤더]", decoded)
            self.assertIn("[3.", decoded)
            self.assertIn("[7. 데이터 출처 및 계산 근거(Evidence Links)]", decoded)

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
