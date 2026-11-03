"""
추상 Repository 인터페이스 및 인메모리(In-Memory) 폴백 구현체
- MariaDB(외부 DB 파트 `dbsrl` 브랜치) 연결 전후에 관계없이 동일한 인터페이스로 동작합니다.
"""

from __future__ import annotations
import time
from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any, Dict, List, Optional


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

    def get_context(self, conversation_id: str) -> Dict[str, Any]:
        return self._contexts.get(
            conversation_id,
            {
                "conversation_id": conversation_id,
                "current_theme_id": None,
                "current_company_id": None,
                "compare_company_ids": [],
            },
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
            "updated_at": datetime.now().isoformat(),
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
        return list(self._messages.get(conversation_id, []))

    # Async Orchestrator Compatibility Methods
    async def get_or_create_conversation(self, conversation_id: Optional[str] = None) -> Dict[str, Any]:
        cid = conversation_id or f"conv-{int(time.time() * 1000)}"
        if cid not in self._conversations:
            self._conversations[cid] = {
                "id": cid,
                "context": {"themeId": None, "companyIds": [], "intent": "explore"},
                "messages": [],
                "createdAt": datetime.now().isoformat(),
            }
        return self._conversations[cid]

    async def update_context(self, conversation_id: str, next_context: Dict[str, Any]) -> None:
        conv = await self.get_or_create_conversation(conversation_id)
        conv["context"].update(next_context)
        comp_ids = conv["context"].get("companyIds") or []
        self.save_context(
            conversation_id=conversation_id,
            current_theme_id=conv["context"].get("themeId"),
            current_company_id=comp_ids[0] if comp_ids else None,
            compare_company_ids=comp_ids,
        )

    async def append_message(self, conversation_id: str, message: Dict[str, Any]) -> None:
        conv = await self.get_or_create_conversation(conversation_id)
        conv["messages"].append(message)
        self.save_message(
            msg_id=message.get("id", f"msg-{int(time.time() * 1000)}"),
            conversation_id=conversation_id,
            role=message.get("role", "assistant"),
            content=message.get("content", ""),
            result_id=message.get("resultId"),
        )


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

    def save(self, result: Dict[str, Any]) -> None:
        rid = result.get("resultId")
        if rid:
            self._results[rid] = result

    def get(self, result_id: str) -> Optional[Dict[str, Any]]:
        return self._results.get(result_id)

    def list_by_conversation(self, conversation_id: str) -> List[Dict[str, Any]]:
        return [
            r
            for r in self._results.values()
            if r.get("conversationId") == conversation_id
        ]

    # Async Orchestrator Compatibility Methods
    async def save_result(self, result: Dict[str, Any]) -> None:
        self.save(result)

    async def get_result(self, result_id: str) -> Optional[Dict[str, Any]]:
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


conversation_repo = InMemoryConversationRepository()
analysis_result_repo = InMemoryAnalysisResultRepository()
finance_repo = InMemoryFinanceRepository()
