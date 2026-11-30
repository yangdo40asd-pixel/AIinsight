"""Register the NiceGUI conversation page and connect its per-browser controls."""
from __future__ import annotations

from nicegui import app as nicegui_app, ui

from backend.services.documents.attachment_service import ALLOWED_EXTENSIONS, read_upload_event_bytes, text_upload_limits
from backend.services.chat.browser_session import resolve_browser_session_id
from db.daily_reports import DailyReportStore
from db.session import db_manager
from frontend.components.canvas_panel import CanvasPanelController
from frontend.components.chat_view import ChatViewController, direct_file_input_click_js
from frontend.components.docs_modal import DocsModalController
from frontend.components.header import render_header
from frontend.components.history_drawer import HistoryDrawerController
from frontend.components.pipeline_trace_modal import PipelineTraceModalController
from frontend.components.report_inbox import ReportInbox
from frontend.components.source_drawer import SourceDrawerController
from frontend.styles import CUSTOM_CSS


def register_chat_page(report_store: DailyReportStore) -> None:
    @ui.page("/")
    def index_page() -> None:
        ui.colors(primary="#008e96", secondary="#0f766e", accent="#14b8a6")
        ui.add_head_html(CUSTOM_CSS)
        db_manager.initialize()

        session_id = resolve_browser_session_id(nicegui_app.storage.browser)

        source_drawer = SourceDrawerController()
        docs_modal = DocsModalController()
        report_inbox = ReportInbox(report_store)
        canvas_ctrl = CanvasPanelController(on_open_source=source_drawer.open_source)
        history_drawer_ref: list[HistoryDrawerController] = []

        def _close_history() -> None:
            if history_drawer_ref:
                history_drawer_ref[0].close()

        def _open_canvas_and_close_history(result_obj: dict, preferred_tab: str | None = None) -> None:
            _close_history()
            canvas_ctrl.open_result(result_obj, preferred_tab)

        chat_ctrl = ChatViewController(
            on_open_canvas=_open_canvas_and_close_history,
            on_open_source=source_drawer.open_source,
            is_canvas_visible=lambda: bool(canvas_ctrl.root_box and canvas_ctrl.root_box.visible),
            session_id=session_id,
            on_close_canvas=canvas_ctrl.close,
            on_close_history=_close_history,
        )
        trace_modal = PipelineTraceModalController(get_messages=lambda: chat_ctrl.messages)
        chat_ctrl.on_traces_updated = trace_modal.refresh_trigger

        history_drawer = HistoryDrawerController(
            session_id=chat_ctrl.session_id,
            on_select_conversation=chat_ctrl.restore_conversation,
            is_loading=lambda: chat_ctrl.is_loading or chat_ctrl.is_uploading,
            get_active_conversation_id=lambda: chat_ctrl.conversation_id,
            on_before_open=canvas_ctrl.close,
        )
        history_drawer_ref.append(history_drawer)

        upload_batches = 0

        async def _handle_upload_batch(e: object) -> None:
            nonlocal upload_batches
            upload_batches += 1
            chat_ctrl.is_uploading = True
            try:
                for upload in e.files:
                    fname, raw_bytes = await read_upload_event_bytes(upload)
                    chat_ctrl.add_uploaded_attachment(fname or "attachment.txt", raw_bytes)
            finally:
                upload_batches -= 1
                chat_ctrl.is_uploading = upload_batches > 0
                if not chat_ctrl.is_uploading:
                    file_uploader.reset()

        def _handle_rejected(_e: object = None) -> None:
            chat_ctrl.note_upload_rejected()

        limits = text_upload_limits()
        # Visually clipped, not NiceGUI-hidden: a `hidden` class would ignore upload events.
        file_uploader = (
            ui.upload(
                on_multi_upload=_handle_upload_batch,
                on_rejected=_handle_rejected,
                auto_upload=True,
                multiple=True,
                max_file_size=limits["max_file_size"],
                max_total_size=limits["max_total_size"],
                max_files=limits["max_files"],
            )
            .props(f'accept="{",".join(sorted(ALLOWED_EXTENSIONS))}" batch')
            .classes("attachment-uploader-host")
        )

        def _reset_to_home() -> None:
            if chat_ctrl.is_uploading:
                ui.notify("파일 첨부가 끝난 뒤 새 대화를 시작해 주세요.", type="info")
                return
            chat_ctrl.reset_chat()
            canvas_ctrl.close()
            history_drawer.close()

        render_header(
            on_open_docs=docs_modal.open_modal,
            on_new_chat=_reset_to_home,
            on_go_home=_reset_to_home,
            on_toggle_history=history_drawer.toggle,
            on_open_report_inbox=report_inbox.open,
        )

        # Split-Screen Main Workspace (Responsive: full-width overlay on <1024px mobile, side-by-side on >=1024px desktop)
        with ui.row().classes("relative w-full h-[calc(100dvh-60px)] no-wrap overflow-hidden bg-[#eef3f6]"):
            # Left Column: Chat Stream + Input Bar + Floating Bottom-Left (i) Flow Inspector
            with ui.column().classes("relative flex-1 min-w-0 h-full min-h-0 flex flex-col overflow-hidden"):
                trace_modal.render_floating_trigger()
                context_bar = ui.row().classes(
                    "w-full px-4 sm:px-6 py-2 bg-[#e7f3f5] border-b border-[#cbe2e6] items-center gap-2 shrink-0 flex-wrap"
                )
                context_bar.set_visibility(False)

                stream_box = ui.column().classes(
                    "w-full max-w-4xl mx-auto flex-1 min-h-0 overflow-y-auto overscroll-contain px-4 sm:px-6 py-4 gap-2 chat-scroll-area"
                )

                # Bottom Question Input Bar (Shown during active conversation; hidden on initial landing hero)
                bottom_input_bar = ui.column().classes(
                    "w-full px-4 sm:px-6 py-3 bg-white border-t border-slate-200 items-center justify-center shrink-0 gap-1.5"
                )
                with bottom_input_bar:
                    bottom_attachment_bar = ui.column().classes("w-full max-w-4xl")
                    bottom_attachment_bar.set_visibility(False)
                    with ui.row().classes("w-full max-w-4xl items-center gap-2"):
                        ui.button(icon="add").on(
                            "click",
                            js_handler=direct_file_input_click_js(file_uploader.id),
                        ).props("flat round dense").classes(
                            "w-9 h-9 rounded-full border border-slate-200 text-slate-500 hover:text-[#008e96] hover:bg-teal-50 shrink-0"
                        )
                        input_field = (
                            ui.input(
                                placeholder="예: 반도체 관련 기업들은 어떤 차이가 있어?"
                            )
                            .props("outlined dense rounded")
                            .classes("flex-1 text-sm bg-slate-50")
                        )
                        input_field.on("keydown.enter", lambda: chat_ctrl.send_prompt())
                        ui.button(
                            "질문하기",
                            icon="send",
                            on_click=lambda: chat_ctrl.send_prompt(),
                        ).props("unelevated no-caps").classes(
                            "bg-[#008e96] hover:bg-[#00747b] text-white text-xs font-bold px-4 py-2 rounded-xl"
                        )

            # Right Column: Responsive Slide-Over Analysis Canvas (full-screen overlay above q-header on mobile/tablet, 520px sidebar on desktop)
            canvas_box = ui.column().classes(
                "mobile-canvas-overlay fixed inset-0 z-[2100] w-full h-[100dvh] lg:static lg:z-auto lg:w-[520px] lg:max-w-[48vw] lg:h-full border-l border-slate-200 bg-white flex flex-col overflow-hidden shrink-0 shadow-xl"
            )
            canvas_box.set_visibility(False)
            canvas_ctrl.bind_container(canvas_box)

        chat_ctrl.bind_containers(
            context_bar=context_bar,
            stream_box=stream_box,
            input_field=input_field,
            bottom_input_bar=bottom_input_bar,
            bottom_attachment_bar=bottom_attachment_bar,
            file_uploader=file_uploader,
        )
