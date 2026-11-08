"""
Top Header Navigation Component for NiceGUI.
Includes Brand Title, Live KRX/DART Badge, Technical Docs Modal Trigger, and New Chat Reset Button.
"""
from __future__ import annotations
from typing import Callable
try:
    from nicegui import ui
except ImportError:
    ui = None  # type: ignore[assignment]


def render_header(on_open_docs: Callable[[], None], on_new_chat: Callable[[], None]) -> None:
    with ui.header().classes(
        "bg-white text-slate-900 border-b border-slate-200/80 px-6 py-3 flex items-center justify-between shadow-none"
    ):
        with ui.row().classes("items-center gap-2.5"):
            ui.icon("bar_chart", size="26px").classes("text-[#14b8a6]")
            ui.label("테마주 인사이트").classes("text-base sm:text-lg font-extrabold text-slate-900 tracking-tight")

        with ui.row().classes("items-center gap-2"):
            ui.button("기술 문서", icon="menu_book", on_click=on_open_docs).props(
                "flat dense no-caps"
            ).classes(
                "text-xs font-semibold text-slate-600 hover:bg-slate-100 px-3 py-1.5 rounded-xl"
            )
            ui.button("새 대화", icon="add_circle_outline", on_click=on_new_chat).props(
                "outline dense no-caps"
            ).classes(
                "text-xs font-semibold text-slate-700 bg-white hover:bg-slate-50 border-slate-200 px-3.5 py-1.5 rounded-xl"
            )
