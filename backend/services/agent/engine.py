"""Main turn engine for the conversational tool-using financial research agent (Plan 18).

Drop-in replacement for the legacy rule/regex orchestrator while preserving 100% of:
- session ownership, conversation locking, MariaDB/in-memory `commit_turn`
- one-shot non-persisted attachments & `reattachment_needed` guard
- right-hand analysis canvas & `/api/results/{id}` & `/api/export/{id}` (xlsx/csv)
- Plan 16/17 verified `industryPresentation` cards & `(i)` execution trace
"""
from __future__ import annotations

from copy import deepcopy
import json
import time
from typing import Any, Dict, List, Optional
from uuid import uuid4

from backend.core.execution_trace import (
    finish_turn_trace,
    record_trace_step,
    reset_turn_trace,
    start_turn_trace,
)
from backend.core.provider_guard import reset_turn_cooldowns, restore_turn_cooldowns
from backend.services.agent.guard import apply_hallucination_guard
from backend.services.agent.memory import (
    build_memory_evidence_for_responder,
    format_recent_history,
    get_agent_memory,
)
from backend.services.agent.planner import plan_turn
from backend.services.agent.responder import generate_conversational_reply
from backend.services.agent.tools import execute_tool_calls
from backend.services.chat.conversation_history import compute_conversation_title
from backend.services.chat.industry_context import INDUSTRY_FOCUS, normalize_user_message
from backend.services.documents.attachment_service import (
    is_reattachment_needed_query,
    prepare_turn_attachments,
)

_REATTACHMENT_GUIDANCE = (
    "이전 대화에 첨부하신 문서의 원문은 보안과 저장 정책상 보관하지 않아 지금 다시 읽을 수 없어요. "
    "해당 문서를 다시 첨부해 주시면 내용을 바로 확인해 답변해 드릴게요."
)
from db.repositories import (
    TurnPersistenceError,
    UnknownConversationError,
    analysis_result_repo,
    conversation_repo,
)


def _derive_intent_and_mode(
    plan_mode: str,
    canvas_bundle: Optional[Dict[str, Any]],
    discovery_result: Optional[Dict[str, Any]],
    market_result: Optional[Dict[str, Any]],
    has_attachments: bool,
) -> tuple[str, str]:
    if plan_mode == "casual":
        return "general", "casual"
    if plan_mode == "out_of_scope":
        return "general", "out_of_scope"
    if plan_mode == "clarify":
        return "clarify", "clarify"
    if plan_mode == "provider_error":
        return "general", "provider_error"
    if discovery_result and discovery_result.get("industryPresentation"):
        return "general", "industry_discovery"
    if market_result:
        return "general", "market_brief"
    if canvas_bundle:
        cb_intent = str(canvas_bundle.get("intent") or "analyze")
        if cb_intent == "compare":
            return "compare", "conversational_compare"
        return "analyze", "conversational_research"
    if has_attachments:
        return "general", "document_summary"
    return "general", "conversational_research"


def _build_evidence_blob(
    tool_results: List[Dict[str, Any]],
    memory_evidence: Dict[str, Any],
    runtime_attachments: List[Dict[str, Any]],
) -> str:
    parts: List[str] = []
    if tool_results:
        parts.append(json.dumps(
            [
                {k: v for k, v in item.items() if k not in {"canvasData", "industryFocus"}}
                for item in tool_results
                if isinstance(item, dict)
            ],
            ensure_ascii=False,
        ))
    if memory_evidence:
        parts.append(json.dumps(memory_evidence, ensure_ascii=False))
    for att in runtime_attachments or []:
        parts.append(str(att.get("text") or ""))
    return "\n".join(parts)


def _has_grounded_company_data(
    tool_results: List[Dict[str, Any]],
    memory_evidence: Dict[str, Any],
) -> bool:
    for res in tool_results or []:
        if res.get("ok") and res.get("tool") in {
            "get_company_profile", "get_company_financials", "get_company_news", "get_market_brief"
        }:
            return True
    for comp in (memory_evidence or {}).get("companies") or []:
        if comp.get("quoteSummary") or comp.get("financialTable") or comp.get("dartPassages"):
            return True
    return False


