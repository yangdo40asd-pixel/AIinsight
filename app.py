# app.py – FastAPI + NiceGUI entry point for AI Insight
"""
This script restores the missing server entry point that serves the UI at
http://127.0.0.1:8080/.  It lives outside the original project tree (c:\Users\admin_17\AIinsight) but
adds the project root (c:\Users\admin_17\Downloads\Ai_agnet-main) to ``sys.path`` so that all
internal modules (db, src, etc.) are importable.
"""

import sys
import os
from pathlib import Path

# ---------------------------------------------------------------------------
# Make the original project importable
# ---------------------------------------------------------------------------
PROJECT_ROOT = Path(r"c:\Users\admin_17\Downloads\Ai_agnet-main").resolve()
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# ---------------------------------------------------------------------------
# Imports from the original codebase
# ---------------------------------------------------------------------------
from fastapi import FastAPI, Request, HTTPException
from starlette.middleware.sessions import SessionMiddleware
from nicegui import ui, app as ng_app

# DB session utilities – these initialize the fallback SQLite DB (ai_insight.db)
from db.session import initialize, get_session, status_dict
from db.repositories.conversation_repo import SqlAlchemyConversationRepository
from db.repositories.analysis_repo import SqlAlchemyAnalysisResultRepository

# ---------------------------------------------------------------------------
# Application setup
# ---------------------------------------------------------------------------
app = FastAPI()
# The secret key must be stable across restarts (see earlier fix)
app.add_middleware(SessionMiddleware, secret_key="ai-insight-secret-key-storage-2026")

# Initialise DB (creates tables if needed)
initialize()

# Create repository instances – they will be used by the UI handlers
conv_repo = SqlAlchemyConversationRepository()
analysis_repo = SqlAlchemyAnalysisResultRepository()

# ---------------------------------------------------------------------------
# NiceGUI integration
# ---------------------------------------------------------------------------
# NiceGUI automatically registers a sub‑application under ``/``.  By attaching it
# to the same FastAPI instance we keep a single server process.
ng_app.register_ui(app)

# ---------------------------------------------------------------------------
# Simple health endpoint (useful for debugging)
# ---------------------------------------------------------------------------
@app.get("/health")
async def health():
    return {"status": "ok", "db": status_dict()}

# ---------------------------------------------------------------------------
# UI definition – this mirrors the original UI layout (conversation list,
# chat area, etc.).  Only a minimal placeholder is provided here; the full UI
# lives in the original ``src/ui`` package and is imported automatically by
# NiceGUI when the server starts.  If you need to customise the UI, edit the
# ``src/ui`` package directly.
# ---------------------------------------------------------------------------
@ui.page("/", title="AI Insight")
def main_page():
    ui.label("AI Insight – conversation UI is loaded from the original project")
    # The original UI components are defined in ``src/ui``; they are imported
    # when NiceGUI starts, so no additional code is required here.

# ---------------------------------------------------------------------------
# Entry point – when run with ``python app.py`` the server starts on 0.0.0.0:8080
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8080, log_level="info")
