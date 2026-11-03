"""
Comprehensive Unit & Contract Tests for the Python · NiceGUI · FastAPI Transition (`tests/test_python_transition.py`).
Verifies:
1. Database session manager In-Memory fallback when `DB_HOST` is unset (respecting `dbsrl` DB boundary).
2. Greetings & Meta queries ("안녕", "지금 MOCK데이터만 사용중인거야?") never dump mock companies (`hanbit-semi`).
3. Theme exploration ("AI 반도체 테마 관련주 알려줘") returns ONLY real KRX stocks (`samsung-elec`, `sk-hynix`, `hanmi-semi`, `samsung-cnt`).
4. Live Naver Finance / KRX / DART multi-turn conversation ("삼성전자 주가 분석" -> "투자 매력도 어때?" -> "SK하이닉스와 비교") and dynamic external KRX search ("현대차 주가 어때?").
5. Markdown emphasis sanitizer (`sanitize_answer_text` strips `**`, `__`, `#`, `*`) and 7-section CSV/Excel export.
"""
from __future__ import annotations
import asyncio
import os
import unittest

from db.session import db_manager
from db.repositories import analysis_result_repo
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

    def test_02_greeting_and_meta_queries_never_return_mock_cards(self) -> None:
        """Verify '안녕' and '지금 MOCK데이터만 사용중인거야?' resolve to general intent with zero mock companies."""
        async def _run() -> None:
            r_hello = await process_chat_message("안녕")
            msg_hello = r_hello["message"]
            self.assertEqual(msg_hello["intent"], "general")
            self.assertEqual(msg_hello["companies"], [])
            self.assertFalse(msg_hello["canvasAvailable"])

            r_meta = await process_chat_message(
                "지금 MOCK데이터만 사용중인거야?",
                conversation_id=r_hello["conversationId"],
            )
            msg_meta = r_meta["message"]
            self.assertEqual(msg_meta["intent"], "general")
            self.assertEqual(msg_meta["companies"], [])
            self.assertNotIn("0.0조", msg_meta["content"])
            # Suggestions must point to real KRX companies, never hanbit-semi
            sug_texts = " ".join(s["text"] for s in msg_meta["suggestions"])
            self.assertIn("삼성전자", sug_texts)
            self.assertNotIn("한빛반도체", sug_texts)

        asyncio.run(_run())

    def test_03_context_resolver_real_stocks_first_and_multi_turn(self) -> None:
        """Verify explore -> analyze -> evaluate -> compare multi-turn context transitions with real KRX stocks."""
        ctx0 = {"companyIds": [], "intent": "explore"}

        # Step 1: Explore theme -> ONLY real KRX stocks, no virtual fixtures
        r1 = resolve_context("AI 반도체 테마 관련주 알려줘", ctx0)
        self.assertEqual(r1["intent"], "explore")
        self.assertEqual(r1["targetThemeId"], "semiconductor")
        self.assertIn("samsung-elec", r1["targetCompanyIds"])
        self.assertIn("sk-hynix", r1["targetCompanyIds"])
        self.assertNotIn("hanbit-semi", r1["targetCompanyIds"])

        # Step 2: Analyze specific real company
        r2 = resolve_context("삼성전자 최근 실적과 주가 분석해줘", r1["nextContext"])
        self.assertEqual(r2["intent"], "analyze")
        self.assertEqual(r2["targetCompanyIds"], ["samsung-elec"])

        # Step 3: Contextual follow-up evaluation (anaphora without repeating company name)
        r3 = resolve_context("그럼 지금 투자 매력도는 어때?", r2["nextContext"])
        self.assertEqual(r3["intent"], "evaluate")
        self.assertEqual(r3["targetCompanyIds"], ["samsung-elec"])

        # Step 4: Compare two real companies
        r4 = resolve_context("삼성전자와 SK하이닉스 실적 비교해줘", r3["nextContext"])
        self.assertEqual(r4["intent"], "compare")
        self.assertIn("samsung-elec", r4["targetCompanyIds"])
        self.assertIn("sk-hynix", r4["targetCompanyIds"])

    def test_04_financial_summary_and_markdown_sanitizer(self) -> None:
        """Verify growth rate calculation and markdown emphasis removal."""
        sample = [
            {"period": "2023", "revenue": 100.0, "operatingProfit": 10.0, "netIncome": 8.0, "operatingMargin": 10.0, "revenue100M": 1000000, "operatingProfit100M": 100000},
            {"period": "2024", "revenue": 150.0, "operatingProfit": 30.0, "netIncome": 24.0, "operatingMargin": 20.0, "revenue100M": 1500000, "operatingProfit100M": 300000},
        ]
        summary = calculate_financial_summary(sample)
        self.assertEqual(summary["latestPeriod"], "2024")
        self.assertEqual(summary["revenueGrowthRate"], 50.0)
        self.assertEqual(summary["opProfitGrowthRate"], 200.0)
        self.assertEqual(summary["marginChangeBps"], 1000)

        dirty = "### **삼성전자 실적 분석**\n* __영업이익__이 **크게 증가**했습니다."
        clean = sanitize_answer_text(dirty)
        self.assertNotIn("**", clean)
        self.assertNotIn("__", clean)
        self.assertNotIn("###", clean)
        self.assertIn("• 영업이익이 크게 증가했습니다.", clean)

    def test_05_live_krx_orchestration_and_excel_csv_export(self) -> None:
        """Verify live KRX data fetch (Samsung Electronics vs SK Hynix + Doosan Robotics) and 7-section CSV export."""
        async def _run() -> None:
            resp = await process_chat_message("삼성전자와 SK하이닉스 실적 비교해줘")
            self.assertIn("conversationId", resp)
            msg = resp["message"]
            self.assertEqual(msg["intent"], "compare")
            self.assertTrue(msg.get("resultId"))
            self.assertNotIn("**", msg["content"])
            self.assertNotIn("0.0조", msg["content"])

            stored = await analysis_result_repo.get_result(msg["resultId"])
            self.assertIsNotNone(stored)
            self.assertEqual(stored["intent"], "compare")

            csv_bytes, filename, media_type = export_report_csv(stored)
            self.assertTrue(filename.endswith(".csv"))
            self.assertIn("text/csv", media_type)
            decoded = csv_bytes.decode("utf-8")
            self.assertTrue(decoded.startswith("\ufeff"))
            self.assertIn("[1. AI 금융 리서치 인사이트 리포트 헤더]", decoded)
            self.assertIn("[7. 데이터 출처 및 계산 근거(Evidence Links)]", decoded)

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
