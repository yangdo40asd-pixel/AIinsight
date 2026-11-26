"""
In-App Technical Documentation Modal (`frontend/components/docs_modal.py`).
Shows the curated current service, setup and architecture documents.
"""
from __future__ import annotations
from typing import Any, Dict, List
try:
    from nicegui import ui
except ImportError:
    ui = None  # type: ignore[assignment]
from backend.services.documents.project_docs import get_project_docs, prepare_document_view


class DocsModalController:
    def __init__(self) -> None:
        self.docs: List[Dict[str, str]] = get_project_docs()
        self.selected_id: str = self.docs[0]["id"] if self.docs else ""
        self.dialog = ui.dialog().props("maximized")
        self.nav_col = None
        self.content_area = None

        with self.dialog, ui.card().classes("w-full h-full p-0 flex flex-col bg-slate-50"):
            with ui.row().classes(
                "w-full px-6 py-4 bg-slate-900 text-white items-center justify-between border-b border-slate-800"
            ):
                with ui.row().classes("items-center gap-3"):
                    ui.icon("description", size="22px").classes("text-teal-400")
                    ui.label("서비스 안내 및 기술 문서").classes("text-base font-bold")
                ui.button("닫기", icon="close", on_click=self.dialog.close).props("flat dense no-caps color=white")

            with ui.row().classes("w-full flex-1 overflow-hidden no-wrap"):
                self.nav_col = ui.column().classes(
                    "w-72 h-full bg-white border-r border-slate-200 p-4 gap-1.5 overflow-y-auto shrink-0"
                )
                self.content_area = ui.column().classes("flex-1 h-full overflow-y-auto p-8 bg-white")

    def open_modal(self) -> None:
        self.docs = get_project_docs()
        if self.docs and not self.selected_id:
            self.selected_id = self.docs[0]["id"]
        self._render_inside()
        self.dialog.open()

    def _select_doc(self, doc_id: str) -> None:
        self.selected_id = doc_id
        self._render_inside()

    def _render_inside(self) -> None:
        if not self.nav_col or not self.content_area:
            return
        self.nav_col.clear()
        self.content_area.clear()

        with self.nav_col:
            ui.label("문서 목록").classes("text-xs font-bold text-slate-400 uppercase px-2 mb-1")
            for d in self.docs:
                is_active = d["id"] == self.selected_id
                btn_classes = (
                    "w-full justify-start text-left px-3 py-2 rounded-lg text-xs font-bold bg-teal-50 text-[#008e96] border border-teal-200"
                    if is_active
                    else "w-full justify-start text-left px-3 py-2 rounded-lg text-xs font-medium text-slate-700 hover:bg-slate-100"
                )
                ui.button(
                    d["title"],
                    on_click=lambda _, did=d["id"]: self._select_doc(did),
                ).props("flat no-caps align=left").classes(btn_classes)

        active_doc = next((d for d in self.docs if d["id"] == self.selected_id), None)
        with self.content_area:
            if active_doc:
                with ui.row().classes("items-center justify-between w-full pb-4 mb-4 border-b border-slate-200"):
                    ui.label(active_doc["title"]).classes("text-xl font-bold text-slate-900")
                content, related = prepare_document_view(active_doc, self.docs)
                ui.markdown(content).classes("w-full max-w-4xl text-sm text-slate-800 leading-relaxed")
                if related:
                    ui.label("관련 문서").classes("text-sm font-bold mt-5")
                    with ui.row().classes("gap-2 flex-wrap"):
                        for document in related:
                            ui.button(
                                document["title"],
                                on_click=lambda _, did=document["id"]: self._select_doc(did),
                            ).props("outline no-caps").classes("text-xs")
