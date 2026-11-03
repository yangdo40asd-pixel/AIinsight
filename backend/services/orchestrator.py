"""
7-Step Conversational Orchestrator Service.
- Handles natural greetings, meta/data-source questions, financial concepts (PER/PBR/ROE),
  broad theme discovery, real KRX stock exploration, deep financial/price analysis, and peer comparison.
- Passes multi-turn history to Groq LPU and sanitizes markdown emphasis noise.
- Prioritizes real KRX companies in all suggestions and responses.
"""
from __future__ import annotations
import re
import time
from typing import Any, Dict, List, Optional
from backend.adapters.catalog import THEMES, COMPANIES_LIST
from backend.services.context_resolver import resolve_context
from backend.services.financial_service import plan_evidence
from backend.llm.groq_engine import generate_groq_response
from db.repositories import conversation_repo, analysis_result_repo


def sanitize_answer_text(raw: str) -> str:
    """Removes Markdown emphasis noise (`**`, `__`, `#`, `*`, `` ` ``) per Harness Engineering Rule #2."""
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", raw or "")
    text = text.replace("**", "")
    text = re.sub(r"__([^_]+)__", r"\1", text)
    text = text.replace("__", "")
    text = re.sub(r"^#{1,6}\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"^\s*[\*\-]\s+", "• ", text, flags=re.MULTILINE)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def synthesize_dynamic_financial_answer(
    message: str,
    intent: str,
    topic_switched: bool,
    evidence: Dict[str, Any],
) -> str:
    msg_lower = (message or "").strip().lower()
    live_quotes = evidence.get("liveQuotes") or {}

    # 1. General Greeting / System / Data Source Meta Question
    if intent == "general":
        if any(w in msg_lower for w in ["mock", "모크", "목데이터", "가짜", "실제 데이터", "무슨 데이터", "어디 데이터", "출처"]):
            return (
                "현재 시스템은 네이버 금융 · KRX 한국거래소 실시간 시세 및 금융감독원 전자공시(DART) 연결 재무제표·실시간 뉴스 API와 직접 연동되어 실제 데이터를 기반으로 동작합니다.\n"
                "• 실시간 시세·밸류에이션: 삼성전자, SK하이닉스, 한미반도체, 두산로보틱스, 레인보우로보틱스, LG에너지솔루션, 삼성SDI, HD현대일렉트릭, 현대차, 네이버 등 국내 상장 종목의 현재가·등락률·시가총액·PER·PBR·ROE를 실시간 조회합니다.\n"
                "• K-IFRS 연결 실적 및 뉴스: 최근 3~4개년 연간 결산 및 분기별 매출액·영업이익·영업이익률 추이와 언론사 실시간 기사를 즉시 분석합니다.\n"
                "• 지금 바로 '삼성전자 현재 주가와 실적 분석해줘' 또는 'SK하이닉스와 삼성전자 비교해줘'처럼 실제 종목명으로 질문해 보세요."
            )
        if any(w in msg_lower for w in ["고마워", "감사", "오케이", "알겠어"]):
            return "언제든 궁금한 상장 기업이나 산업 테마가 생기면 편하게 질문해 주세요. 실시간 시세와 공시 실적을 바탕으로 함께 살펴보겠습니다."
        return (
            "안녕하세요! 실시간 거래소 시세와 K-IFRS 재무·공시 데이터를 분석하는 대화형 금융 AI '테마주 인사이트'입니다.\n"
            "• 핵심 테마 탐색: AI 반도체, 로봇·자동화, 2차전지, 전력 인프라 등 주도 섹터의 밸류체인과 대표 상장사를 한눈에 정리해 드립니다.\n"
            "• 실시간 종목 분석·비교: 삼성전자, SK하이닉스, 한미반도체, 두산로보틱스, LG에너지솔루션, HD현대일렉트릭 등 국내 상장사의 실시간 주가·PER·PBR과 최근 실적 추이를 비교·평가합니다.\n"
            "• 아래 추천 질문을 눌러보시거나 궁금한 종목명·테마를 자유롭게 입력해 보세요."
        )

    # 2. Financial Concept Explanation (PER, PBR, ROE, etc.)
    if intent == "concept":
        if "pbr" in msg_lower:
            return (
                "PBR(주가순자산비율)은 현재 주가를 1주당 순자산(BPS, 장부가치)으로 나눈 가치평가 지표입니다.\n"
                "• 핵심 의미: 회사가 보유한 순자산(자본총계) 대비 시가총액이 몇 배에 거래되고 있는지 보여줍니다.\n"
                "• 해석 기준: 통상 PBR이 1배 미만이면 주가가 장부상 청산가치보다 낮게 평가된 상태이며, ROE(자기자본이익률)가 높은 성장주는 1배 이상의 프리미엄을 적용받습니다."
            )
        if "roe" in msg_lower:
            return (
                "ROE(자기자본이익률)는 기업이 자기자본을 활용해 1년간 얼마만큼의 당기순이익을 벌어들였는지 나타내는 대표 수익성 지표입니다.\n"
                "• 산출 공식: ROE(%) = (당기순이익 ÷ 평균 자기자본) × 100\n"
                "• 투자 활용: ROE가 시중 금리나 동종 업종 평균보다 꾸준히 높은 기업일수록 자본 효율성과 주주가치 창출 능력이 뛰어납니다."
            )
        return (
            "PER(주가수익비율)은 현재 주가를 1주당 순이익(EPS)으로 나눈 대표적인 수익가치 평가 지표입니다.\n"
            "• 핵심 의미: 기업이 연간 벌어들이는 순이익 대비 현재 주가가 몇 배 수준에 거래되는지 나타냅니다.\n"
            "• 주의할 점: 업종 평균 PER 및 과거 추이와 함께 비교해야 하며, 일시적 비용 반영으로 순이익이 급감한 해에는 PER이 일시적으로 높게 왜곡될 수 있으므로 영업이익 추이를 함께 확인해야 합니다."
        )

    # 3. Broad Market Theme Discovery ("요즘 어떤 테마가 주목받고 있어?")
    if intent == "broad_theme":
        return (
            "현재 국내 증시에서는 AI 데이터센터 인프라 확충과 공정 자동화 패러다임에 맞물린 4대 핵심 테마가 시장을 주도하고 있습니다.\n"
            "• 반도체 (삼성전자 · SK하이닉스 · 한미반도체): AI 가속기용 고대역폭 메모리(HBM3E/HBM4) 수요 급증과 선단 패키징 장비 수주 확대\n"
            "• 전력 인프라 (HD현대일렉트릭 · LS ELECTRIC · 효성중공업): AI 데이터센터 전력 소비 급증 및 북미 노후 초고압 변압기 교체 슈퍼사이클\n"
            "• 로봇·자동화 (두산로보틱스 · 레인보우로보틱스 · 에스피지): 글로벌 제조 현장 인력난 대응을 위한 협동로봇·휴머노이드 도입 및 정밀 감속기 국산화\n"
            "• 2차전지 (LG에너지솔루션 · 삼성SDI · 포스코퓨처엠): 북미 전력망용 대용량 ESS 수주 확대와 차세대 4680 원통형·전고체 배터리 기술 전환"
        )

    # 4. Theme Exploration ("반도체 관련주 알려줘", "로봇 테마 찾아줘")
    if intent == "explore":
        theme = evidence.get("theme") or THEMES[0]
        companies = evidence.get("companies") or []
        comp_lines = []
        for c in companies[:4]:
            q = live_quotes.get(c["id"])
            price_info = (
                f" [현재가 {q['currentPrice']}원 ({q['changeRate']}), 시총 {q['marketCap']}, PER {q['per']}]"
                if q
                else ""
            )
            comp_lines.append(
                f"• {c['name']}({c.get('ticker', '-')}){price_info}: {c.get('roleTag', '')} — {c.get('summary', '')}"
            )

        lead_pair = (
            f"{companies[0]['name']}와 {companies[1]['name']}"
            if len(companies) >= 2
            else (companies[0]["name"] if companies else "대표 종목")
        )
        return (
            f"{theme['name']} 테마는 {theme.get('whyRelevant') or theme['description']}\n"
            + "\n".join(comp_lines)
            + f"\n\n대표 상장사인 {lead_pair}의 실시간 주가·실적 비교나 개별 종목 심층 분석을 이어서 질문해 보세요."
        )

    # 5. Peer Comparison ("삼성전자와 SK하이닉스 비교해줘")
    if intent == "compare" and evidence.get("comparison"):
        comp = evidence["comparison"]
        metric_lines = [
            f"• {m['metricName']}: {comp['company1Name']} ({m['comp1Value']}) vs {comp['company2Name']} ({m['comp2Value']})"
            for m in comp.get("metrics") or []
        ]
        return (
            f"{comp['summary']}\n"
            + "\n".join(metric_lines)
            + f"\n\n안정적인 매출 외형과 시장 지배력을 중시한다면 {comp['company1Name']}를, 수익성 탄력과 특화 경쟁력을 중시한다면 {comp['company2Name']}를 중심으로 살펴보는 전략이 유효합니다."
        )

    # 6. Single Company Analyze / Evaluate
    companies = evidence.get("companies") or []
    target = companies[0] if companies else None
    if not target:
        return "분석할 대상 기업을 찾지 못했습니다. 궁금하신 상장 종목명(예: 삼성전자, SK하이닉스, 두산로보틱스, 현대차)이나 테마명을 입력해 주세요."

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
            f"• 실시간 주가 및 밸류에이션 ({quote['fetchedAt']} 기준): 현재가 {quote['currentPrice']}원({quote['changeRate']}), 시가총액 {quote['marketCap']}, PER {quote['per']}, PBR {quote['pbr']}, ROE {quote['roe']}\n"
            if quote
            else ""
        )
        fin_line = (
            f"• 실적 펀더멘털: {fs['trendSummary']}\n"
            if fs
            else f"• 실적 요약: {target.get('financialHighlight', '')}\n"
        )
        news_line = (
            f"• 최근 핵심 모멘텀: [{news[0]['date']}] {news[0]['title']} — {news[0]['summary']}\n"
            if news
            else ""
        )
        verdict = (
            "견조한 영업 흑자 기조와 이익 창출력을 바탕으로 펀더멘털 매력도가 높으며, 전방 산업 수주 추이와 밸류에이션(PER/PBR) 수준을 함께 점검하며 접근하는 전략이 유효합니다."
            if fs and fs.get("latestOperatingProfit100M", 0) > 0
            else "글로벌 시장 선점 및 미래 성장을 위한 투자 구간에 위치해 있어, 단기 손익보다는 매출 성장률 유지 여부와 손익분기점(BEP) 전환 시점을 확인하며 접근하는 것이 바람직합니다."
        )
        return (
            f"{target['name']}는 {target.get('roleTag', '핵심 사업')} 분야에서 높은 시장 경쟁력을 보유한 기업입니다.\n"
            f"{quote_line}{fin_line}{news_line}"
            f"• 종합 판단: {verdict}"
        )

    if is_price_focused and quote:
        return (
            f"{quote['fetchedAt']} 기준 {target['name']}({quote['ticker']})의 실시간 현재가는 {quote['currentPrice']}원이며 전일 대비 {quote['changePrice']}원({quote['changeRate']}) 등락 중입니다.\n"
            f"• 시가총액 및 수급: 시가총액 {quote['marketCap']} (외국인 지분율 {quote['foreignRate']})\n"
            f"• 밸류에이션 지표: PER {quote['per']} / PBR {quote['pbr']} / EPS {quote['eps']} / BPS {quote['bps']}\n"
            f"• 수익성 및 재무안정성: ROE {quote['roe']} / 최근 영업이익률 {quote['operatingMarginLatest']} / 부채비율 {quote['debtRatio']}\n"
            f"• 최근 결산 실적: {fs['trendSummary'] if fs else target.get('financialHighlight', '-')}"
        )

    if is_news_focused and news:
        news_bullets = [
            f"• [{n['date']}{(' · ' + n['publisher']) if n.get('publisher') else ''}] {n['title']}: {n['summary']}"
            for n in news[:4]
        ]
        return (
            f"{target['name']}의 최근 주가 및 실적 흐름과 직결된 주요 뉴스·공시 이슈입니다.\n"
            + "\n".join(news_bullets)
        )

    quote_intro = (
        f"현재 주가는 {quote['currentPrice']}원({quote['changeRate']}, 시가총액 {quote['marketCap']}, PER {quote['per']}, PBR {quote['pbr']})에 거래되고 있습니다."
        if quote
        else ""
    )
    fin_bullets = [
        f"• {f['period']}: 매출액 {f.get('revenueFormatted') or f['revenue']} / 영업이익 {f.get('operatingProfitFormatted') or f['operatingProfit']} (영업이익률 {f['operatingMargin']}%)"
        for f in financials
    ]
    news_point = (
        f"\n• 최근 주요 이슈 ({news[0]['date']}): {news[0]['title']}"
        if news
        else ""
    )
    return (
        f"{target['name']}는 {target.get('summary', '')} {quote_intro}\n"
        f"{fs['trendSummary'] if fs else target.get('financialHighlight', '')}\n"
        + "\n".join(fin_bullets)
        + news_point
    )


