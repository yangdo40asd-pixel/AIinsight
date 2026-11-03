"""
7-Step Conversational Orchestrator Service.
Ports `server/orchestration/chatOrchestrator.ts` to Python:
1. User Question -> 2. Context Retrieval -> 3. Intent & Execution Plan ->
4. Financial & News Data Fetch -> 5. Groq LLM / Rule Engine Synthesis ->
6. Persistence & Evidence Linking -> 7. UI Payload & Suggestions Output.
"""
from __future__ import annotations
import re
import time
from typing import Any, Dict, List, Optional
from backend.services.context_resolver import resolve_context
from backend.services.financial_service import plan_evidence
from backend.llm.groq_engine import generate_groq_response
from db.repositories import conversation_repo, analysis_result_repo


def sanitize_answer_text(raw: str) -> str:
    """Removes Markdown emphasis noise (`**`, `__`, `#`, `*`) per Harness Engineering Rule #2."""
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", raw or "")
    text = re.sub(r"__([^_]+)__", r"\1", text)
    text = re.sub(r"^#{1,6}\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\*\s+", "- ", text, flags=re.MULTILINE)
    return text.strip()


def synthesize_dynamic_financial_answer(
    message: str,
    intent: str,
    topic_switched: bool,
    evidence: Dict[str, Any],
) -> str:
    prefix = (
        f"[주제 전환: {evidence['theme']['name']}]\n"
        if topic_switched and evidence.get("theme")
        else ""
    )
    msg_lower = (message or "").lower()
    live_quotes = evidence.get("liveQuotes") or {}

    if intent == "explore":
        theme = evidence["theme"]
        companies = evidence.get("companies") or []
        real_stocks = [c for c in companies if not c["id"].startswith("comp-")]
        comp_lines = []
        for c in companies[:5]:
            q = live_quotes.get(c["id"])
            price_badge = f" [실시간 {q['currentPrice']}원 ({q['changeRate']})]" if q else ""
            comp_lines.append(
                f"- {c['name']}{price_badge}: {c['SelectReason']} ({c['financialHighlight']})"
            )

        lead_pair = (
            f"{real_stocks[0]['name']}와 {real_stocks[1]['name']}"
            if len(real_stocks) >= 2
            else f"{companies[0]['name']}와 {companies[1]['name']}"
        )
        return (
            f"{prefix}{theme['name']} 테마의 핵심 밸류체인과 대표 종목을 정리해 드립니다.\n\n"
            f"{theme['description']}\n\n"
            f"[주요 분석 대상 종목]\n"
            + "\n".join(comp_lines)
            + f"\n\n대표 종목인 {lead_pair}의 실시간 주가·실적 비교나 개별 종목 심층 분석을 이어서 질문해 보세요."
        )

    if intent == "compare" and evidence.get("comparison"):
        comp = evidence["comparison"]
        metric_lines = [
            f"- {m['metricName']}: {comp['company1Name']} ({m['comp1Value']}) vs {comp['company2Name']} ({m['comp2Value']})"
            for m in comp.get("metrics") or []
        ]
        return (
            f"{prefix}[{comp['company1Name']} vs {comp['company2Name']} 핵심 비교 분석]\n"
            f"{comp['summary']}\n\n"
            f"[핵심 지표 비교]\n"
            + "\n".join(metric_lines)
            + f"\n\n결론적으로 안정적인 외형 규모와 시장 지배력을 중시한다면 {comp['company1Name']}를, "
            f"특화 공정 레버리지와 수익성 탄력을 중시한다면 {comp['company2Name']}를 중심으로 살펴보는 전략이 유효합니다."
        )

    companies = evidence.get("companies") or []
    target = companies[0] if companies else None
    if not target:
        return "분석할 대상 기업을 찾지 못했습니다. 종목명이나 테마명을 포함해 질문해 주세요."

    quote = live_quotes.get(target["id"])
    fs = evidence.get("financialSummary")
    financials = evidence.get("financials") or []
    news = evidence.get("news") or []

    is_price_focused = any(
        w in msg_lower
        for w in ["주가", "시세", "현재가", "얼마", "시가총액", "시총", "per", "pbr", "벨류", "밸류", "등락"]
    )
    is_news_focused = any(
        w in msg_lower for w in ["뉴스", "기사", "이슈", "공시", "수주", "소식", "모멘텀"]
    )

    if intent == "evaluate":
        quote_line = (
            f"- 실시간 주가 및 밸류에이션 ({quote['fetchedAt']} 기준): 현재가 {quote['currentPrice']}원 "
            f"({quote['changeRate']}), 시가총액 {quote['marketCap']}, PER {quote['per']}, PBR {quote['pbr']}, ROE {quote['roe']}\n"
            if quote
            else ""
        )
        fin_line = (
            f"- 실적 펀더멘털: {fs['trendSummary']} (기간 매출 성장률 {'+' if fs['revenueGrowthRate'] > 0 else ''}{fs['revenueGrowthRate']}%, "
            f"영업이익률 {fs['latestOperatingMargin']}%)\n"
            if fs
            else f"- 실적 요약: {target['financialHighlight']}\n"
        )
        news_line = (
            f"- 핵심 모멘텀: {news[0]['title']} ({news[0]['date']}) — {news[0]['summary']}\n"
            if news
            else ""
        )
        verdict = (
            "견고한 흑자 기조와 이익률을 바탕으로 펀더멘털 매력도가 높으나, 전방 설비투자 사이클 및 밸류에이션 부담 여부를 함께 점검해야 합니다."
            if fs and fs["latestOperatingMargin"] >= 8
            else "미래 성장 동력 확보를 위한 투자 구간에 위치해 있어, 단기 밸류에이션보다는 수주 잔고의 실제 매출 전환 속도와 손익분기점(BEP) 돌파 시점을 확인하며 접근하는 것이 바람직합니다."
        )
        return (
            f"{prefix}[{target['name']} 종합 투자 평가]\n"
            f"{target['name']}는 {target['SelectReason']}에서 핵심적인 경쟁력을 보유한 기업입니다.\n\n"
            f"{quote_line}{fin_line}{news_line}\n"
            f"[종합 의견]\n{verdict}"
        )

    if is_price_focused and quote:
        return (
            f"{prefix}[{target['name']}({quote['ticker']}) 실시간 주가 및 투자지표]\n"
            f"{quote['fetchedAt']} 기준 {target['name']}의 현재가는 {quote['currentPrice']}원이며, "
            f"전일 대비 {quote['changePrice']}원 ({quote['changeRate']}) 등락 중입니다.\n\n"
            f"- 시가총액: {quote['marketCap']} (외국인 지분율 {quote['foreignRate']})\n"
            f"- 밸류에이션: PER {quote['per']} / PBR {quote['pbr']} / EPS {quote['eps']} / BPS {quote['bps']}\n"
            f"- 수익성·안정성: ROE {quote['roe']} / 최근 영업이익률 {quote['operatingMarginLatest']} / 부채비율 {quote['debtRatio']}\n"
            f"- 최근 결산 실적: {fs['trendSummary'] if fs else target['financialHighlight']}"
        )

    if is_news_focused and news:
        news_bullets = [
            f"- [{n['date']}{(' · ' + n['publisher']) if n.get('publisher') else ''}] {n['title']}: {n['summary']}"
            for n in news
        ]
        return (
            f"{prefix}[{target['name']} 최근 핵심 뉴스 및 공시 분석]\n"
            f"{target['name']}의 주가 및 실적에 영향을 미치는 최근 주요 이슈입니다.\n\n"
            + "\n".join(news_bullets)
            + f"\n\n위 모멘텀은 {target['SelectReason']} 수요 확대와 직결되어 있으며, 향후 분기 실적({fs['latestPeriod'] if fs else '최근 결산'} 영업이익률 {fs['latestOperatingMargin'] if fs else '-'}%)의 추가 개선 여부를 결정짓는 핵심 변수입니다."
        )

    quote_intro = (
        f"현재 주가는 {quote['currentPrice']}원({quote['changeRate']}, 시가총액 {quote['marketCap']}, PER {quote['per']}, PBR {quote['pbr']})에 거래되고 있습니다. "
        if quote
        else ""
    )
    fin_bullets = [
        f"- {f['period']}: 매출액 {f['revenue']}조 원 / 영업이익 {f['operatingProfit']}조 원 (영업이익률 {f['operatingMargin']}%)"
        for f in financials
    ]
    news_point = (
        f"\n\n[최근 핵심 이슈]\n- {news[0]['title']} ({news[0]['date']}): {news[0]['summary']}"
        if news
        else ""
    )
    return (
        f"{prefix}[{target['name']} 실적·재무 및 주가 종합 분석]\n"
        f"{target['name']}는 {target['summary']} {quote_intro}\n"
        f"{fs['trendSummary'] if fs else target['financialHighlight']}\n\n"
        f"[연도별 실적 추이]\n"
        + "\n".join(fin_bullets)
        + news_point
    )