def _trim_to_sentence(text: str, max_chars: int = 240) -> str:
    clean = " ".join(str(text or "").split()).strip()
    if len(clean) <= max_chars:
        return clean
    window = clean[:max_chars]
    for marker in ("다. ", "요. ", "니다.", ". "):
        idx = window.rfind(marker)
        if idx >= 60:
            return window[: idx + len(marker)].strip()
    last_dot = window.rfind(".")
    if last_dot >= 60:
        return window[: last_dot + 1].strip()
    return window.rstrip(" ,·(") + "…"


def _deterministic_data_fallback(tool_results: List[Dict[str, Any]]) -> str:
    """Honest, well-structured data-only fallback if both Gemini and Groq fail on responder."""
    sections: List[str] = [
        "지금 AI 문장 생성이 잠시 원활하지 않아, 확보된 공식 조회 데이터 핵심만 먼저 정리해 드려요."
    ]
    quote_bullets: List[str] = []
    business_bullets: List[str] = []
    financial_bullets: List[str] = []
    news_bullets: List[str] = []

    for res in tool_results:
        if not res.get("ok"):
            continue
        tool = res.get("tool")
        if tool == "get_company_profile" and res.get("company"):
            comp = res["company"]
            label = f"{comp.get('name', '')}({comp.get('ticker', '')})"
            if res.get("quoteSummary"):
                quote_bullets.append(f"• {label}: {res['quoteSummary']}")
            if res.get("dartPassages"):
                snippet = _trim_to_sentence(res["dartPassages"][0], 240)
                if snippet:
                    business_bullets.append(f"• {label}: {snippet}")
        elif tool == "get_company_financials":
            for c in res.get("companies") or []:
                label = f"{c.get('name', '')}({c.get('ticker', '')})"
                summary = c.get("financialSummary") or c.get("quoteSummary") or ""
                if summary:
                    financial_bullets.append(f"• {label}: {summary}")
        elif tool == "get_company_news":
            for n in (res.get("news") or [])[:3]:
                title = str(n.get("title") or "").strip()
                date = str(n.get("date") or "").strip()
                if title:
                    news_bullets.append(f"• {title}" + (f" ({date})" if date else ""))

    if quote_bullets:
        sections.append("시세 및 기업 규모\n" + "\n".join(quote_bullets))
    if business_bullets:
        sections.append("사업 개요 (OpenDART 공시)\n" + "\n".join(business_bullets))
    if financial_bullets:
        sections.append("최근 실적 요약\n" + "\n".join(financial_bullets))
    if news_bullets:
        sections.append("최근 주요 소식\n" + "\n".join(news_bullets))
    return "\n\n".join(sections)


