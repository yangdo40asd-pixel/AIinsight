"""
Left Conversation History Sidebar Drawer Component (`frontend/components/history_drawer.py`).
- Closed by default (`P08-08`).
- Lists current session's conversations (`conversation_repo.list_conversations_for_session(session_id)`)
  in latest-first order with `{title}` and `{MM.DD}` (`P08-09`, `P08-21`).
- Blocks conversation switching with a wait notice while an answer is currently generating (`P08-19`).
- Displays in-memory session storage notice (`P08-11`).
- Places the "기술 문서 보기" button at the bottom of the drawer (`P08-08`).
"""
from __future__ import annotations
from typing import Any, Callable, Dict, List, Optional
try:
    from nicegui import ui
except ImportError:
    ui = None  # type: ignore[assignment]

from db.repositories import conversation_repo

IN_MEMORY_HISTORY_NOTICE = (
    "대화 기록은 이 브라우저에서만 이어지며, 새로고침 후에도 같은 목록을 볼 수 있습니다. "
    "서버 프로세스가 재시작되면 메모리에서 사라집니다."
)
HISTORY_DRAWER_WIDTH_PX = 288
EMPTY_HISTORY_MESSAGE = "저장된 대화가 없습니다."
LOADING_SWITCH_NOTICE = "이전 질문의 답변을 생성하고 있습니다. 완료된 후 대화를 전환해 주세요."


class HistoryDrawerController:
    def __init__(
        self,
        session_id: str,
        on_select_conversation: Callable[[str], bool],
        on_open_docs: Optional[Callable[[], None]] = None,
        is_loading: Optional[Callable[[], bool]] = None,
        get_active_conversation_id: Optional[Callable[[], Optional[str]]] = None,
        on_before_open: Optional[Callable[[], None]] = None,
    ) -> None:
        self.session_id = session_id
        self.on_select_conversation = on_select_conversation
        self.on_open_docs = on_open_docs
        self.is_loading = is_loading
        self.get_active_conversation_id = get_active_conversation_id
        self.on_before_open = on_before_open
        self.is_open: bool = False
        self.status_notice: str = ""
        self.drawer: Optional[Any] = None
        self.list_container: Optional[Any] = None
        self._init_ui()

    def _init_ui(self) -> None:
        if ui is None:
            return
        try:
            from nicegui import context
            if not context.slot_stack:
                return
        except Exception:
            return
        with ui.left_drawer(value=False, fixed=True, bordered=True).props(
            f"width={HISTORY_DRAWER_WIDTH_PX}"
        ).style(
            f"width: {HISTORY_DRAWER_WIDTH_PX}px; min-width: {HISTORY_DRAWER_WIDTH_PX}px; max-width: {HISTORY_DRAWER_WIDTH_PX}px"
        ).classes(
            "bg-white p-4 flex flex-col justify-between z-[2050]"
        ) as drawer:
            self.drawer = drawer
            with ui.column().classes("w-full flex-1 min-h-0 gap-3 overflow-hidden"):
                with ui.row().classes("w-full items-center justify-between pb-2 border-b border-slate-200"):
                    with ui.row().classes("items-center gap-2"):
                        ui.icon("history", size="18px").classes("text-[#008e96]")
                        ui.label("대화 기록").classes("text-sm font-extrabold text-slate-900")
                    ui.button(icon="close", on_click=self.close).props("flat round dense size=sm").classes(
                        "text-slate-400 hover:text-slate-700"
                    )
                ui.label(IN_MEMORY_HISTORY_NOTICE).classes(
                    "text-[11px] text-slate-500 bg-slate-50 border border-slate-200/80 rounded-lg px-2.5 py-2 leading-snug"
                )
                self.list_container = ui.column().classes(
                    "w-full flex-1 min-h-0 overflow-y-auto gap-1.5 pr-1"
                )

            with ui.column().classes("w-full pt-3 border-t border-slate-200 gap-1.5 shrink-0"):
                if self.on_open_docs is not None:
                    ui.button(
                        "기술 문서 보기",
                        icon="menu_book",
                        on_click=self._handle_open_docs,
                    ).props("flat dense no-caps").classes(
                        "w-full justify-start text-xs font-semibold text-slate-600 hover:bg-slate-100 px-3 py-2 rounded-xl"
                    )

    def get_items(self) -> List[Dict[str, Any]]:
        return conversation_repo.list_conversations_for_session(self.session_id)

    def open(self) -> None:
        if self.on_before_open is not None:
            self.on_before_open()
        self.is_open = True
        self.status_notice = ""
        self.refresh()
        if self.drawer is not None:
            self.drawer.show()

    def close(self) -> None:
        self.is_open = False
        self.status_notice = ""
        if self.drawer is not None:
            self.drawer.hide()

    def toggle(self) -> None:
        if self.is_open:
            self.close()
        else:
            self.open()

    def select_conversation(self, conv_id: str) -> bool:
        if self.is_loading and self.is_loading():
            self.status_notice = LOADING_SWITCH_NOTICE
            self.refresh()
            return False
        switched = bool(self.on_select_conversation(conv_id))
        if switched:
            self.status_notice = ""
            self.close()
        return switched

    def _handle_open_docs(self) -> None:
        self.close()
        if self.on_open_docs is not None:
            self.on_open_docs()

    def refresh(self) -> None:
        if ui is None or self.list_container is None:
            return
        self.list_container.clear()
        items = self.get_items()
        active_id = self.get_active_conversation_id() if self.get_active_conversation_id else None

        with self.list_container:
            if self.status_notice:
                ui.label(self.status_notice).classes(
                    "w-full text-[11px] font-semibold text-amber-800 bg-amber-50 border border-amber-200 rounded-lg px-2.5 py-1.5"
                )
            if not items:
                ui.label(EMPTY_HISTORY_MESSAGE).classes(
                    "text-xs text-slate-400 py-8 text-center w-full"
                )
                return
            for item in items:
                cid = item["id"]
                is_active = bool(active_id and cid == active_id)
                card_cls = (
                    "w-full px-3 py-2.5 rounded-xl border cursor-pointer shadow-none transition-all "
                    + (
                        "bg-teal-50/70 border-[#008e96] text-slate-900"
                        if is_active
                        else "bg-white border-slate-200/80 hover:border-teal-300 hover:bg-slate-50 text-slate-700"
                    )
                )
                with ui.card().classes(card_cls).on("click", lambda _, c_id=cid: self.select_conversation(c_id)):
                    with ui.row().classes("w-full items-center justify-between no-wrap gap-2"):
                        ui.label(str(item.get("title") or "새 대화")).classes(
                            "text-xs font-bold truncate flex-1"
                        )
                        ui.label(str(item.get("dateLabel") or "")).classes(
                            "text-[11px] font-mono text-slate-400 shrink-0"
                        )