def build_suggestions(intent: str, evidence: Dict[str, Any]) -> List[Dict[str, str]]:
    companies = evidence.get("companies") or []
    c1 = companies[0] if len(companies) > 0 else None
    c2 = companies[1] if len(companies) > 1 else None
    theme = evidence.get("theme") or {"id": "semiconductor", "name": "AI 반도체"}

    if intent == "explore" and c1 and c2:
        real_stocks = [c for c in companies if not c["id"].startswith("comp-")]
        r1 = real_stocks[0] if len(real_stocks) > 0 else c1
        r2 = real_stocks[1] if len(real_stocks) > 1 else c2
        return [
            {"id": "sug-1", "text": f"{r1['name']} 현재 주가와 실적 분석해줘", "intent": "analyze"},
            {"id": "sug-2", "text": f"{r1['name']}와 {r2['name']} 실적·밸류에이션 비교해줘", "intent": "compare"},
            {"id": "sug-3", "text": f"{r1['name']} 지금 투자 매력도 종합 평가해줘", "intent": "evaluate"},
        ]

    if intent == "compare" and c1 and c2:
        return [
            {"id": "sug-1", "text": f"{c1['name']} 최근 핵심 뉴스와 투자 매력도 평가해줘", "intent": "evaluate"},
            {"id": "sug-2", "text": f"{c2['name']} 실시간 주가와 재무 추이 자세히 보여줘", "intent": "analyze"},
            {"id": "sug-3", "text": "전력설비 테마 대표 종목 보여줘", "intent": "explore"},
        ]

    if intent == "analyze" and c1:
        return [
            {"id": "sug-1", "text": f"{c1['name']} 종합 투자 매력도와 리스크 평가해줘", "intent": "evaluate"},
            {"id": "sug-2", "text": f"{c1['name']}와 동종 업계 경쟁사 비교해줘", "intent": "compare"},
            {"id": "sug-3", "text": f"{theme['name']} 테마 전체 종목 다시 보기", "intent": "explore"},
        ]

    return [
        {"id": "sug-1", "text": f"{c1['name'] if c1 else '삼성전자'} 최근 3년 매출·영업이익 추이 분석해줘", "intent": "analyze"},
        {"id": "sug-2", "text": "SK하이닉스와 삼성전자 실적 비교해줘", "intent": "compare"},
        {"id": "sug-3", "text": "휴머노이드 로봇 테마 관련주 알려줘", "intent": "explore"},
    ]


