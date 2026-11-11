"""
추상 Repository 인터페이스 및 SQLAlchemy/인메모리 폴백 구현체
- MariaDB 또는 로컬 SQLite 저장소 연결 전후에 동일한 인터페이스로 동작합니다.
"""

from __future__ import annotations
from copy import deepcopy
from datetime import datetime, timezone
import logging
import time
from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional
from backend.services.conversation_history import format_kst_mmdd, now_kst_iso

logger = logging.getLogger(__name__)

_MESSAGE_PRESENTATION_FIELDS = (
    "intent", "question", "originalQuestion", "effectiveQuestion",
    "canvasAvailable", "openCanvasByDefault", "preferredCanvasTab",
    "answerSections", "attachments", "suggestions", "sources",
)


def _message_presentation_payload(message: Dict[str, Any]) -> Dict[str, Any]:
    """Keep rich UI metadata while leaving large result snapshots in analysis_results."""
    result_id = message.get("resultId")
    # Canvas-backed answers already persist their data and answer sections with resultId.
    # Keep only turn-specific UI state that is absent from that snapshot.
    fields = ("canvasAvailable", "suggestions", "attachments") if result_id else _MESSAGE_PRESENTATION_FIELDS
    payload = {key: deepcopy(message[key]) for key in fields if key in message}
    attachments = payload.get("attachments")
    if isinstance(attachments, list):
        payload["attachments"] = [
            {key: value for key, value in attachment.items() if key not in ("text", "content", "contentBytes")}
            for attachment in attachments
            if isinstance(attachment, dict)
        ]
    return payload


class IConversationRepository(ABC):
    @abstractmethod
    def get_context(self, conversation_id: str) -> Dict[str, Any]:
        pass

    @abstractmethod
    def save_context(
        self,
        conversation_id: str,
        current_theme_id: Optional[str],
        current_company_id: Optional[str],
        compare_company_ids: List[str],
    ) -> None:
        pass

    @abstractmethod
    def save_message(
        self,
        msg_id: str,
        conversation_id: str,
        role: str,
        content: str,
        headline: Optional[str] = None,
        result_id: Optional[str] = None,
    ) -> None:
        pass

    @abstractmethod
    def get_messages(self, conversation_id: str) -> List[Dict[str, Any]]:
        pass


