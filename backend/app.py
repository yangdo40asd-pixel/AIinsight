"""
FastAPI Backend Application (`backend/app.py`).
Provides REST API endpoints for the Conversational Finance UX:
- GET  /api/health
- GET  /api/themes
- GET  /api/companies/{company_id}
- POST /api/chat
- GET  /api/results/{result_id}
- GET  /api/export/{result_id}
- GET  /api/docs
"""
from __future__ import annotations
import os
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from backend.adapters.catalog import THEMES, COMPANIES_LIST as COMPANIES
from backend.services.financial_service import analyze_company_financials
from backend.services.orchestrator import process_chat_message
from backend.services.excel_exporter import export_report_excel_or_csv
from db.session import db_manager
from db.repositories import analysis_result_repo

try:
    from fastapi import FastAPI, HTTPException, Query
    from fastapi.middleware.cors import CORSMiddleware
    from fastapi.responses import Response
    from pydantic import BaseModel
    HAS_FASTAPI = True
except ImportError:
    HAS_FASTAPI = False


def get_project_docs() -> List[Dict[str, str]]:
    root = Path(__file__).resolve().parent.parent
    doc_files = [
        ("README", "README.md", "프로젝트 개요 및 실행 가이드"),
        ("TRANSITION_PLAN", "docs/05-nicegui-fastapi-transition-plan.md", "Python · NiceGUI · FastAPI 아키텍처 전환 이행 계획서"),
        ("AGENTS", "AGENTS.md", "AI 에이전트 불변 규칙 및 협업 경계 (AGENTS.md)"),
        ("PRD", "docs/01-prd.md", "01. 제품 요구사항 정의서 (PRD)"),
        ("UX", "docs/02-ux-ia-flow.md", "02. 대화형 UX · IA · 캔버스 흐름 설계"),
        ("ARCH", "docs/03-architecture-api-data.md", "03. 시스템 아키텍처 · API · 데이터 설계"),
        ("TEST", "docs/04-test-plan-verification.md", "04. 테스트 전략 및 검증 보고서"),
    ]
    result = []
    for doc_id, rel_path, title in doc_files:
        full_path = root / rel_path
        if full_path.exists():
            result.append({
                "id": doc_id,
                "title": title,
                "path": rel_path,
                "content": full_path.read_text(encoding="utf-8", errors="ignore"),
            })
    return result


if HAS_FASTAPI:
    class ChatPayload(BaseModel):
        message: str
        conversationId: Optional[str] = None
        context: Optional[Dict[str, Any]] = None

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

    @app.get("/api/health")
    async def health_check() -> Dict[str, Any]:
        return {
            "status": "ok",
            "stack": "Python FastAPI + NiceGUI",
            "groqConfigured": bool(os.getenv("GROQ_API_KEY", "").strip()),
            "groqModel": os.getenv("GROQ_MODEL", "openai/gpt-oss-20b"),
            "database": db_manager.status_dict(),
        }

    @app.get("/api/themes")
    async def list_themes() -> Dict[str, Any]:
        return {"themes": THEMES, "companies": COMPANIES}

    @app.get("/api/companies/{company_id}")
    async def get_company_detail(company_id: str) -> Dict[str, Any]:
        data = await analyze_company_financials(company_id)
        return data

    @app.post("/api/chat")
    async def chat_endpoint(payload: ChatPayload) -> Dict[str, Any]:
        if not payload.message or not payload.message.strip():
            raise HTTPException(status_code=400, detail="질문 내용(message)을 입력해 주세요.")
        return await process_chat_message(
            message=payload.message,
            conversation_id=payload.conversationId,
            client_context=payload.context,
        )

    @app.get("/api/results/{result_id}")
    async def get_result_endpoint(result_id: str) -> Dict[str, Any]:
        res = await analysis_result_repo.get_result(result_id)
        if not res:
            raise HTTPException(status_code=404, detail="요청하신 분석 결과(resultId)를 찾을 수 없습니다.")
        return res

    @app.get("/api/export/{result_id}")
    async def export_result_endpoint(
        result_id: str,
        format: str = Query(default="xlsx", description="xlsx 또는 csv"),
    ) -> Response:
        res = await analysis_result_repo.get_result(result_id)
        if not res:
            raise HTTPException(status_code=404, detail="내보낼 분석 결과(resultId)를 찾을 수 없습니다.")
        prefer_xlsx = format.lower() != "csv"
        file_bytes, filename, media_type = export_report_excel_or_csv(res, prefer_xlsx=prefer_xlsx)
        encoded_name = quote(filename)
        return Response(
            content=file_bytes,
            media_type=media_type,
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{encoded_name}",
            },
        )

    @app.get("/api/docs")
    async def list_docs_endpoint() -> Dict[str, Any]:
        return {"docs": get_project_docs()}
else:
    app = None