async def run_conversational_turn(
    message: str,
    conversation_id: Optional[str] = None,
    client_context: Optional[Dict[str, Any]] = None,
    session_id: Optional[str] = None,
    attachments: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Execute one full conversational agent turn with session memory, tools, and hallucination guard."""
    runtime_attachments: List[Dict[str, Any]] = []
    attachment_meta_list: List[Dict[str, Any]] = []
    if attachments:
        att_prep = prepare_turn_attachments(attachments)
        if not att_prep.get("ok"):
            return {
                "error": str(att_prep.get("error") or "첨부 파일을 처리할 수 없습니다."),
                "conversationId": conversation_id or "",
            }
        runtime_attachments = att_prep.get("attachments") or []
        attachment_meta_list = att_prep.get("metadata") or []

    raw_message = normalize_user_message(message or "")
    if not raw_message and runtime_attachments:
        raw_message = "첨부한 문서를 요약해줘"
    message = raw_message

    try:
        conversation = await conversation_repo.get_or_create_conversation(conversation_id, session_id=session_id)
    except PermissionError as exc:
        return {
            "error": str(exc),
            "forbidden": True,
            "conversationId": conversation_id or "",
        }
    except UnknownConversationError as exc:
        return {
            "error": str(exc),
            "notFound": True,
            "conversationId": conversation_id or "",
        }
    conv_id = conversation["id"]

    if not conversation_repo.try_acquire_conversation_lock(conv_id):
        return {
            "error": "이전 질문의 답변을 생성하고 있습니다. 잠시만 기다려 주세요.",
            "busy": True,
            "conversationId": conv_id,
        }

    trace_token = start_turn_trace(message)
    cooldown_token = reset_turn_cooldowns()
    try:
        context = deepcopy(conversation.get("context") or {})
        if client_context:
            filtered_client = {k: v for k, v in client_context.items() if k != INDUSTRY_FOCUS}
            context.update(deepcopy(filtered_client))

        prior_messages = list(conversation.get("messages") or [])
        memory = get_agent_memory(context)
        history = format_recent_history(prior_messages)

        had_prior_attachments = bool(context.get("hasUsedAttachment")) or any(
            bool(m.get("attachments")) for m in prior_messages
        )
        reattachment_needed = is_reattachment_needed_query(
            message, bool(runtime_attachments), had_prior_attachments
        )

        user_msg_record = {
            "id": f"msg-user-{uuid4().hex}",
            "role": "user",
            "content": message,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "attachments": deepcopy(attachment_meta_list),
        }

        if runtime_attachments:
            context["hasUsedAttachment"] = True

        # Fast-path: user asks about an attachment from an earlier turn whose raw text was discarded.
        if reattachment_needed:
            answer_text = _REATTACHMENT_GUIDANCE
            intent = "general"
            response_mode = "reattachment_needed"
            suggestions: List[Dict[str, str]] = []
            sources: List[Dict[str, Any]] = []
            canvas_bundle = None
            discovery_result = None
            market_result = None
            gen_meta: Dict[str, Any] = {"provider": "system", "mode": "reattachment_needed"}
            preferred_canvas_tab = "overview"
            open_canvas = False
            record_trace_step(
                stage="agent_plan",
                module="backend.services.agent.engine.run_conversational_turn",
                title="첨부 문서 비보관 정책 안내",
                status="ok",
                summary="이전 턴 첨부 원문 미보관 안내 (외부 API 0회)",
            )
        else:
            # Step 1: Single LLM Conversational Planner (with 4-tier domain boundary policy)
            plan = await plan_turn(
                message,
                history=history,
                memory=memory,
                attachment_meta=attachment_meta_list,
            )
            plan_mode = plan["mode"]
            preferred_canvas_tab = plan.get("preferredCanvasTab") or "overview"
            open_canvas = bool(plan.get("openCanvas"))
            gen_meta = dict(plan.get("generationMeta") or {})

            canvas_bundle = None
            discovery_result = None
            market_result = None
            sources = []
            suggestions = list(plan.get("suggestions") or [])

            if plan_mode != "research":
                # 0 external API calls; preserve prior context & agentMemory untouched!
                answer_text = str(plan.get("directReply") or "").strip()
                intent, response_mode = _derive_intent_and_mode(
                    plan_mode, None, None, None, bool(runtime_attachments)
                )
            else:
                # Step 2: Execute planned deterministic Python tools in parallel
                tool_exec = await execute_tool_calls(plan.get("tools") or [], memory, message)
                tool_results = tool_exec["toolResults"]
                canvas_bundle = tool_exec["canvasBundle"]
                discovery_result = tool_exec["discoveryResult"]
                market_result = tool_exec["marketResult"]
                tool_sources = list(tool_exec["sources"] or [])

                # Collect memory evidence & sources for the referenced companies
                memory_evidence, memory_sources = build_memory_evidence_for_responder(
                    memory,
                    requested_names=plan.get("useMemoryCompanies") or None,
                )
                combined_sources = list(tool_sources)
                seen_sids = {str(s.get("sourceId") or "") for s in combined_sources}
                for msrc in memory_sources:
                    sid = str(msrc.get("sourceId") or "")
                    if sid and sid not in seen_sids:
                        seen_sids.add(sid)
                        combined_sources.append(msrc)

                intent, response_mode = _derive_intent_and_mode(
                    plan_mode, canvas_bundle, discovery_result, market_result, bool(runtime_attachments)
                )

                # Case A: Verified Plan 16/17 discovery presentation (single discover_companies tool)
                if (
                    discovery_result
                    and discovery_result.get("industryPresentation")
                    and len(tool_results) == 1
                ):
                    answer_text = str(discovery_result.get("industryAnswer") or "").strip()
                    sources = list(discovery_result.get("sources") or [])
                    disc_suggestions = list(discovery_result.get("suggestions") or [])
                    if disc_suggestions:
                        suggestions = disc_suggestions
                    if discovery_result.get("generationMeta"):
                        gen_meta = dict(discovery_result["generationMeta"])
                    if discovery_result.get("industryFocus"):
                        context[INDUSTRY_FOCUS] = discovery_result["industryFocus"]
                    if discovery_result.get("pendingAxisChoices"):
                        context["pendingAxisChoices"] = discovery_result["pendingAxisChoices"]

                # Case B: Market summary / brief cards
                elif market_result and len(tool_results) == 1:
                    report = market_result.get("marketSummary") or market_result.get("marketBrief") or {}
                    answer_text = str(report.get("summary") or report.get("headline") or "최신 증시 시황을 정리했습니다.")
                    sources = list(market_result.get("sources") or [])

                # Case C: Grounded conversational responder + 3-rule hallucination guard
                else:
                    # Clear stale industry focus when moving into company/concept research
                    if canvas_bundle and INDUSTRY_FOCUS in context:
                        context.pop(INDUSTRY_FOCUS, None)

                    evidence_blob = _build_evidence_blob(tool_results, memory_evidence, runtime_attachments)
                    grounded_flag = _has_grounded_company_data(tool_results, memory_evidence)

                    resp = await generate_conversational_reply(
                        message,
                        plan=plan,
                        history=history,
                        memory_evidence=memory_evidence,
                        tool_results=tool_results,
                        runtime_attachments=runtime_attachments,
                    )
                    if resp.get("ok"):
                        gen_meta = dict(resp.get("generationMeta") or gen_meta)
                        raw_answer = resp["answer"]
                        if resp.get("suggestions"):
                            suggestions = resp["suggestions"]
                    else:
                        raw_answer = (
                            _deterministic_data_fallback(tool_results)
                            if any(r.get("ok") for r in tool_results)
                            else "지금 AI 응답 생성이 잠시 원활하지 않아요. 잠시 후 다시 질문해 주세요."
                        )

                    # Step 4: 3-Rule Hallucination Guard (max 1 automatic numeric correction retry)
                    t_guard = time.monotonic()
                    guard_res = apply_hallucination_guard(
                        raw_answer,
                        evidence_text=evidence_blob,
                        sources=combined_sources,
                        has_grounded_company_data=grounded_flag,
                    )
                    retried = False
                    if not guard_res["passed"] and resp.get("ok"):
                        retried = True
                        bad_nums = ", ".join(guard_res["ungroundedNumbers"][:6])
                        retry_resp = await generate_conversational_reply(
                            message,
                            plan=plan,
                            history=history,
                            memory_evidence=memory_evidence,
                            tool_results=tool_results,
                            runtime_attachments=runtime_attachments,
                            correction_note=(
                                f"직전 초안에 근거 자료에서 확인되지 않은 수치({bad_nums})가 포함되었습니다. "
                                "제공된 근거 데이터와 세션 메모리에 실제로 존재하는 수치만 사용해 자연스럽게 다시 작성해 주세요."
                            ),
                        )
                        if retry_resp.get("ok"):
                            gen_meta = dict(retry_resp.get("generationMeta") or gen_meta)
                            guard_res = apply_hallucination_guard(
                                retry_resp["answer"],
                                evidence_text=evidence_blob,
                                sources=combined_sources,
                                has_grounded_company_data=grounded_flag,
                            )
                            if retry_resp.get("suggestions"):
                                suggestions = retry_resp["suggestions"]

                    guard_ms = int((time.monotonic() - t_guard) * 1000)
                    answer_text = guard_res["text"]
                    sources = guard_res["sources"]
                    record_trace_step(
                        stage="agent_guard",
                        module="backend.services.agent.guard.apply_hallucination_guard",
                        title="3대 환각 가드 (수치·출처·위생 검증)",
                        status="ok" if guard_res["passed"] else "warning",
                        summary=(
                            "검증 통과 (근거 수치·출처 무결성 확인)"
                            if guard_res["passed"]
                            else f"미확인 수치 경고 {len(guard_res['ungroundedNumbers'])}건"
                        ),
                        detail={
                            "passed": guard_res["passed"],
                            "retried": retried,
                            "ungroundedNumbers": guard_res["ungroundedNumbers"],
                            "verifiedSourceCount": len(sources),
                        },
                        duration_ms=guard_ms,
                    )

        # Update persistent conversation context & agentMemory (never store attachment raw text!)
        context["agentMemory"] = memory
        context["intent"] = intent
        if canvas_bundle and canvas_bundle.get("companies"):
            context["companyIds"] = [str(c.get("id") or "") for c in canvas_bundle["companies"] if c.get("id")]
            context["activeCompanyNames"] = [str(c.get("name") or "") for c in canvas_bundle["companies"] if c.get("name")]
            if canvas_bundle.get("theme") and isinstance(canvas_bundle["theme"], dict):
                context["themeId"] = canvas_bundle["theme"].get("id")
        elif memory.get("activeCompanies") and response_mode not in {"casual", "out_of_scope", "clarify"}:
            context["companyIds"] = [
                str(c.get("id") or "") for c in memory["activeCompanies"][:2] if c.get("id")
            ]
            context["activeCompanyNames"] = [
                str(c.get("name") or "") for c in memory["activeCompanies"][:2] if c.get("name")
            ]

        # Build stored_result for right-hand analysis canvas & /api/export/{resultId}
        companies = list((canvas_bundle or {}).get("companies") or [])
        financials = list((canvas_bundle or {}).get("financials") or [])
        annual_financials = list((canvas_bundle or {}).get("annualFinancials") or [])
        quarterly_financials = list((canvas_bundle or {}).get("quarterlyFinancials") or [])
        price_history = list((canvas_bundle or {}).get("priceHistory") or [])
        financial_summary = (canvas_bundle or {}).get("financialSummary")
        comparison = (canvas_bundle or {}).get("comparison")
        news = list((canvas_bundle or {}).get("news") or [])
        live_quotes = dict((canvas_bundle or {}).get("liveQuotes") or {})
        theme_obj = (canvas_bundle or {}).get("theme")
        if canvas_bundle and canvas_bundle.get("preferredCanvasTab") and preferred_canvas_tab == "overview":
            preferred_canvas_tab = str(canvas_bundle["preferredCanvasTab"])

        canvas_available = bool(
            companies and (financials or annual_financials or quarterly_financials or live_quotes or price_history or comparison)
        )
        result_id = f"res-{uuid4().hex[:12]}" if (canvas_available or market_result or discovery_result) else ""
        stored_result: Optional[Dict[str, Any]] = None
        if result_id:
            stored_result = {
                "resultId": result_id,
                "conversationId": conv_id,
                "sessionId": (session_id or "default-session").strip() or "default-session",
                "question": message,
                "originalQuestion": message,
                "effectiveQuestion": message,
                "intent": intent,
                "canvasAvailable": canvas_available,
                "preferredCanvasTab": preferred_canvas_tab,
                "preferredPricePeriod": "6M",
                "openCanvasByDefault": open_canvas and canvas_available,
                "theme": theme_obj,
                "companies": companies,
                "financials": financials,
                "annualFinancials": annual_financials,
                "quarterlyFinancials": quarterly_financials,
                "priceHistory": price_history,
                "financialSummary": financial_summary,
                "peerFinancials": list((canvas_bundle or {}).get("peerFinancials") or []),
                "peerFinancialSummary": (canvas_bundle or {}).get("peerFinancialSummary"),
                "peerPriceHistory": list((canvas_bundle or {}).get("peerPriceHistory") or []),
                "peerNews": list((canvas_bundle or {}).get("peerNews") or []),
                "primaryNews": list((canvas_bundle or {}).get("primaryNews") or []),
                "displayedNews": [],
                "newsSourceIds": None,
                "responseMode": response_mode,
                "news": news,
                "comparison": comparison,
                "sources": sources,
                "liveQuotes": live_quotes,
                "isLive": bool((canvas_bundle or {}).get("isLive", True)),
                "missingSections": list((canvas_bundle or {}).get("missingSections") or []),
                "collectionIssues": list((canvas_bundle or {}).get("collectionIssues") or []),
                "generationMeta": gen_meta,
                "causalEvidence": [],
                "answerSections": [],
                "suggestions": deepcopy(suggestions),
                "attachments": deepcopy(attachment_meta_list),
                "createdAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
            if market_result:
                if market_result.get("marketSummary"):
                    stored_result["marketSummary"] = market_result["marketSummary"]
                if market_result.get("marketBrief"):
                    stored_result["marketBrief"] = market_result["marketBrief"]
            if canvas_available and companies and memory.get("activeCompanies"):
                primary_ticker = str(companies[0].get("ticker") or "")
                for item in memory["activeCompanies"]:
                    if item.get("ticker") == primary_ticker:
                        item["lastResultId"] = result_id
                        break

        assistant_msg: Dict[str, Any] = {
            "id": f"msg-ai-{uuid4().hex}",
            "role": "assistant",
            "content": answer_text,
            "question": message,
            "originalQuestion": message,
            "effectiveQuestion": message,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "intent": intent,
            "resultId": result_id,
            "canvasAvailable": canvas_available,
            "openCanvasByDefault": open_canvas and canvas_available,
            "preferredCanvasTab": preferred_canvas_tab,
            "theme": theme_obj,
            "companies": companies,
            "comparison": comparison,
            "financials": financials,
            "annualFinancials": annual_financials,
            "quarterlyFinancials": quarterly_financials,
            "priceHistory": price_history,
            "financialSummary": financial_summary,
            "news": news,
            "sources": sources,
            "liveQuotes": live_quotes,
            "isLive": bool((canvas_bundle or {}).get("isLive", True)),
            "missingSections": list((canvas_bundle or {}).get("missingSections") or []),
            "collectionIssues": list((canvas_bundle or {}).get("collectionIssues") or []),
            "generationMeta": gen_meta,
            "causalEvidence": [],
            "answerSections": [],
            "readingBlocks": [],
            "responseMode": response_mode,
            "attachments": deepcopy(attachment_meta_list),
            "suggestions": suggestions,
        }
        if discovery_result and discovery_result.get("industryPresentation"):
            assistant_msg["industryPresentation"] = discovery_result["industryPresentation"]
        if market_result:
            if market_result.get("marketSummary"):
                assistant_msg["marketSummary"] = market_result["marketSummary"]
            if market_result.get("marketBrief"):
                assistant_msg["marketBrief"] = market_result["marketBrief"]

        execution_trace = finish_turn_trace(
            intent=intent,
            response_mode=response_mode,
            effective_question=message,
        )
        if execution_trace is not None:
            assistant_msg["executionTrace"] = execution_trace

        computed_title = compute_conversation_title(
            intent=intent,
            first_question=message,
            theme=theme_obj,
            companies=companies,
        )

        try:
            await conversation_repo.commit_turn(
                conv_id,
                messages=[user_msg_record, assistant_msg],
                next_context=context,
                title_candidate=computed_title,
                result=stored_result,
                result_repo=analysis_result_repo,
                session_id=session_id,
            )
        except TurnPersistenceError:
            return {"error": "대화를 저장하지 못했어요. 잠시 후 다시 보내 주세요.", "conversationId": conv_id}

        updated_conv = await conversation_repo.get_or_create_conversation(conv_id, session_id=session_id)
        return {
            "conversationId": conv_id,
            "context": updated_conv["context"],
            "message": assistant_msg,
            "result": stored_result,
        }
    finally:
        restore_turn_cooldowns(cooldown_token)
        reset_turn_trace(trace_token)
        conversation_repo.release_conversation_lock(conv_id)
