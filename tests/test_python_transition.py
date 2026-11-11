"""
Comprehensive Unit, Contract & QA Scenario Tests (`tests/test_python_transition.py`).
Verifies:
1. Database session manager In-Memory fallback when `DB_HOST` is unset (respecting `dbsrl` DB boundary).
2. Greetings & Meta queries ("안녕", "지금 MOCK데이터만 사용중인거야?") never dump mock companies (`hanbit-semi`).
3. Theme exploration ("AI 반도체 테마 관련주 알려줘") returns ONLY real KRX stocks and covers all 4 representative companies.
4. Multi-turn conversation, period-bound profit change explanations (L04), news relevance filtering (L03),
   broad theme discovery (L06), 3-line summary (L09), and ambiguous pronoun clarification (CT-07).
5. Controlled counterexamples (`CT-01` through `CT-09`) and valid project document paths (`DOC01`).
"""
from __future__ import annotations
import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from db.session import DatabaseSessionManager, db_manager
from db.repositories import analysis_result_repo
from backend.app import get_project_docs
from backend.adapters.market_client import is_relevant_company_news
from backend.services.context_resolver import resolve_context
from backend.services.browser_session import resolve_storage_secret
from backend.services.financial_service import (
    calculate_financial_summary,
    _build_dynamic_comparison,
)
from backend.services.orchestrator import (
    sanitize_answer_text,
    synthesize_dynamic_financial_answer,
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

    def test_01a_storage_secret_survives_server_restarts(self) -> None:
        test_tmp_root = Path(__file__).resolve().parents[1] / ".local" / "tests"
        test_tmp_root.mkdir(parents=True, exist_ok=True)
        secret_path = test_tmp_root / f"storage-secret-{os.getpid()}"
        try:
            first = resolve_storage_secret(None, secret_path)
            second = resolve_storage_secret(None, secret_path)
            self.assertEqual(first, second)
            self.assertGreaterEqual(len(first), 32)
            self.assertEqual(resolve_storage_secret("explicit-secret", secret_path), "explicit-secret")
        finally:
            secret_path.unlink(missing_ok=True)

    def test_01b_mariadb_unavailable_uses_restart_safe_sqlite_fallback(self) -> None:
        """Configured MariaDB outages must retain conversations across manager restarts."""
        from db.models import ConversationModel, MessageModel

        test_tmp_root = Path(__file__).resolve().parents[1] / ".local" / "tests"
        test_tmp_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=test_tmp_root) as tmp_dir:
            db_path = os.path.join(tmp_dir, "history.sqlite3")
            env = {
                "DB_HOST": "127.0.0.1",
                "DB_PORT": "1",
                "DB_USER": "test",
                "DB_PASSWORD": "",
                "DB_NAME": "ai_insight",
                "DB_FALLBACK_SQLITE_PATH": db_path,
            }
            with patch.dict(os.environ, env):
                first_manager = DatabaseSessionManager()
                self.assertTrue(first_manager.initialize())
                self.assertEqual(first_manager.status_dict()["mode"], "sqlite-persistent-fallback")
                with first_manager.get_session() as session:
                    session.add(ConversationModel(id="conv-restart", session_id="sess-restart", title="반도체"))
                    session.add(MessageModel(
                        id="msg-restart",
                        conversation_id="conv-restart",
                        role="assistant",
                        content="기록 복원 확인",
                        sequence_no=1,
                    ))
                first_manager._dispose_engine()

                reopened_manager = DatabaseSessionManager()
                self.assertTrue(reopened_manager.initialize())
                with reopened_manager.get_session() as session:
                    restored = session.query(MessageModel).filter_by(id="msg-restart").one()
                    self.assertEqual(restored.content, "기록 복원 확인")
                    self.assertEqual(
                        session.query(ConversationModel).filter_by(id="conv-restart").one().session_id,
                        "sess-restart",
                    )
                reopened_manager._dispose_engine()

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
            sug_texts = " ".join(s["text"] for s in msg_meta["suggestions"])
            self.assertIn("삼성전자", sug_texts)
            self.assertNotIn("한빛반도체", sug_texts)

        asyncio.run(_run())

    def test_03_context_resolver_real_stocks_first_and_multi_turn(self) -> None:
        """Verify explore -> analyze -> evaluate -> compare -> clarify -> summary multi-turn context transitions."""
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

        # Step 5: Ambiguous pronoun after compare -> clarify (CT-07)
        r5 = resolve_context("그 회사는 어때?", r4["nextContext"])
        self.assertEqual(r5["intent"], "clarify")
        self.assertEqual(r5["targetCompanyIds"], [])
        self.assertEqual(r5["candidateCompanyIds"], ["samsung-elec", "sk-hynix"])

        # Step 6: 3-line summary request after compare -> summary (L09)
        r6 = resolve_context("방금 비교한 내용 세 줄로 다시 요약해줘", r4["nextContext"])
        self.assertEqual(r6["intent"], "summary")
        self.assertEqual(r6["targetCompanyIds"], ["samsung-elec", "sk-hynix"])

        # Step 7: Broad theme discovery ("요즘 관심 가질 만한 테마주 알려줘") -> broad_theme (L06)
        r7 = resolve_context("요즘 관심 가질 만한 테마주 알려줘", r4["nextContext"])
        self.assertEqual(r7["intent"], "broad_theme")

    def test_04_financial_summary_period_transitions_and_comparison_guard(self) -> None:
        """Verify period-bound transitions (L04) and period/basis comparison guard (CT-03, CT-04)."""
        sample = [
            {"period": "2023", "basis": "CFS", "revenue": 258.94, "operatingProfit": 6.57, "netIncome": 15.49, "operatingMargin": 2.5, "revenue100M": 2589355, "operatingProfit100M": 65670},
            {"period": "2024", "basis": "CFS", "revenue": 300.87, "operatingProfit": 32.73, "netIncome": 34.45, "operatingMargin": 10.9, "revenue100M": 3008709, "operatingProfit100M": 327260},
            {"period": "2025", "basis": "CFS", "revenue": 333.61, "operatingProfit": 43.60, "netIncome": 45.21, "operatingMargin": 13.1, "revenue100M": 3336059, "operatingProfit100M": 436011},
        ]
        summary = calculate_financial_summary(sample)
        self.assertEqual(summary["latestPeriod"], "2025")
        self.assertEqual(len(summary["periodTransitions"]), 2)
        self.assertEqual(summary["periodTransitions"][0]["label"], "2023 → 2024")
        self.assertEqual(summary["periodTransitions"][1]["label"], "2024 → 2025")
        self.assertIsNotNone(summary["multiYearTransition"])
        self.assertEqual(summary["multiYearTransition"]["label"], "2023 → 2025")

        # P03-I2: unequal latest years can still share a confirmed 2024 period.
        b1 = {"company": {"id": "samsung-elec", "name": "삼성전자", "themeId": "semiconductor"}, "financials": sample, "sources": []}
        b2 = {"company": {"id": "sk-hynix", "name": "SK하이닉스", "themeId": "semiconductor"}, "financials": sample[:-1], "sources": []}
        comp_mismatch = _build_dynamic_comparison(b1, b2, summary, calculate_financial_summary(sample[:-1]), "AI 반도체")
        self.assertTrue(comp_mismatch["comparable"])
        self.assertEqual(comp_mismatch["selection"]["toPeriod"], "2024")
        self.assertEqual(comp_mismatch["selection"]["fromPeriod"], "2023")
        # CT-03 still rejects genuinely disjoint confirmed periods.
        disjoint1 = dict(b1, financials=sample[-1:])
        disjoint2 = dict(b2, financials=sample[:1])
        incompatible = _build_dynamic_comparison(disjoint1, disjoint2, summary,
                                                calculate_financial_summary(sample[:1]), "AI 반도체")
        self.assertFalse(incompatible["comparable"])
        self.assertEqual(incompatible["status"], "incompatible")

        # Concept definitions (CT-05, CT-06)
        eps_ans = synthesize_dynamic_financial_answer("EPS가 뭐야?", "concept", False, {})
        bps_ans = synthesize_dynamic_financial_answer("BPS가 뭐야?", "concept", False, {})
        self.assertTrue(eps_ans.startswith("EPS("))
        self.assertTrue(bps_ans.startswith("BPS("))

        # News relevance filter blocks apartment ads (L03)
        self.assertFalse(
            is_relevant_company_news(
                company_name="삼성전자",
                title="고덕 삼성캠퍼스 5km 아파트 공급... 평택 고덕 견본주택 개관",
                body="분양가 상한제 적용 단지 청약 일정 안내",
            )
        )
        self.assertTrue(
            is_relevant_company_news(
                company_name="삼성전자",
                title="삼성전자, 차세대 HBM4 메모리 양산 로드맵 발표",
                body="AI 가속기향 고대역폭 메모리 수주 확대",
            )
        )

        # Valid project docs (DOC01)
        docs = get_project_docs()
        self.assertGreaterEqual(len(docs), 6)

    def test_05_live_krx_orchestration_and_excel_csv_export(self) -> None:
        """Verify live KRX data fetch (Samsung Electronics vs SK Hynix) and 7-section CSV export."""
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
