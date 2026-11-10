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
    doc_candidates = [
        ("README", ["README.md", "docs/README.md"], "프로젝트 개요 및 실행 가이드"),
        (
            "TRANSITION_PLAN",
            [
                "docs/05-nicegui-fastapi-transition-plan.md",
                "docs/기획_설계_전환계획/05-nicegui-fastapi-transition-plan.md",
            ],
            "Python · NiceGUI · FastAPI 아키텍처 전환 이행 계획서",
        ),
        ("AGENTS", ["AGENTS.md"], "AI 에이전트 불변 규칙 및 협업 경계 (AGENTS.md)"),
        (
            "PRD",
            [
                "docs/00-prd-and-specs/01-종합_설계서_PRD.md",
                "docs/기획_설계_전환계획/01-종합_설계서_PRD.md",
            ],
            "01. 종합 제품 요구사항 정의서 (PRD)",
        ),
        (
            "SPEC",
            [
                "docs/00-prd-and-specs/02-통합_구현명세서_v2.md",
                "docs/기획_설계_전환계획/02-통합_구현명세서_v2.md",
            ],
            "02. 통합 구현 명세서 v2",
        ),
        (
            "UX_FLOW",
            [
                "docs/00-prd-and-specs/04-사용자_흐름_설계서.md",
                "docs/기획_설계_전환계획/04-사용자_흐름_설계서.md",
            ],
            "03. 대화형 UX · IA · 캔버스 흐름 설계서",
        ),
        (
            "ARCH",
            [
                "docs/00-prd-and-specs/05-기술스택_아키텍처_요약서.md",
                "docs/01-architecture/system-architecture.md",
            ],
            "04. 기술 스택 및 시스템 아키텍처 설계",
        ),
        (
            "QA_REPORT",
            [
                "docs/검수/2026-11-04_시나리오검수/실제답변_UIUX_시나리오검수_보고서.md",
                "docs/00-prd-and-specs/03-멀티턴_대화_수용테스트집.md",
            ],
            "05. 실제 답변 · UI/UX 시나리오 검수 및 수용 테스트",
        ),
    ]
    result = []
    for doc_id, rel_paths, title in doc_candidates:
        for rel_path in rel_paths:
            full_path = root / rel_path
            if full_path.exists():
                result.append({
                    "id": doc_id,
                    "title": title,
                    "path": rel_path,
                    "content": full_path.read_text(encoding="utf-8", errors="ignore"),
                })
                break
    return result


if HAS_FASTAPI:
    class ChatPayload(BaseModel):
        message: str = ""
        conversationId: Optional[str] = None
        context: Optional[Dict[str, Any]] = None
        sessionId: Optional[str] = None
        attachments: Optional[List[Dict[str, Any]]] = None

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
        if (not payload.message or not payload.message.strip()) and not payload.attachments:
            raise HTTPException(status_code=400, detail="질문 내용(message)을 입력해 주세요.")
        resp = await process_chat_message(
            message=payload.message,
            conversation_id=payload.conversationId,
            client_context=payload.context,
            session_id=payload.sessionId,
            attachments=payload.attachments,
        )
        if resp.get("forbidden"):
            raise HTTPException(status_code=403, detail=resp.get("error", "접근 권한이 없습니다."))
        if resp.get("notFound"):
            raise HTTPException(status_code=404, detail=resp.get("error", "요청한 대화를 찾을 수 없습니다."))
        if resp.get("busy"):
            raise HTTPException(status_code=409, detail=resp.get("error", "이전 질문 처리 중입니다."))
        if resp.get("error"):
            raise HTTPException(status_code=400, detail=resp.get("error"))
        return resp

    def _require_session_id(*candidates: Optional[str]) -> str:
        for candidate in candidates:
            cleaned = (candidate or "").strip()
            if cleaned:
                return cleaned
        raise HTTPException(status_code=400, detail="세션 정보(session_id)가 필요합니다.")

    @app.get("/api/results/{result_id}")
    async def get_result_endpoint(
        result_id: str,
        session_id: Optional[str] = Query(default=None, description="클라이언트 세션 ID"),
        sessionId: Optional[str] = Query(default=None, description="클라이언트 세션 ID"),
    ) -> Dict[str, Any]:
        resolved_session = _require_session_id(session_id, sessionId)
        res = analysis_result_repo.get_for_session(result_id, resolved_session)
        if not res:
            raise HTTPException(status_code=404, detail="요청하신 분석 결과(resultId)를 찾을 수 없습니다.")
        return res

    @app.get("/api/export/{result_id}")
    async def export_result_endpoint(
        result_id: str,
        format: str = Query(default="xlsx", description="xlsx 또는 csv"),
        company_id: Optional[str] = Query(default=None, description="선택 종목 ID"),
        session_id: Optional[str] = Query(default=None, description="클라이언트 세션 ID"),
        sessionId: Optional[str] = Query(default=None, description="클라이언트 세션 ID"),
    ) -> Response:
        resolved_session = _require_session_id(session_id, sessionId)
        res = analysis_result_repo.get_for_session(result_id, resolved_session)
        if not res:
            raise HTTPException(status_code=404, detail="내보낼 분석 결과(resultId)를 찾을 수 없습니다.")
        prefer_xlsx = format.lower() != "csv"
        try:
            file_bytes, filename, media_type = export_report_excel_or_csv(
                res,
                prefer_xlsx=prefer_xlsx,
                company_id=company_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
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