async def process_chat_message(
    message: str,
    conversation_id: Optional[str] = None,
    client_context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    conversation = await conversation_repo.get_or_create_conversation(conversation_id)
    conv_id = conversation["id"]

    if client_context:
        await conversation_repo.update_context(conv_id, client_context)
        conversation = await conversation_repo.get_or_create_conversation(conv_id)

    resolution = resolve_context(message, conversation["context"])
    intent = resolution["intent"]
    target_theme_id = resolution["targetThemeId"]
    target_company_ids = resolution["targetCompanyIds"]
    topic_switched = resolution["topicSwitched"]
    preferred_canvas_tab = resolution["preferredCanvasTab"]

    await conversation_repo.update_context(conv_id, resolution["nextContext"])

    user_msg_id = f"msg-user-{int(time.time() * 1000)}"
    await conversation_repo.append_message(
        conv_id,
        {
            "id": user_msg_id,
            "role": "user",
            "content": message,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        },
    )

    evidence = await plan_evidence(intent, target_theme_id, target_company_ids)

    groq_out = await generate_groq_response(
        user_message=message,
        intent=intent,
        topic_switched=topic_switched,
        evidence=evidence,
    )

    if groq_out and groq_out.get("text"):
        raw_answer = groq_out["text"]
    else:
        raw_answer = synthesize_dynamic_financial_answer(
            message=message,
            intent=intent,
            topic_switched=topic_switched,
            evidence=evidence,
        )

    answer_text = sanitize_answer_text(raw_answer)

    result_id = f"res-{int(time.time() * 1000)}-{conv_id[-4:]}"
    stored_result = {
        "resultId": result_id,
        "conversationId": conv_id,
        "intent": intent,
        "preferredCanvasTab": preferred_canvas_tab,
        "theme": evidence.get("theme"),
        "companies": evidence.get("companies") or [],
        "financials": evidence.get("financials") or [],
        "annualFinancials": evidence.get("annualFinancials") or [],
        "quarterlyFinancials": evidence.get("quarterlyFinancials") or [],
        "priceHistory": evidence.get("priceHistory") or [],
        "financialSummary": evidence.get("financialSummary"),
        "peerFinancials": evidence.get("peerFinancials") or [],
        "peerFinancialSummary": evidence.get("peerFinancialSummary"),
        "news": evidence.get("news") or [],
        "comparison": evidence.get("comparison"),
        "sources": evidence.get("sources") or [],
        "liveQuotes": evidence.get("liveQuotes") or {},
        "createdAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    await analysis_result_repo.save_result(stored_result)

    suggestions = build_suggestions(intent, evidence)
    assistant_msg = {
        "id": f"msg-ai-{int(time.time() * 1000)}",
        "role": "assistant",
        "content": answer_text,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "intent": intent,
        "resultId": result_id,
        "preferredCanvasTab": preferred_canvas_tab,
        "theme": evidence.get("theme"),
        "companies": evidence.get("companies") or [],
        "comparison": evidence.get("comparison"),
        "financials": evidence.get("financials") or [],
        "annualFinancials": evidence.get("annualFinancials") or [],
        "quarterlyFinancials": evidence.get("quarterlyFinancials") or [],
        "priceHistory": evidence.get("priceHistory") or [],
        "financialSummary": evidence.get("financialSummary"),
        "news": evidence.get("news") or [],
        "sources": evidence.get("sources") or [],
        "liveQuotes": evidence.get("liveQuotes") or {},
        "suggestions": suggestions,
    }
    await conversation_repo.append_message(conv_id, assistant_msg)

    updated_conv = await conversation_repo.get_or_create_conversation(conv_id)
    return {
        "conversationId": conv_id,
        "context": updated_conv["context"],
        "message": assistant_msg,
        "result": stored_result,
    }
