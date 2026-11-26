"""FastAPI application and startup for the standalone HTTP entry point."""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.api.routes import router
from backend.services.documents.project_docs import get_project_docs
from db.session import db_manager


app = FastAPI(
    title="AI 금융 인사이트 리서치 API (FastAPI + NiceGUI)",
    version="2.0.0",
    description="한국어 대화형 금융 UX 참조 구현 백엔드 API",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.on_event("startup")
async def on_startup() -> None:
    db_manager.initialize()

app.include_router(router)
