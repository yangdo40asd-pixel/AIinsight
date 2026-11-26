"""
Top Header Navigation Component for NiceGUI.
Includes clickable Brand Logo (Home Reset), History Sidebar Trigger, and New Chat Reset Button.
"""
from __future__ import annotations
from typing import Callable, Optional
try:
    from nicegui import ui
except ImportError:
    ui = None  # type: ignore[assignment]


def render_header(
    on_open_docs: Optional[Callable[[], None]] = None,
    on_new_chat: Optional[Callable[[], None]] = None,
    *,
    on_go_home: Optional[Callable[[], None]] = None,
    on_toggle_history: Optional[Callable[[], None]] = None,
    on_open_report_inbox: Optional[Callable[[], None]] = None,
) -> None:
    home_handler = on_go_home or on_new_chat
    with ui.header().classes(
        "bg-white text-slate-900 border-b border-slate-200/80 px-2 sm:px-6 py-3 flex items-center justify-between shadow-none"
    ):
        with ui.button(on_click=home_handler).props("flat dense no-caps").classes(
            "items-center gap-2.5 px-2 py-1 rounded-xl hover:bg-slate-100/80 transition-colors cursor-pointer"
        ):
            ui.icon("bar_chart", size="26px").classes("text-[#14b8a6]")
            ui.label("테마주 인사이트").classes("text-base sm:text-lg font-extrabold text-slate-900 tracking-tight")

        with ui.row().classes("items-center gap-1 sm:gap-2 no-wrap"):
            if on_open_report_inbox is not None:
                ui.button("리포트", on_click=on_open_report_inbox).props("flat dense no-caps").classes(
                    "text-xs font-semibold text-teal-800 hover:bg-teal-50 px-2 sm:px-3 py-1.5 rounded-xl"
                )
            if on_toggle_history is not None:
                ui.button("기록", icon="history", on_click=on_toggle_history).props(
                    "flat dense no-caps"
                ).classes(
                    "text-xs font-semibold text-slate-600 hover:bg-slate-100 px-2 sm:px-3 py-1.5 rounded-xl"
                )
            elif on_open_docs is not None:
                ui.button("기술 문서", icon="menu_book", on_click=on_open_docs).props(
                    "flat dense no-caps"
                ).classes(
                    "text-xs font-semibold text-slate-600 hover:bg-slate-100 px-3 py-1.5 rounded-xl"
                )
            if on_new_chat is not None:
                ui.button("새 대화", icon="add_circle_outline", on_click=on_new_chat).props(
                    "outline dense no-caps"
                ).classes(
                    "text-xs font-semibold text-slate-700 bg-white hover:bg-slate-50 border-slate-200 px-2 sm:px-3.5 py-1.5 rounded-xl"
                )

