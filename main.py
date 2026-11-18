"""
Main Entry Point for the Python · NiceGUI · FastAPI Single-Stack Application (`main.py`).
Integrates:
- FastAPI Backend (`backend.app`) with REST endpoints (`/api/chat`, `/api/themes`, `/api/export/{result_id}`, etc.)
- NiceGUI Frontend (`frontend.components.*`) with Responsive Split-Screen Conversational UX & Full-Width Mobile Overlay Canvas (`UI02`)
- SQLAlchemy 2.x / MariaDB 11.4 LTS Repository Interface with automatic In-Memory fallback (`db.*`)

Usage (Local Windows / Linux / macOS):
  python main.py
"""
from __future__ import annotations
import os
import secrets

from backend.config import load_project_environment, runtime_settings
from backend.services.server_startup import ensure_port_available

load_project_environment()

from backend.app import app as fastapi_app
from backend.services.attachment_service import read_upload_event_bytes, text_upload_limits
from backend.services.browser_session import resolve_browser_session_id
from db.session import db_manager

_BROWSER_STORAGE_SECRET = os.environ.get("NICEGUI_STORAGE_SECRET") or secrets.token_urlsafe(32)

try:
    from nicegui import app as nicegui_app, ui
except ModuleNotFoundError as exc:
    if exc.name != "nicegui":
        raise
    HAS_NICEGUI = False
else:
    HAS_NICEGUI = True

if HAS_NICEGUI:
    from frontend.styles import CUSTOM_CSS
    from frontend.components.header import render_header
    from frontend.components.chat_view import ChatViewController, direct_file_input_click_js
    from frontend.components.canvas_panel import CanvasPanelController
    from frontend.components.source_drawer import SourceDrawerController
    from frontend.components.docs_modal import DocsModalController
    from frontend.components.history_drawer import HistoryDrawerController


def register_nicegui_pages() -> None:
    if not HAS_NICEGUI:
        return

    # Mount FastAPI REST routes onto NiceGUI's underlying FastAPI app
    if fastapi_app is not None:
        for route in fastapi_app.routes:
            path = getattr(route, "path", "")
            if path.startswith("/api/"):
                nicegui_app.router.routes.append(route)

    @ui.page("/")
    def index_page() -> None:
        ui.add_head_html(CUSTOM_CSS)
        db_manager.initialize()

        session_id = resolve_browser_session_id(nicegui_app.storage.browser)

        source_drawer = SourceDrawerController()
        docs_modal = DocsModalController()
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

        history_drawer = HistoryDrawerController(
            session_id=chat_ctrl.session_id,
            on_select_conversation=chat_ctrl.restore_conversation,
            is_loading=lambda: chat_ctrl.is_loading,
            get_active_conversation_id=lambda: chat_ctrl.conversation_id,
            on_before_open=canvas_ctrl.close,
        )
        history_drawer_ref.append(history_drawer)

        async def _handle_upload(e: object) -> None:
            chat_ctrl.is_uploading = True
            try:
                fname, raw_bytes = await read_upload_event_bytes(e)
                chat_ctrl.add_uploaded_attachment(fname or "attachment.txt", raw_bytes)
            finally:
                chat_ctrl.is_uploading = False

        def _finish_upload_batch(_e: object = None) -> None:
            if file_uploader is not None and hasattr(file_uploader, "reset"):
                file_uploader.reset()

        def _handle_rejected(_e: object = None) -> None:
            chat_ctrl.note_upload_rejected()

        limits = text_upload_limits()
        # Visually clipped, not NiceGUI-hidden: a `hidden` class would ignore upload events.
        file_uploader = (
            ui.upload(
                on_upload=_handle_upload,
                on_multi_upload=_finish_upload_batch,
                on_rejected=_handle_rejected,
                auto_upload=True,
                multiple=True,
                max_file_size=limits["max_file_size"],
                max_total_size=limits["max_total_size"],
                max_files=limits["max_files"],
            )
            .props('accept=".txt,.md"')
            .classes("attachment-uploader-host")
        )

        def _reset_to_home() -> None:
            chat_ctrl.reset_chat()
            canvas_ctrl.close()
            history_drawer.close()

        render_header(
            on_open_docs=docs_modal.open_modal,
            on_new_chat=_reset_to_home,
            on_go_home=_reset_to_home,
            on_toggle_history=history_drawer.toggle,
        )

        # Split-Screen Main Workspace (Responsive: full-width overlay on <1024px mobile, side-by-side on >=1024px desktop)
        with ui.row().classes("relative w-full h-[calc(100dvh-60px)] no-wrap overflow-hidden bg-slate-50"):
            # Left Column: Chat Stream + Input Bar
            with ui.column().classes("flex-1 min-w-0 h-full min-h-0 flex flex-col overflow-hidden"):
                context_bar = ui.row().classes(
                    "w-full px-4 sm:px-6 py-2 bg-teal-50/70 border-b border-teal-100 items-center gap-2 shrink-0 flex-wrap"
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




def run() -> None:
    if HAS_NICEGUI:
        try:
            settings = runtime_settings()
            ensure_port_available(settings.host, settings.port)
        except (ValueError, RuntimeError) as exc:
            raise SystemExit(str(exc)) from None
        register_nicegui_pages()
        ui.run(
            title="테마주 인사이트 리서치 — Python · NiceGUI · FastAPI",
            host=settings.host,
            port=settings.port,
            reload=False,
            show=settings.show_browser,
            storage_secret=_BROWSER_STORAGE_SECRET,
            session_middleware_kwargs={"same_site": "lax", "max_age": 60 * 60 * 24 * 30},
        )
    else:
        raise SystemExit(
            "NiceGUI가 설치되어 있지 않습니다. 공식 실행 경로는 Python + NiceGUI + FastAPI 입니다. "
            "requirements.txt를 설치한 뒤 python main.py 로 실행해 주세요."
        )


if __name__ in {"__main__", "__mp_main__"}:
    run()

