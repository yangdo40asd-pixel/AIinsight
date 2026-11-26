"""
Main Entry Point for the Python · NiceGUI · FastAPI Single-Stack Application (`main.py`).
Integrates:
- FastAPI Backend (`backend.app`) with REST endpoints (`/api/chat`, `/api/themes`, `/api/export/{result_id}`, etc.)
- NiceGUI conversation page (`frontend.pages.chat_page`) and its reusable components
- SQLAlchemy 2.x / MariaDB 11.4 LTS Repository Interface with automatic In-Memory fallback (`db.*`)

Usage (Local Windows / Linux / macOS):
  python main.py
"""
from __future__ import annotations
import os
import secrets

from backend.config import daily_report_path, daily_reports_enabled, load_project_environment, runtime_settings
from backend.core.server_startup import ensure_port_available

load_project_environment()

from backend.api.routes import router as api_router
from backend.report_worker import watch_reports
from db.daily_reports import DailyReportStore

_BROWSER_STORAGE_SECRET = os.environ.get("NICEGUI_STORAGE_SECRET") or secrets.token_urlsafe(32)

try:
    from nicegui import app as nicegui_app, background_tasks, ui
except ModuleNotFoundError as exc:
    if exc.name != "nicegui":
        raise
    HAS_NICEGUI = False
else:
    HAS_NICEGUI = True

if HAS_NICEGUI:
    from frontend.pages.chat_page import register_chat_page


def register_nicegui_pages() -> None:
    if not HAS_NICEGUI:
        return

    report_store = DailyReportStore(daily_report_path())
    if daily_reports_enabled():
        @nicegui_app.on_startup
        def start_report_worker() -> None:
            background_tasks.create(watch_reports(report_store), name="daily market report")

    nicegui_app.include_router(api_router)

    register_chat_page(report_store)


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
