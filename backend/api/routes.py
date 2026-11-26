"""REST request and response contracts shared by both application entries."""
from __future__ import annotations
from typing import Any, Dict, List, Optional
from urllib.parse import quote
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel

from backend.config import gemini_settings, groq_settings

from backend.adapters.catalog import THEMES, COMPANIES_LIST as COMPANIES, VIRTUAL_COMPANY_IDS
from backend.services.documents.project_docs import get_project_docs
from backend.services.finance.financial_service import analyze_company_financials
from backend.services.chat.orchestrator import process_chat_message
from backend.services.documents.excel_exporter import export_report_excel_or_csv
from db.session import db_manager
from db.repositories import analysis_result_repo


router = APIRouter()


class ChatPayload(BaseModel):
    message: str = ""
    conversationId: Optional[str] = None
    context: Optional[Dict[str, Any]] = None
    sessionId: Optional[str] = None
    attachments: Optional[List[Dict[str, Any]]] = None


@router.get("/api/health")
async def health_check() -> Dict[str, Any]:
    settings = groq_settings()
    gemini = gemini_settings()
    return {
        "status": "ok",
        "stack": "Python FastAPI + NiceGUI",
        "geminiConfigured": bool(gemini.api_key),
        "geminiModel": gemini.model,
        "groqConfigured": bool(settings.api_key),
        "groqModel": settings.model,
        "database": db_manager.status_dict(),
    }

@router.get("/api/themes")
async def list_themes() -> Dict[str, Any]:
    themes = [
        {**theme, "roleCompanies": [company for company in theme.get("roleCompanies", [])
                                   if company["id"] not in VIRTUAL_COMPANY_IDS]}
        for theme in THEMES
    ]
    return {"themes": themes, "companies": [company for company in COMPANIES if not company.get("isVirtual")]}

@router.get("/api/companies/{company_id}")
async def get_company_detail(company_id: str) -> Dict[str, Any]:
    if company_id in VIRTUAL_COMPANY_IDS:
        raise HTTPException(status_code=404, detail="국내 상장 종목을 찾을 수 없습니다.")
    data = await analyze_company_financials(company_id)
    return data

@router.post("/api/chat")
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

@router.get("/api/results/{result_id}")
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

@router.get("/api/export/{result_id}")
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
    if res.get("marketBrief") or res.get("marketSummary"):
        raise HTTPException(status_code=400, detail="시황 답변은 파일 내보내기를 지원하지 않습니다.")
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

@router.get("/api/docs")
async def list_docs_endpoint() -> Dict[str, Any]:
    return {"docs": get_project_docs()}