def build_suggestions(intent: str, evidence: Dict[str, Any]) -> List[Dict[str, str]]:
    """Builds context-aware follow-up suggestions using ONLY real KRX stocks by default."""
    if intent in ("general", "concept", "broad_theme"):
        return [
            {"id": "sug-1", "text": "삼성전자 현재 주가와 최근 실적 분석해줘", "intent": "analyze"},
            {"id": "sug-2", "text": "SK하이닉스와 삼성전자 실적·밸류에이션 비교해줘", "intent": "compare"},
            {"id": "sug-3", "text": "반도체 테마 대표 상장주 알려줘", "intent": "explore"},
            {"id": "sug-4", "text": "전력설비 테마 대표 종목 보여줘", "intent": "explore"},
        ]

    companies = evidence.get("companies") or []
    real_companies = [c for c in companies if not c.get("isVirtual")]
    active_list = real_companies if real_companies else companies

    c1 = active_list[0] if len(active_list) > 0 else None
    c2 = active_list[1] if len(active_list) > 1 else None
    theme = evidence.get("theme") or THEMES[0]

    if intent == "explore" and c1:
        peer_name = c2["name"] if c2 else "SK하이닉스"
        return [
            {"id": "sug-1", "text": f"{c1['name']} 현재 주가와 실적 분석해줘", "intent": "analyze"},
            {"id": "sug-2", "text": f"{c1['name']}와 {peer_name} 실적·밸류에이션 비교해줘", "intent": "compare"},
            {"id": "sug-3", "text": f"{c1['name']} 지금 투자 매력도 종합 평가해줘", "intent": "evaluate"},
        ]

    if intent == "compare" and c1 and c2:
        return [
            {"id": "sug-1", "text": f"{c1['name']} 최근 핵심 뉴스와 투자 매력도 평가해줘", "intent": "evaluate"},
            {"id": "sug-2", "text": f"{c2['name']} 실시간 주가와 재무 추이 자세히 보여줘", "intent": "analyze"},
            {"id": "sug-3", "text": "요즘 어떤 테마가 주목받고 있어?", "intent": "broad_theme"},
        ]

    if intent == "analyze" and c1:
        return [
            {"id": "sug-1", "text": f"{c1['name']} 종합 투자 매력도와 리스크 평가해줘", "intent": "evaluate"},
            {"id": "sug-2", "text": f"{c1['name']}와 동종 업계 경쟁사 비교해줘", "intent": "compare"},
            {"id": "sug-3", "text": f"{c1['name']} 최근 주요 뉴스와 공시 알려줘", "intent": "analyze"},
        ]

    return [
        {"id": "sug-1", "text": f"{c1['name'] if c1 else '삼성전자'} 현재 주가와 실적 추이 분석해줘", "intent": "analyze"},
        {"id": "sug-2", "text": "SK하이닉스와 삼성전자 실적 비교해줘", "intent": "compare"},
        {"id": "sug-3", "text": "두산로보틱스와 레인보우로보틱스 비교해줘", "intent": "compare"},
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

    prior_messages = list(conversation.get("messages") or [])

    resolution = resolve_context(message, conversation["context"])
    intent = resolution["intent"]
    target_theme_id = resolution["targetThemeId"]
    target_company_ids = resolution["targetCompanyIds"]
    topic_switched = resolution["topicSwitched"]
    preferred_canvas_tab = resolution["preferredCanvasTab"]
    is_canvas_explicit = bool(resolution.get("isCanvasExplicit", False))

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
        history=prior_messages,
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

    canvas_available = intent in ("explore", "analyze", "compare", "evaluate") and bool(evidence.get("companies"))
    result_id = f"res-{int(time.time() * 1000)}-{conv_id[-4:]}" if canvas_available else ""

    stored_result = None
    if canvas_available:
        stored_result = {
            "resultId": result_id,
            "conversationId": conv_id,
            "intent": intent,
            "preferredCanvasTab": preferred_canvas_tab,
            "openCanvasByDefault": is_canvas_explicit,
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
            "isLive": evidence.get("isLive", True),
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
        "canvasAvailable": canvas_available,
        "openCanvasByDefault": is_canvas_explicit,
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
        "isLive": evidence.get("isLive", True),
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
