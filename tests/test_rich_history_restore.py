"""Regression coverage for replaying rich messages and their exportable result."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import URL, create_engine, inspect

from backend.services.excel_exporter import HAS_OPENPYXL, export_report_excel_or_csv
from db.models import (
    AnalysisResultModel,
    Base,
    ConversationContextModel,
    ConversationModel,
    MessageModel,
    MessagePresentationModel,
)
from db.repositories import SqlAlchemyAnalysisResultRepository, SqlAlchemyConversationRepository
from db.session import DatabaseSessionManager


def _run_immediate_repository_coroutine(coroutine):
    """Drive these DB-only async wrappers without starting a socket-backed event loop."""
    try:
        yielded = coroutine.send(None)
    except StopIteration as completed:
        return completed.value
    finally:
        coroutine.close()
    raise AssertionError(f"Repository coroutine unexpectedly yielded: {yielded!r}")


class RichHistoryRestoreTest(unittest.TestCase):
    def test_restart_restores_rich_cards_canvas_result_and_excel_export(self) -> None:
        temp_root = Path(__file__).resolve().parents[1] / ".local" / "tests"
        temp_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=temp_root) as temp_dir:
            database_path = str(Path(temp_dir) / "rich-history.sqlite3")
            session_id = "sess-rich-restore"

            # Start with the pre-fix schema to verify the new table is additive.
            legacy_engine = create_engine(URL.create("sqlite", database=database_path))
            Base.metadata.create_all(
                legacy_engine,
                tables=[
                    ConversationModel.__table__,
                    MessageModel.__table__,
                    ConversationContextModel.__table__,
                    AnalysisResultModel.__table__,
                ],
            )
            self.assertNotIn("message_presentations", inspect(legacy_engine).get_table_names())
            legacy_engine.dispose()

            with patch.dict(os.environ, {"DB_HOST": "", "DB_FALLBACK_SQLITE_PATH": database_path}):
                first_manager = DatabaseSessionManager()
                self.assertTrue(first_manager.initialize())
                self.assertIn("message_presentations", inspect(first_manager.engine).get_table_names())

                first_history = SqlAlchemyConversationRepository()
                first_results = SqlAlchemyAnalysisResultRepository()
                with patch.object(first_history, "_database", return_value=first_manager), patch.object(
                    first_results, "_database", return_value=first_manager
                ):
                    conversation = _run_immediate_repository_coroutine(
                        first_history.get_or_create_conversation(None, session_id=session_id)
                    )
                    conversation_id = conversation["id"]
                    _run_immediate_repository_coroutine(
                        first_history.append_message(
                            conversation_id,
                            {"id": "msg-user-rich", "role": "user", "content": "삼성전자 투자 매력도 어때?"},
                            session_id=session_id,
                        )
                    )

                    result = {
                        "resultId": "res-rich-restore",
                        "conversationId": conversation_id,
                        "sessionId": session_id,
                        "question": "삼성전자 투자 매력도 어때?",
                        "intent": "evaluate",
                        "preferredCanvasTab": "financials",
                        "companies": [{"id": "samsung-elec", "name": "삼성전자", "ticker": "005930"}],
                        "annualFinancials": [],
                        "quarterlyFinancials": [],
                        "financials": [],
                        "priceHistory": [],
                        "news": [],
                        "sources": [],
                        "liveQuotes": {},
                        "answerSections": [
                            {"role": "conclusion", "text": "실적과 지표를 함께 살펴본 평가입니다."},
                            {"role": "financials", "title": "실적 흐름", "text": "매출과 영업이익 흐름입니다."},
                        ],
                    }
                    first_results.save(result)
                    _run_immediate_repository_coroutine(
                        first_history.append_message(
                            conversation_id,
                            {
                                "id": "msg-ai-rich",
                                "role": "assistant",
                                "content": "실적과 지표를 함께 살펴본 평가입니다.\n\n매출과 영업이익 흐름입니다.",
                                "intent": "evaluate",
                                "resultId": result["resultId"],
                                "canvasAvailable": True,
                                "answerSections": result["answerSections"],
                                "suggestions": [{"text": "최근 실적도 보여줘"}],
                            },
                            session_id=session_id,
                        )
                    )
                    _run_immediate_repository_coroutine(
                        first_history.append_message(
                            conversation_id,
                            {
                                "id": "msg-ai-concept",
                                "role": "assistant",
                                "content": "PER은 주가수익비율입니다.",
                                "intent": "concept",
                                "answerSections": [{"role": "conclusion", "text": "PER은 주가수익비율입니다."}],
                                "suggestions": [{"text": "PBR도 설명해줘"}],
                            },
                            session_id=session_id,
                        )
                    )
                    # Simulate a record written before the presentation table existed.
                    with first_manager.get_session() as session:
                        session.query(MessagePresentationModel).filter_by(
                            message_id="msg-ai-rich"
                        ).delete()
                first_manager._dispose_engine()

                reopened_manager = DatabaseSessionManager()
                try:
                    self.assertTrue(reopened_manager.initialize())
                    reopened_history = SqlAlchemyConversationRepository()
                    reopened_results = SqlAlchemyAnalysisResultRepository()
                    with patch.object(reopened_history, "_database", return_value=reopened_manager), patch.object(
                        reopened_results, "_database", return_value=reopened_manager
                    ):
                        restored = reopened_history.restore_conversation_for_session(
                            conversation_id,
                            session_id,
                            result_repo=reopened_results,
                        )

                    self.assertIsNotNone(restored)
                    restored_messages = {message["id"]: message for message in restored["messages"]}
                    rich_message = restored_messages["msg-ai-rich"]
                    self.assertEqual(rich_message["answerSections"], result["answerSections"])
                    self.assertTrue(rich_message["canvasAvailable"])
                    self.assertIn(result["resultId"], restored["resultsById"])
                    self.assertEqual(restored_messages["msg-ai-concept"]["intent"], "concept")
                    self.assertEqual(
                        restored_messages["msg-ai-concept"]["answerSections"][0]["text"],
                        "PER은 주가수익비율입니다.",
                    )

                    with patch.object(reopened_results, "_database", return_value=reopened_manager):
                        export_result = reopened_results.get_for_session(result["resultId"], session_id)
                        self.assertIsNotNone(export_result)
                        self.assertIsNone(
                            reopened_results.get_for_session(result["resultId"], "another-session")
                        )
                        file_bytes, filename, _ = export_report_excel_or_csv(
                            export_result,
                            prefer_xlsx=True,
                        )
                    self.assertTrue(file_bytes)
                    if HAS_OPENPYXL:
                        self.assertTrue(filename.endswith(".xlsx"))
                        self.assertEqual(file_bytes[:2], b"PK")
                finally:
                    reopened_manager._dispose_engine()


if __name__ == "__main__":
    unittest.main()
