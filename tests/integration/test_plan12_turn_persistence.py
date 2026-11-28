"""Durable turn regression tests using a private, temporary SQLAlchemy database."""
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from sqlalchemy import URL, create_engine, insert, select
from sqlalchemy.orm import sessionmaker

from db.models import AnalysisResultModel, Base, ConversationContextModel, MessageModel
from db.repositories import (
    SqlAlchemyAnalysisResultRepository,
    SqlAlchemyConversationRepository,
    TurnPersistenceError,
)


class TemporaryDatabase:
    def __init__(self, file: Path, *, with_payload: bool = True):
        self.engine = create_engine(URL.create("sqlite", database=str(file)))
        self.session_factory = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.connected = True
        try:
            Base.metadata.create_all(self.engine)
            if not with_payload:
                with self.engine.begin() as connection:
                    connection.exec_driver_sql("ALTER TABLE messages DROP COLUMN turn_payload")
        except Exception:
            self.engine.dispose()
            raise

    @contextmanager
    def get_session(self):
        with self.session_factory.begin() as session:
            yield session


class Plan12TurnPersistenceTests(IsolatedAsyncioTestCase):
    def use_database(self, *, with_payload: bool = True):
        directory = self.enterContext(TemporaryDirectory())
        database = TemporaryDatabase(Path(directory) / "history.sqlite3", with_payload=with_payload)
        self.addCleanup(database.engine.dispose)
        self.enterContext(patch.object(SqlAlchemyConversationRepository, "_database", return_value=database))
        self.enterContext(patch.object(SqlAlchemyAnalysisResultRepository, "_database", return_value=database))
        return database

    def make_turn(self, name, *, result_id=None):
        source = {"sourceId": f"official-{name}", "type": "official", "title": name}
        return [
            {"id": f"question-{name}", "role": "user", "content": name},
            {
                "id": f"answer-{name}", "role": "assistant", "content": f"확인한 사항 · {name}",
                "responseMode": "industry_discovery", "resultId": result_id, "sources": [source],
                "industryPresentation": {"overview": "", "limitation": "", "items": [
                    {"company": name, "text": f"{name} 공식 자료의 사업 설명", "sourceIds": [source["sourceId"]]},
                ]},
                "responseScope": {"quoteOnly": False, "requestedPeriods": []},
                "suggestions": [{"text": "이 중 상장사는?"}], "canvasAvailable": False,
                "attachments": [{"name": "참고.txt", "text": "저장하면 안 되는 원문", "contentBytes": b"raw"}],
            },
        ]

    async def test_fresh_repository_restores_each_message_and_latest_focus(self):
        self.use_database()
        conversations = SqlAlchemyConversationRepository()
        results = SqlAlchemyAnalysisResultRepository()
        owner = "browser-a"
        conversation_id = (await conversations.get_or_create_conversation(session_id=owner))["id"]

        first = self.make_turn("자동화")
        await conversations.commit_turn(
            conversation_id, messages=first, next_context={"industryDiscoveryFocus": {"topic": "자동화"}},
            title_candidate="처음 질문", session_id=owner, result_repo=results,
        )
        second = self.make_turn("전력 인프라", result_id="result-second")
        second[1]["executionTrace"] = {"overallStatus": "ok", "steps": [{"stage": "context", "status": "ok"}]}
        await conversations.commit_turn(
            conversation_id, messages=second, next_context={"industryDiscoveryFocus": {"topic": "전력 인프라"}},
            title_candidate="두 번째 질문", result={"resultId": "result-second", "canvasAvailable": True},
            session_id=owner, result_repo=results,
        )
        await conversations.commit_turn(
            conversation_id, messages=first, next_context={"industryDiscoveryFocus": {"topic": "오래된 주제"}},
            title_candidate="재시도", session_id=owner, result_repo=results,
        )

        restored_conversations = SqlAlchemyConversationRepository()
        restored_results = SqlAlchemyAnalysisResultRepository()
        history = restored_conversations.restore_conversation_for_session(conversation_id, owner, restored_results)
        self.assertEqual(history["title"], "처음 질문")
        self.assertEqual(len(history["messages"]), 4)
        first_answer, second_answer = history["messages"][1::2]
        self.assertEqual(first_answer["sources"], first[1]["sources"])
        self.assertEqual(second_answer["sources"], second[1]["sources"])
        self.assertEqual(first_answer["industryPresentation"], first[1]["industryPresentation"])
        self.assertEqual(second_answer["industryPresentation"], second[1]["industryPresentation"])
        self.assertEqual(second_answer["responseScope"], second[1]["responseScope"])
        self.assertNotIn("executionTrace", first_answer)
        self.assertEqual(second_answer["executionTrace"], second[1]["executionTrace"])
        self.assertEqual(second_answer["attachments"], [{"name": "참고.txt"}])
        self.assertFalse(second_answer["canvasAvailable"])
        self.assertEqual(history["context"]["industryDiscoveryFocus"]["topic"], "전력 인프라")
        self.assertEqual(history["context"]["latestAssistantMessageId"], second[1]["id"])
        self.assertIsNotNone(restored_results.get_for_session("result-second", owner))
        self.assertIsNone(restored_results.get_for_session("result-second", "browser-b"))
        self.assertIsNone(restored_conversations.restore_conversation_for_session(
            conversation_id, "browser-b", restored_results,
        ))

    async def test_failure_after_message_inserts_rolls_back_the_entire_turn(self):
        database = self.use_database()
        conversations = SqlAlchemyConversationRepository()
        results = SqlAlchemyAnalysisResultRepository()
        owner = "browser-a"
        conversation = await conversations.get_or_create_conversation(session_id=owner)
        conversation_id = conversation["id"]
        next_context = {"themeId": "new-theme"}
        records = self.make_turn("질문", result_id="result-failure")

        with patch.object(SqlAlchemyAnalysisResultRepository, "_write_result", side_effect=ValueError("fail")):
            with self.assertLogs("db.repositories", level="WARNING"), self.assertRaises(TurnPersistenceError):
                await conversations.commit_turn(
                    conversation_id, messages=records, next_context=next_context,
                    title_candidate="실패한 질문", result={"resultId": "result-failure"},
                    session_id=owner, result_repo=results,
                )

        self.assertEqual(conversation["messages"], [])
        self.assertIsNone(conversation["context"]["themeId"])
        self.assertIsNone(results.get_for_session("result-failure", owner))
        with database.get_session() as session:
            self.assertEqual(session.scalars(select(MessageModel)).all(), [])
            self.assertEqual(session.scalars(select(AnalysisResultModel)).all(), [])
            self.assertIsNone(session.get(ConversationContextModel, conversation_id).current_theme_id)

        await conversations.commit_turn(
            conversation_id, messages=records, next_context=next_context,
            title_candidate="성공한 질문", result={"resultId": "result-failure"},
            session_id=owner, result_repo=results,
        )
        self.assertEqual(len(conversation["messages"]), 2)
        self.assertEqual(conversation["context"]["themeId"], "new-theme")
        self.assertIsNotNone(results.get_for_session("result-failure", owner))

    async def test_stale_repository_cannot_overwrite_newer_context(self):
        self.use_database()
        current = SqlAlchemyConversationRepository()
        stale = SqlAlchemyConversationRepository()
        owner = "browser-a"
        conversation_id = (await current.get_or_create_conversation(session_id=owner))["id"]
        await stale.get_or_create_conversation(conversation_id, session_id=owner)
        await current.commit_turn(
            conversation_id, messages=self.make_turn("최신 턴"), next_context={"themeId": "current"},
            title_candidate="최신", session_id=owner,
        )
        with self.assertRaises(TurnPersistenceError):
            await stale.commit_turn(
                conversation_id, messages=self.make_turn("오래된 턴"), next_context={"themeId": "stale"},
                title_candidate="오래된", session_id=owner,
            )
        refreshed = await stale.get_or_create_conversation(conversation_id, session_id=owner)
        self.assertEqual(refreshed["context"]["themeId"], "current")
        self.assertEqual([message["content"] for message in refreshed["messages"]],
                         ["최신 턴", "확인한 사항 · 최신 턴"])

    async def test_legacy_schema_reads_plain_messages_and_accepts_new_turns(self):
        database = self.use_database(with_payload=False)
        owner = "older-browser"
        conversations = SqlAlchemyConversationRepository()
        results = SqlAlchemyAnalysisResultRepository()
        conversation_id = (await conversations.get_or_create_conversation(session_id=owner))["id"]
        with database.get_session() as session:
            session.execute(insert(MessageModel.__table__).values(
                id="legacy-answer", conversation_id=conversation_id, role="assistant",
                content="예전 답변", sequence_no=1,
            ))
        await conversations.commit_turn(
            conversation_id, messages=self.make_turn("후속 질문"), next_context={"themeId": "followup"},
            title_candidate="구버전", session_id=owner, result_repo=results,
        )
        history = SqlAlchemyConversationRepository().restore_conversation_for_session(
            conversation_id, owner, SqlAlchemyAnalysisResultRepository(),
        )
        self.assertEqual(history["messages"][0]["content"], "예전 답변")
        self.assertNotIn("sources", history["messages"][0])
        self.assertEqual(history["messages"][-1]["content"], "확인한 사항 · 후속 질문")
        self.assertEqual(history["context"]["themeId"], "followup")
