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

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from backend.app import app as fastapi_app
from db.session import db_manager

try:
    from nicegui import app as nicegui_app, ui
    from frontend.styles import CUSTOM_CSS
    from frontend.components.header import render_header
    from frontend.components.chat_view import ChatViewController
    from frontend.components.canvas_panel import CanvasPanelController
    from frontend.components.source_drawer import SourceDrawerController
    from frontend.components.docs_modal import DocsModalController
    HAS_NICEGUI = True
except ImportError:
    HAS_NICEGUI = False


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

        source_drawer = SourceDrawerController()
        docs_modal = DocsModalController()
        canvas_ctrl = CanvasPanelController(on_open_source=source_drawer.open_source)
        chat_ctrl = ChatViewController(
            on_open_canvas=canvas_ctrl.open_result,
            on_open_source=source_drawer.open_source,
            is_canvas_visible=lambda: bool(canvas_ctrl.root_box and canvas_ctrl.root_box.visible),
        )

        render_header(
            on_open_docs=docs_modal.open_modal,
            on_new_chat=lambda: (chat_ctrl.reset_chat(), canvas_ctrl.close()),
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
                bottom_input_bar = ui.row().classes(
                    "w-full px-4 sm:px-6 py-3.5 bg-white border-t border-slate-200 items-center justify-center shrink-0"
                )
                with bottom_input_bar:
                    with ui.row().classes("w-full max-w-4xl items-center gap-2"):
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
        )


if __name__ in {"__main__", "__mp_main__"}:
    if HAS_NICEGUI:
        register_nicegui_pages()
        port = int(os.getenv("NICEGUI_PORT", "8080"))
        ui.run(
            title="테마주 인사이트 리서치 — Python · NiceGUI · FastAPI",
            host="0.0.0.0",
            port=port,
            reload=False,
            show=True,
        )
    else:
        print(
            "[안내] 현재 환경에 nicegui 패키지가 설치되어 있지 않습니다.\n"
            "로컬 PC에서 `run_nicegui.bat` 또는 `pip install -r requirements.txt && python main.py`를 실행하세요."
        )
