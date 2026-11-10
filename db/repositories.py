"""
추상 Repository 인터페이스 및 인메모리(In-Memory) 폴백 구현체
- MariaDB(외부 DB 파트 `dbsrl` 브랜치) 연결 전후에 관계없이 동일한 인터페이스로 동작합니다.
"""

from __future__ import annotations
from copy import deepcopy
import time
from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any, Dict, List, Optional
from backend.services.conversation_history import format_kst_mmdd, now_kst_iso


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
    ) -> None:
        conv = self._conversations.get(conversation_id)
        if not conv:
            return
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

        return {
            "id": conv["id"],
            "sessionId": eff_session,
            "title": conv.get("title") or "새 대화",
            "context": deepcopy(conv.get("context") or {"themeId": None, "companyIds": [], "intent": "explore"}),
            "messages": deepcopy(conv.get("messages") or []),
            "resultsById": results_by_id,
            "createdAt": conv.get("createdAt"),
            "updatedAt": conv.get("updatedAt"),
        }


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


conversation_repo = InMemoryConversationRepository()
analysis_result_repo = InMemoryAnalysisResultRepository()
finance_repo = InMemoryFinanceRepository()
