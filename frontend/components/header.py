"""
Top Header Navigation Component for NiceGUI.
Includes Brand Title, Live KRX/DART Badge, Technical Docs Modal Trigger, and New Chat Reset Button.
"""
from __future__ import annotations
from typing import Callable
from nicegui import ui


def render_header(on_open_docs: Callable[[], None], on_new_chat: Callable[[], None]) -> None:
    with ui.header().classes(
        "bg-white text-slate-900 border-b border-slate-200 px-6 py-3 flex items-center justify-between shadow-none"
    ):
        with ui.row().classes("items-center gap-3"):
            with ui.element("div").classes(
                "w-9 h-9 rounded-xl bg-[#008e96] flex items-center justify-center text-white font-bold text-lg shadow-sm"
            ):
                ui.label("AI")
            with ui.column().classes("gap-0"):
                with ui.row().classes("items-center gap-2"):
                    ui.label("테마주 인사이트 리서치").classes("text-base font-bold text-slate-900 tracking-tight")
                    ui.label("Python · NiceGUI · FastAPI").classes(
                        "text-[11px] font-semibold px-2 py-0.5 rounded-md bg-teal-50 text-[#008e96] border border-teal-200"
                    )
                ui.label("실시간 거래소 시세 · K-IFRS 재무 · 공시/뉴스 근거 기반 금융 대화형 AI").classes(
                    "text-xs text-slate-500"
                )

        with ui.row().classes("items-center gap-2"):
            ui.button("기술 문서", icon="menu_book", on_click=on_open_docs).props(
                "flat dense no-caps"
            ).classes(
                "text-xs font-semibold text-slate-700 bg-slate-100 hover:bg-slate-200 px-3 py-1.5 rounded-lg"
            )
            ui.button("+ 새 대화", on_click=on_new_chat).props(
                "unelevated dense no-caps"
            ).classes(
                "text-xs font-semibold text-white bg-[#008e96] hover:bg-[#00747b] px-3.5 py-1.5 rounded-lg"
            )