class InMemoryConversationRepository(IConversationRepository):
    def __init__(self) -> None:
        self._conversations: Dict[str, Dict[str, Any]] = {}
        self._contexts: Dict[str, Dict[str, Any]] = {}
        self._messages: Dict[str, List[Dict[str, Any]]] = {}
        self._active_locks: set[str] = set()
        self._store = self._conversations
        self._busy_locks = self._active_locks

    def try_acquire_conversation_lock(self, conversation_id: str) -> bool:
        if conversation_id in self._active_locks:
            return False
        self._active_locks.add(conversation_id)
        return True

    def release_conversation_lock(self, conversation_id: str) -> None:
        self._active_locks.discard(conversation_id)

    def is_conversation_busy(self, conversation_id: Optional[str]) -> bool:
        return bool(conversation_id and conversation_id in self._active_locks)

    def get_context(self, conversation_id: str) -> Dict[str, Any]:
        return deepcopy(
            self._contexts.get(
                conversation_id,
                {
                    "conversation_id": conversation_id,
                    "current_theme_id": None,
                    "current_company_id": None,
                    "compare_company_ids": [],
                },
            )
        )

    def save_context(
        self,
        conversation_id: str,
        current_theme_id: Optional[str],
        current_company_id: Optional[str],
        compare_company_ids: List[str],
    ) -> None:
        self._contexts[conversation_id] = {
            "conversation_id": conversation_id,
            "current_theme_id": current_theme_id,
            "current_company_id": current_company_id,
            "compare_company_ids": list(compare_company_ids),
            "updated_at": now_kst_iso(),
        }

    def save_message(
        self,
        msg_id: str,
        conversation_id: str,
        role: str,
        content: str,
        headline: Optional[str] = None,
        result_id: Optional[str] = None,
    ) -> None:
        bucket = self._messages.setdefault(conversation_id, [])
        bucket.append(
            {
                "id": msg_id,
                "conversationId": conversation_id,
                "role": role,
                "headline": headline,
                "content": content,
                "resultId": result_id,
                "timestamp": datetime.now().strftime("%H:%M"),
            }
        )

    def get_messages(self, conversation_id: str) -> List[Dict[str, Any]]:
        return deepcopy(list(self._messages.get(conversation_id, [])))

    # Async Orchestrator Compatibility Methods
    async def get_or_create_conversation(
        self,
        conversation_id: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        eff_session = (session_id or "default-session").strip() or "default-session"
        if conversation_id:
            existing = self._conversations.get(conversation_id)
            if existing is None:
                raise UnknownConversationError("요청한 대화를 찾을 수 없습니다.")
            owner = existing.get("sessionId") or "default-session"
            if session_id is not None and owner != eff_session:
                raise PermissionError("다른 세션의 대화에는 접근할 수 없습니다.")
            return existing

        cid = f"conv-{int(time.time() * 1000)}-{len(self._conversations) + 1}"
        now_iso = now_kst_iso()
        self._conversations[cid] = {
            "id": cid,
            "sessionId": eff_session,
            "title": None,
            "context": {"themeId": None, "companyIds": [], "intent": "explore"},
            "messages": [],
            "createdAt": now_iso,
            "updatedAt": now_iso,
        }
        return self._conversations[cid]

    async def update_context(
        self,
        conversation_id: str,
        next_context: Dict[str, Any],
        session_id: Optional[str] = None,
    ) -> None:
        conv = await self.get_or_create_conversation(conversation_id, session_id=session_id)
        conv["context"].update(deepcopy(next_context))
        conv["updatedAt"] = now_kst_iso()
        comp_ids = conv["context"].get("companyIds") or []
        self.save_context(
            conversation_id=conversation_id,
            current_theme_id=conv["context"].get("themeId"),
            current_company_id=comp_ids[0] if comp_ids else None,
            compare_company_ids=comp_ids,
        )

    async def append_message(
        self,
        conversation_id: str,
        message: Dict[str, Any],
        session_id: Optional[str] = None,
    ) -> None:
        conv = await self.get_or_create_conversation(conversation_id, session_id=session_id)
        stored_msg = deepcopy(message)
        # Never persist raw attachment text in stored conversation messages
        if isinstance(stored_msg.get("attachments"), list):
            stored_msg["attachments"] = [
                {k: v for k, v in att.items() if k not in ("text", "content", "contentBytes")}
                for att in stored_msg["attachments"]
                if isinstance(att, dict)
            ]
        conv["messages"].append(stored_msg)
        conv["updatedAt"] = now_kst_iso()
        self.save_message(
            msg_id=stored_msg.get("id", f"msg-{int(time.time() * 1000)}"),
            conversation_id=conversation_id,
            role=stored_msg.get("role", "assistant"),
            content=stored_msg.get("content", ""),
            result_id=stored_msg.get("resultId"),
        )

    async def finalize_turn_metadata(
        self,
        conversation_id: str,
        title_candidate: str,
        updated_at: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> None:
        conv = self._conversations.get(conversation_id)
        if not conv:
            return
        if session_id is not None:
            owner = (session_id or "default-session").strip() or "default-session"
            if (conv.get("sessionId") or "default-session") != owner:
                raise PermissionError("다른 세션의 대화에는 접근할 수 없습니다.")
        if not conv.get("title") and title_candidate:
            conv["title"] = title_candidate
        conv["updatedAt"] = updated_at or now_kst_iso()

    def list_conversations_for_session(self, session_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Returns non-empty conversations belonging to `session_id` sorted by `updatedAt` descending."""
        eff_session = (session_id or "default-session").strip() or "default-session"
        items: List[Dict[str, Any]] = []
        for conv in self._conversations.values():
            if (conv.get("sessionId") or "default-session") != eff_session:
                continue
            msgs = conv.get("messages") or []
            if not msgs:
                continue
            title = str(conv.get("title") or "").strip()
            if not title:
                first_user = next((m for m in msgs if m.get("role") == "user"), None)
                title = str((first_user or {}).get("content") or "새 대화").strip()[:12]
            updated_at = str(conv.get("updatedAt") or conv.get("createdAt") or now_kst_iso())
            date_label = format_kst_mmdd(updated_at)
            items.append({
                "id": conv["id"],
                "sessionId": eff_session,
                "title": title,
                "dateLabel": date_label,
                "displayLabel": f"{title} {date_label}",
                "updatedAt": updated_at,
                "createdAt": conv.get("createdAt"),
                "messageCount": len(msgs),
                "isBusy": self.is_conversation_busy(conv["id"]),
            })
        items.sort(key=lambda x: str(x.get("updatedAt") or ""), reverse=True)
        return items

    def restore_conversation_for_session(
        self,
        conversation_id: str,
        session_id: Optional[str] = None,
        result_repo: Optional["InMemoryAnalysisResultRepository"] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Restores a conversation's messages, context, and results for `session_id` using deep copies.
        Never creates a new conversation if `conversation_id` does not exist or belongs to another session.
        """
        if not conversation_id or conversation_id not in self._conversations:
            return None
        conv = self._conversations[conversation_id]
        eff_session = (session_id or "default-session").strip() or "default-session"
        if (conv.get("sessionId") or "default-session") != eff_session:
            return None
        if not (conv.get("messages") or []):
            return None

        r_repo = result_repo or analysis_result_repo
        results_by_id: Dict[str, Dict[str, Any]] = {}
        for res in r_repo.list_by_conversation(conversation_id, session_id=eff_session):
            rid = res.get("resultId")
            if rid:
                results_by_id[rid] = deepcopy(res)

        restored_messages = []
        for raw_message in conv.get("messages") or []:
            message = deepcopy(raw_message)
            result_id = message.get("resultId")
            result = results_by_id.get(result_id) if result_id else None
            if result:
                # Older persisted rows contain only content/resultId. Reattach the
                # immutable result snapshot so the normal rich card and canvas render.
                for key, value in result.items():
                    message.setdefault(key, deepcopy(value))
                message["canvasAvailable"] = bool(result.get("companies"))
            restored_messages.append(message)

        return {
            "id": conv["id"],
            "sessionId": eff_session,
            "title": conv.get("title") or "새 대화",
            "context": deepcopy(conv.get("context") or {"themeId": None, "companyIds": [], "intent": "explore"}),
            "messages": restored_messages,
            "resultsById": results_by_id,
            "createdAt": conv.get("createdAt"),
            "updatedAt": conv.get("updatedAt"),
        }


class SqlAlchemyConversationRepository(InMemoryConversationRepository):
    """Persist conversation history to the configured database backend."""

    def __init__(self) -> None:
        super().__init__()
        self._hydrated_sessions: set[str] = set()

    @staticmethod
    def _database():
        from db.session import db_session_manager
        return db_session_manager

    def _hydrate_session(self, session_id: str) -> None:
        if session_id in self._hydrated_sessions:
            return
        manager = self._database()
        if not manager.connected and not manager.initialize():
            return

        try:
            from db.models import (
                ConversationContextModel,
                ConversationModel,
                MessageModel,
                MessagePresentationModel,
            )

            with manager.get_session() as session:
                rows = (
                    session.query(ConversationModel)
                    .filter_by(session_id=session_id)
                    .order_by(ConversationModel.updated_at.asc())
                    .all()
                )
                for row in rows:
                    db_message_rows = (
                        session.query(MessageModel)
                        .filter_by(conversation_id=row.id)
                        .order_by(MessageModel.sequence_no.asc(), MessageModel.created_at.asc())
                        .all()
                    )
                    message_ids = [item.id for item in db_message_rows]
                    presentation_rows = (
                        session.query(MessagePresentationModel)
                        .filter(MessagePresentationModel.message_id.in_(message_ids))
                        .all()
                        if message_ids else []
                    )
                    presentations = {
                        item.message_id: item.payload
                        for item in presentation_rows
                        if isinstance(item.payload, dict)
                    }
                    context_row = session.query(ConversationContextModel).filter_by(
                        conversation_id=row.id
                    ).first()
                    context = {"themeId": None, "companyIds": [], "intent": "explore"}
                    if context_row is not None:
                        context["themeId"] = context_row.current_theme_id
                        saved_context = context_row.compare_company_ids
                        if isinstance(saved_context, dict):
                            context.update(saved_context)
                        elif isinstance(saved_context, list):
                            context["companyIds"] = list(saved_context)

                    self._conversations[row.id] = {
                        "id": row.id,
                        "sessionId": session_id,
                        "title": row.title,
                        "context": context,
                        "messages": [
                            {
                                "id": item.id,
                                "conversationId": item.conversation_id,
                                "role": item.role,
                                "headline": item.headline,
                                "content": item.content,
                                "resultId": item.result_id,
                                "timestamp": item.created_at.strftime("%H:%M") if item.created_at else "",
                                **presentations.get(item.id, {}),
                            }
                            for item in db_message_rows
                        ],
                        "createdAt": row.created_at.isoformat() if row.created_at else now_kst_iso(),
                        "updatedAt": row.updated_at.isoformat() if row.updated_at else now_kst_iso(),
                    }
            self._hydrated_sessions.add(session_id)
        except Exception:
            logger.warning("Could not restore conversation history from the database.", exc_info=True)

    async def get_or_create_conversation(
        self,
        conversation_id: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        owner = (session_id or "default-session").strip() or "default-session"
        self._hydrate_session(owner)
        conversation = await super().get_or_create_conversation(conversation_id, session_id=owner)
        manager = self._database()
        if conversation_id is not None or not manager.connected:
            return conversation

        try:
            from db.models import ConversationContextModel, ConversationModel

            now = datetime.now(timezone.utc)
            with manager.get_session() as session:
                if session.query(ConversationModel).filter_by(id=conversation["id"]).first() is None:
                    session.add(ConversationModel(
                        id=conversation["id"], session_id=owner,
                        created_at=now, updated_at=now,
                    ))
                    session.add(ConversationContextModel(
                        conversation_id=conversation["id"],
                        current_theme_id=None,
                        current_company_id=None,
                        compare_company_ids=conversation["context"],
                        updated_at=now,
                    ))
        except Exception:
            logger.warning("Could not save a new conversation to the database.", exc_info=True)
        return conversation

    async def update_context(
        self,
        conversation_id: str,
        next_context: Dict[str, Any],
        session_id: Optional[str] = None,
    ) -> None:
        await super().update_context(conversation_id, next_context, session_id=session_id)
        conversation = self._conversations.get(conversation_id)
        manager = self._database()
        if conversation is None or not manager.connected:
            return
        try:
            from db.models import ConversationContextModel, ConversationModel

            context = conversation["context"]
            company_ids = context.get("companyIds") or []
            now = datetime.now(timezone.utc)
            with manager.get_session() as session:
                saved = session.query(ConversationContextModel).filter_by(
                    conversation_id=conversation_id
                ).first()
                if saved is None:
                    saved = ConversationContextModel(conversation_id=conversation_id)
                    session.add(saved)
                saved.current_theme_id = context.get("themeId")
                saved.current_company_id = company_ids[0] if company_ids else None
                saved.compare_company_ids = context
                saved.updated_at = now
                row = session.query(ConversationModel).filter_by(id=conversation_id).first()
                if row is not None:
                    row.updated_at = now
        except Exception:
            logger.warning("Could not save conversation context to the database.", exc_info=True)

    async def append_message(
        self,
        conversation_id: str,
        message: Dict[str, Any],
        session_id: Optional[str] = None,
    ) -> None:
        message = deepcopy(message)
        message.setdefault("id", f"msg-{time.time_ns()}")
        await super().append_message(conversation_id, message, session_id=session_id)
        conversation = self._conversations.get(conversation_id)
        manager = self._database()
        if conversation is None or not manager.connected:
            return
        stored = conversation["messages"][-1]
        try:
            from db.models import ConversationModel, MessageModel, MessagePresentationModel

            now = datetime.now(timezone.utc)
            with manager.get_session() as session:
                message_row = session.query(MessageModel).filter_by(id=stored["id"]).first()
                if message_row is None:
                    sequence = session.query(MessageModel).filter_by(
                        conversation_id=conversation_id
                    ).count() + 1
                    message_row = MessageModel(
                        id=stored["id"],
                        conversation_id=conversation_id,
                        role=stored.get("role", "assistant"),
                        headline=stored.get("headline"),
                        content=stored.get("content", ""),
                        result_id=stored.get("resultId"),
                        sequence_no=sequence,
                        created_at=now,
                    )
                    session.add(message_row)
                presentation = _message_presentation_payload(stored)
                if presentation:
                    presentation_row = session.query(MessagePresentationModel).filter_by(
                        message_id=stored["id"]
                    ).first()
                    if presentation_row is None:
                        session.add(MessagePresentationModel(
                            message_id=stored["id"], payload=presentation,
                        ))
                    else:
                        presentation_row.payload = presentation
                row = session.query(ConversationModel).filter_by(id=conversation_id).first()
                if row is not None:
                    row.updated_at = now
        except Exception:
            logger.warning("Could not save conversation message to the database.", exc_info=True)

    async def finalize_turn_metadata(
        self,
        conversation_id: str,
        title_candidate: str,
        updated_at: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> None:
        await super().finalize_turn_metadata(
            conversation_id, title_candidate, updated_at, session_id=session_id
        )
        manager = self._database()
        if not manager.connected:
            return
        try:
            from db.models import ConversationModel

            with manager.get_session() as session:
                row = session.query(ConversationModel).filter_by(id=conversation_id).first()
                if row is not None:
                    if not row.title and title_candidate:
                        row.title = title_candidate
                    row.updated_at = datetime.now(timezone.utc)
        except Exception:
            logger.warning("Could not save conversation title to the database.", exc_info=True)

    def list_conversations_for_session(self, session_id: Optional[str] = None) -> List[Dict[str, Any]]:
        owner = (session_id or "default-session").strip() or "default-session"
        self._hydrate_session(owner)
        return super().list_conversations_for_session(owner)

    def restore_conversation_for_session(
        self,
        conversation_id: str,
        session_id: Optional[str] = None,
        result_repo: Optional[Any] = None,
    ) -> Optional[Dict[str, Any]]:
        owner = (session_id or "default-session").strip() or "default-session"
        self._hydrate_session(owner)
        return super().restore_conversation_for_session(conversation_id, owner, result_repo)


class IAnalysisResultRepository(ABC):
    @abstractmethod
    def save(self, result: Dict[str, Any]) -> None:
        pass

    @abstractmethod
    def get(self, result_id: str) -> Optional[Dict[str, Any]]:
        pass

    @abstractmethod
    def list_by_conversation(self, conversation_id: str) -> List[Dict[str, Any]]:
        pass


class InMemoryAnalysisResultRepository(IAnalysisResultRepository):
    def __init__(self) -> None:
        self._results: Dict[str, Dict[str, Any]] = {}
        self._store = self._results

    def save(self, result: Dict[str, Any]) -> None:
        rid = result.get("resultId")
        if rid:
            stored = deepcopy(result)
            stored.setdefault("sessionId", "default-session")
            if isinstance(stored.get("attachments"), list):
                stored["attachments"] = [
                    {k: v for k, v in att.items() if k not in ("text", "content", "contentBytes")}
                    for att in stored["attachments"]
                    if isinstance(att, dict)
                ]
            self._results[rid] = stored

    def get(self, result_id: str) -> Optional[Dict[str, Any]]:
        res = self._results.get(result_id)
        return deepcopy(res) if res else None

    def get_for_session(self, result_id: str, session_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        res = self._results.get(result_id)
        if not res:
            return None
        if session_id is not None:
            eff_session = session_id.strip() or "default-session"
            owner = res.get("sessionId") or "default-session"
            if owner != eff_session:
                return None
        return deepcopy(res)

    def list_by_conversation(
        self,
        conversation_id: str,
        session_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        eff_session = (session_id or "default-session").strip() if session_id is not None else None
        out = []
        for r in self._results.values():
            if r.get("conversationId") != conversation_id:
                continue
            if eff_session is not None and (r.get("sessionId") or "default-session") != eff_session:
                continue
            out.append(deepcopy(r))
        return out

    # Async Orchestrator Compatibility Methods
    async def save_result(self, result: Dict[str, Any]) -> None:
        self.save(result)

    async def get_result(
        self,
        result_id: str,
        session_id: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        if session_id is not None:
            return self.get_for_session(result_id, session_id=session_id)
        return self.get(result_id)


class SqlAlchemyAnalysisResultRepository(InMemoryAnalysisResultRepository):
    """Persist analysis payloads so restored conversations keep their result cards."""

    @staticmethod
    def _database():
        from db.session import db_session_manager
        return db_session_manager

    def save(self, result: Dict[str, Any]) -> None:
        super().save(result)
        result_id = result.get("resultId")
        manager = self._database()
        if not result_id or not manager.connected:
            return
        stored = self._results.get(result_id)
        if stored is None:
            return
        try:
            from db.models import AnalysisResultModel

            values = {
                "conversation_id": stored.get("conversationId", ""),
                "target_theme_id": stored.get("themeId"),
                "target_company_id": (stored.get("companyIds") or [None])[0],
                "mode": stored.get("mode", "mock"),
                "summary_headline": stored.get("summaryHeadline"),
                "raw_payload": stored,
            }
            with manager.get_session() as session:
                row = session.query(AnalysisResultModel).filter_by(id=result_id).first()
                if row is None:
                    session.add(AnalysisResultModel(id=result_id, **values))
                else:
                    for name, value in values.items():
                        setattr(row, name, value)
        except Exception:
            logger.warning("Could not save analysis result to the database.", exc_info=True)

    def get(self, result_id: str) -> Optional[Dict[str, Any]]:
        manager = self._database()
        if manager.connected:
            try:
                from db.models import AnalysisResultModel

                with manager.get_session() as session:
                    row = session.query(AnalysisResultModel).filter_by(id=result_id).first()
                    if row is not None and row.raw_payload:
                        return deepcopy(row.raw_payload)
            except Exception:
                logger.warning("Could not read analysis result from the database.", exc_info=True)
        return super().get(result_id)

    def get_for_session(self, result_id: str, session_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Read a persisted result after restart, while preserving per-session ownership."""
        result = self.get(result_id)
        if not result:
            return None
        if session_id is not None:
            owner = (result.get("sessionId") or "default-session").strip() or "default-session"
            expected = (session_id or "default-session").strip() or "default-session"
            if owner != expected:
                return None
        return result

    def list_by_conversation(
        self,
        conversation_id: str,
        session_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        manager = self._database()
        if manager.connected:
            try:
                from db.models import AnalysisResultModel

                with manager.get_session() as session:
                    rows = session.query(AnalysisResultModel).filter_by(
                        conversation_id=conversation_id
                    ).all()
                    if rows:
                        owner = (session_id or "default-session").strip() if session_id is not None else None
                        return [
                            deepcopy(row.raw_payload)
                            for row in rows
                            if row.raw_payload
                            and (owner is None or row.raw_payload.get("sessionId", "default-session") == owner)
                        ]
            except Exception:
                logger.warning("Could not list analysis results from the database.", exc_info=True)
        return super().list_by_conversation(conversation_id, session_id=session_id)


class InMemoryFinanceRepository:
    """테마, 기업, 재무 팩트, 뉴스 및 출처 조회용 저장소 인터페이스"""

    def get_themes(self) -> List[Dict[str, Any]]:
        from backend.adapters.catalog import THEMES
        return THEMES

    def get_companies(self) -> Dict[str, Dict[str, Any]]:
        from backend.adapters.catalog import COMPANIES
        return COMPANIES if isinstance(COMPANIES, dict) else {c["id"]: c for c in COMPANIES}

    def get_company(self, company_id: str) -> Optional[Dict[str, Any]]:
        return self.get_companies().get(company_id)


class UnknownConversationError(LookupError):
    """A caller named a conversation id that is not in memory. Do not create it."""


conversation_repo = SqlAlchemyConversationRepository()
analysis_result_repo = SqlAlchemyAnalysisResultRepository()
finance_repo = InMemoryFinanceRepository()
