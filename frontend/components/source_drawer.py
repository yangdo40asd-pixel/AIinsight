"""
Source Detail Verification Drawer Component (`frontend/components/source_drawer.py`).
Displays verified `citedFacts`, calculation `formula`, publisher, and external URL link.
"""
from __future__ import annotations
from typing import Any, Dict, Optional
try:
    from nicegui import ui
except ImportError:
    ui = None  # type: ignore[assignment]

from backend.services.finance.result_data import source_http_url, source_type_label


class SourceDrawerController:
    def __init__(self) -> None:
        self.dialog = ui.dialog().props("position=right full-height")
        self.container = None
        with self.dialog, ui.card().classes("w-[420px] max-w-full h-full p-0 flex flex-col bg-white shadow-2xl"):
            with ui.row().classes("w-full px-5 py-4 border-b border-slate-200 items-center justify-between bg-slate-900 text-white"):
                with ui.row().classes("items-center gap-2"):
                    ui.icon("verified", size="20px").classes("text-teal-400")
                    ui.label("근거 데이터 및 산출식 검증").classes("text-sm font-bold")
                ui.button(icon="close", on_click=self.dialog.close).props('flat round dense color=white aria-label="출처 상세 닫기"')
            self.container = ui.column().classes("w-full flex-1 overflow-y-auto p-5 gap-4")

    def open_source(self, source: Optional[Dict[str, Any]]) -> None:
        if not source or not self.container:
            return
        self.container.clear()
        with self.container:
            ui.label(source_type_label(source.get("type"))).classes(
                "text-[11px] font-bold px-2.5 py-1 rounded bg-teal-50 text-[#008e96] border border-teal-200 self-start"
            )
            ui.label(source.get("title", "-")).classes("text-base font-bold text-slate-900 leading-snug")

            with ui.row().classes("text-xs text-slate-500 gap-3"):
                if publisher := source.get("publisher"):
                    ui.label(f"발행기관: {publisher}")
                if source.get("date") not in (None, "", "-"):
                    ui.label(f"기준일: {source['date']}")

            excerpts = source.get("excerpts")
            if isinstance(excerpts, list) and len(excerpts) >= 2:
                for idx, entry in enumerate(excerpts, 1):
                    if not isinstance(entry, dict) or not entry.get("text"):
                        continue
                    heading = f"핵심 발췌 {idx}" + (f" · {entry['label']}" if entry.get("label") else "")
                    with ui.card().classes("w-full bg-slate-50 border border-slate-200 p-3.5 rounded-xl shadow-none"):
                        ui.label(heading).classes("text-xs font-bold text-slate-700 mb-1")
                        ui.label(str(entry["text"])).classes("text-xs text-slate-600 leading-relaxed whitespace-pre-line")
            elif source.get("snippet"):
                with ui.card().classes("w-full bg-slate-50 border border-slate-200 p-3.5 rounded-xl shadow-none"):
                    ui.label("핵심 발췌 (요약본)").classes("text-xs font-bold text-slate-700 mb-1")
                    ui.label(source["snippet"]).classes("text-xs text-slate-600 leading-relaxed whitespace-pre-line")

            cited_facts = source.get("citedFacts") or []
            if cited_facts:
                ui.label("인용된 핵심 팩트 수치 (Cited Facts)").classes("text-xs font-bold text-slate-800 mt-2")
                with ui.column().classes("w-full gap-2"):
                    for fact in cited_facts:
                        with ui.row().classes(
                            "w-full justify-between items-center p-2.5 rounded-lg bg-white border border-slate-200"
                        ):
                            ui.label(fact.get("label", "-")).classes("text-xs text-slate-500 font-medium")
                            ui.label(fact.get("value", "-")).classes("text-xs font-bold text-slate-900")

            if source.get("formula"):
                with ui.card().classes("w-full bg-teal-50/60 border border-teal-200 p-3.5 rounded-xl shadow-none mt-2"):
                    ui.label("지표 산출 공식 (Calculation Formula)").classes("text-xs font-bold text-[#008e96] mb-1")
                    ui.label(source["formula"]).classes("text-xs text-slate-700 font-mono leading-relaxed")

            if url := source_http_url(source.get("url")):
                ui.link(
                    "원문 출처 페이지 열기 ↗",
                    url,
                    new_tab=True,
                ).classes(
                    "mt-3 w-full text-center py-2.5 rounded-xl bg-[#008e96] text-white text-xs font-bold no-underline hover:bg-[#00747b]"
                )

        self.dialog.open()
