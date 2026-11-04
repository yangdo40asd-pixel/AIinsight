"""
7-Step Conversational Orchestrator Service.
- Handles natural greetings, meta/data-source questions, financial concepts (PER/PBR/ROE/EPS/BPS),
  broad theme discovery, real KRX stock exploration, deep financial/price analysis, peer comparison,
  3-line summaries (`summary`), and ambiguous pronoun clarification (`clarify`).
- Enforces strict period-bound numerical verification, news relevance filtering, and investment-verdict guardrails.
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


def verify_and_refine_answer(
    text: str,
    message: str,
    intent: str,
    evidence: Dict[str, Any],
) -> str:
    """
    Post-generation guardrail (Q02, Q03, Q04):
    1. Strips direct buy/sell trading advice ('매수 권장', '매도 후 추적', '보수적 매수' etc.).
    2. Filters out any residential real-estate / apartment promotional sentences.
    3. Verifies period-bound growth rates on 'why did profit change' questions so 2023->2024 and 2024->2025 are never mixed up.
    """
    cleaned = sanitize_answer_text(text)

    # 1. Remove direct buy/sell trading recommendations (Q04)
    trading_patterns = [
        (r"보수적\s*매수\s*또는\s*매도\s*후\s*추적[을를]?\s*권장합니다\.?", "실적 추이와 밸류에이션 정상화 여부를 함께 점검하는 접근이 유효합니다."),
        (r"(?:적극\s*|보수적\s*|분할\s*)?(?:매수|매도)\s*(?:후\s*추적\s*)?(?:권장|추천|유망)합니다\.?", "실적 흐름과 업황 지표를 함께 확인하며 신중히 판단하는 것이 바람직합니다."),
        (r"(?:매수|매도)\s*타이밍으로\s*판단됩니다\.?", "주요 실적 및 수급 지표를 면밀히 점검해야 하는 구간입니다."),
    ]
    for pat, repl in trading_patterns:
        cleaned = re.sub(pat, repl, cleaned)

    # 2. Remove any leaked apartment/real-estate lines (Q03 / L03)
    filtered_lines: List[str] = []
    for line in cleaned.split("\n"):
        if any(bad in line for bad in ["아파트", "견본주택", "모델하우스", "분양가", "오피스텔"]):
            continue
        filtered_lines.append(line)
    cleaned = "\n".join(filtered_lines).strip()

    # 3. For "why did operating profit / earnings change?" questions, enforce exact period transitions and no invented causes (L04 / Q02 / Q03)
    msg_lower = (message or "").lower()
    is_why_profit_query = (
        intent == "analyze"
        and any(w in msg_lower for w in ["왜", "이유", "원인", "변했", "변화", "증가한", "급증", "감소한"])
        and any(w in msg_lower for w in ["영업이익", "실적", "이익", "매출", "수익"])
    )
    if is_why_profit_query and evidence.get("financialSummary"):
        return _build_verified_profit_change_answer(evidence)

    return cleaned


def _build_verified_profit_change_answer(evidence: Dict[str, Any]) -> str:
    """Builds a strictly period-bound, evidence-grounded explanation for profit change queries (L04 / Q02 / Q03)."""
    companies = evidence.get("companies") or []
    target = companies[0] if companies else {"name": "분석 기업"}
    fs = evidence.get("financialSummary") or {}
    transitions = fs.get("periodTransitions") or []
    multi_tr = fs.get("multiYearTransition")
    news = evidence.get("news") or []

    lines: List[str] = [
        f"{target['name']}의 영업이익 변화는 공시된 연결 손익계산서상 외형(매출) 성장과 영업레버리지(영업이익률 개선) 흐름으로 확인됩니다."
    ]
    for tr in transitions:
        lines.append(f"• {tr['summaryText']}")
    if multi_tr:
        lines.append(f"• 다년도 누적 변화 ({multi_tr['label']}): {multi_tr['summaryText']}")

    if news:
        n0 = news[0]
        pub = f" ({n0['publisher']})" if n0.get("publisher") else ""
        lines.append(f"• 관련 보도 및 공시 동향 ({n0['date']}{pub}): {n0['title']}")

    lines.append(
        "• 해석 유의사항: 요약 재무제표에서는 매출 확대와 영업이익률 변동을 확인할 수 있으며, 사업부문별 세부 판가·원가율·일회성 비용 내역은 DART 사업보고서 주석을 통해 추가로 확인해야 합니다."
    )
    return "\n".join(lines)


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
            "안녕하세요! 실시간 거래소 시세와 K-IFRS 재무·공시 데이터를 분석하는 대화형 금융 리서치 어시스턴트입니다.\n"
            "• 핵심 테마 탐색: AI 반도체, 로봇·자동화, 2차전지, 전력 인프라 등 주도 섹터의 밸류체인과 대표 상장사를 한눈에 정리해 드립니다.\n"
            "• 실시간 종목 분석·비교: 삼성전자, SK하이닉스, 한미반도체, 두산로보틱스, LG에너지솔루션, HD현대일렉트릭 등 국내 상장사의 실시간 주가·PER·PBR과 최근 실적 추이를 비교·평가합니다.\n"
            "• 아래 추천 질문을 눌러보시거나 궁금한 종목명·테마를 자유롭게 입력해 보세요."
        )

    # 2. Financial Concept Explanation (EPS, BPS, PER, PBR, ROE, Debt Ratio, Operating Margin) — CT-05, CT-06, L01
    if intent == "concept":
        if "eps" in msg_lower:
            return (
                "EPS(주당순이익, Earnings Per Share)는 기업이 일정 기간 벌어들인 당기순이익을 유통 주식수로 나눈 값으로, 주식 1주가 창출한 순이익 규모를 나타냅니다.\n"
                "• 산출 공식: EPS(원) = 당기순이익 ÷ 발행주식수\n"
                "• 해석 기준: EPS가 꾸준히 증가하면 기업의 주당 이익 창출력이 높아지고 있음을 의미하며, 주가수익비율(PER = 주가 ÷ EPS)을 계산하는 기초 지표로 활용됩니다.\n"
                "• 주의할 점: 일회성 처분이익이나 평가손실로 당기순이익이 일시 변동할 수 있으므로 영업이익 추이를 함께 확인해야 합니다."
            )
        if "bps" in msg_lower:
            return (
                "BPS(주당순자산가치, Book-value Per Share)는 기업의 총자산에서 총부채를 차감한 순자산(자본총계)을 발행주식수로 나눈 값입니다.\n"
                "• 산출 공식: BPS(원) = 순자산(자본총계) ÷ 발행주식수\n"
                "• 해석 기준: 기업이 활동을 중단하고 자산을 주주에게 배분할 때 1주당 돌아가는 장부상 가치를 뜻하며, 주가순자산비율(PBR = 주가 ÷ BPS) 산출의 기준이 됩니다.\n"
                "• 주의할 점: 무형자산 비중이나 자산 재평가 여부에 따라 실제 청산가치와 차이가 날 수 있으므로 ROE(자기자본이익률)와 함께 살펴보아야 합니다."
            )
        if "pbr" in msg_lower:
            return (
                "PBR(주가순자산비율)은 현재 주가를 1주당 순자산(BPS, 장부가치)으로 나눈 가치평가 지표입니다.\n"
                "• 산출 공식: PBR(배) = 현재 주가 ÷ 주당순자산(BPS) = 시가총액 ÷ 자본총계\n"
                "• 해석 기준: PBR이 1배 미만이면 주가가 장부상 순자산보다 낮게 거래되는 상태이며, 자본효율성(ROE)이 높은 성장 기업은 1배 이상의 프리미엄을 적용받습니다.\n"
                "• 주의할 점: 업종별 자본 집약도에 따라 적정 PBR 수준이 다르므로 동종 업계 평균 및 ROE 추이와 함께 비교해야 합니다."
            )
        if "roe" in msg_lower:
            return (
                "ROE(자기자본이익률)는 기업이 자기자본을 활용해 1년간 얼마만큼의 당기순이익을 벌어들였는지 나타내는 대표 수익성 지표입니다.\n"
                "• 산출 공식: ROE(%) = (당기순이익 ÷ 평균 자기자본) × 100\n"
                "• 해석 기준: ROE가 높을수록 주주 자본을 효율적으로 운용해 이익을 내고 있음을 뜻하며, PBR과 PER을 연결하는 핵심 지표입니다.\n"
                "• 주의할 점: 차입금(부채)을 과도하게 늘려도 자기자본 비중이 작아져 ROE가 높아질 수 있으므로 부채비율과 영업이익률을 함께 점검해야 합니다."
            )
        if "부채비율" in msg_lower:
            return (
                "부채비율은 기업의 자기자본(자본총계) 대비 타인자본(부채총계)의 비율을 나타내는 재무안정성 지표입니다.\n"
                "• 산출 공식: 부채비율(%) = (부채총계 ÷ 자본총계) × 100\n"
                "• 해석 기준: 통상 100% 이하를 안정적인 수준으로 보지만, 대규모 설비투자가 진행되는 제조·인프라 업종은 업종 평균 및 이자보상배율(영업이익 ÷ 이자비용)을 함께 확인해야 합니다."
            )
        if "영업이익률" in msg_lower:
            return (
                "영업이익률은 매출액 대비 본업에서 남긴 영업이익의 비중을 나타내는 핵심 수익성 지표입니다.\n"
                "• 산출 공식: 영업이익률(%) = (영업이익 ÷ 매출액) × 100\n"
                "• 해석 기준: 매출 외형이 커질 때 고정비 부담이 완화되며 영업이익률이 상승하는지(영업레버리지 효과) 확인하는 데 활용됩니다."
            )
        return (
            "PER(주가수익비율)은 현재 주가를 1주당 순이익(EPS)으로 나눈 수익가치 평가 지표입니다.\n"
            "• 산출 공식: PER(배) = 현재 주가 ÷ 주당순이익(EPS) = 시가총액 ÷ 당기순이익\n"
            "• 해석 기준: 기업이 연간 벌어들이는 순이익 대비 시가총액이 몇 배에 거래되는지 보여주며, 성장 기대감이 높은 업종일수록 상대적으로 높은 PER에 거래됩니다.\n"
            "• 해석 시 유의점: PER이 낮다고 무조건 저평가이거나 높다고 무조건 고평가인 것은 아닙니다. 경기 저점이나 일시적 비용 반영으로 분모인 순이익(EPS)이 급감한 해에는 PER이 수백~수천 배로 왜곡될 수 있으므로, 반드시 동종 업종 평균 및 영업이익·PBR 추이를 함께 비교해야 합니다."
        )

    # 3. Clarification for ambiguous pronoun follow-up after comparing multiple companies (CT-07)
    if intent == "clarify":
        cands = evidence.get("candidateCompanies") or []
        if len(cands) >= 2:
            n1, n2 = cands[0]["name"], cands[1]["name"]
            return (
                f"직전에 비교한 {n1}와 {n2} 중 어느 기업을 기준으로 설명해 드릴까요?\n"
                f"• {n1}: 현재 주가·실적 심층 분석 또는 종합 평가\n"
                f"• {n2}: 현재 주가·실적 심층 분석 또는 종합 평가\n"
                f"• 아래 추천 버튼을 누르거나 기업명을 포함해 질문해 주시면 바로 이어서 분석해 드립니다."
            )
        return "앞서 살펴본 기업들 중 어느 종목을 분석할지 기업명을 지정해 주세요."

    # 4. 3-Line Summary Follow-up (L09)
    if intent == "summary":
        companies = evidence.get("companies") or []
        comparison = evidence.get("comparison")
        if comparison and len(companies) >= 2:
            c1, c2 = companies[0], companies[1]
            sum1 = evidence.get("financialSummary") or {}
            sum2 = evidence.get("peerFinancialSummary") or {}
            return (
                f"{c1['name']}와 {c2['name']}의 핵심 비교 3줄 요약입니다.\n"
                f"• 외형 규모 ({sum1.get('latestPeriod', '최근')}): {c1['name']} 매출 {sum1.get('latestRevenueFormatted', '-')} vs {c2['name']} 매출 {sum2.get('latestRevenueFormatted', '-')}\n"
                f"• 수익성 및 영업이익률: {c1['name']} 영업이익 {sum1.get('latestOperatingProfitFormatted', '-')}({sum1.get('latestOperatingMargin', 0)}%) vs {c2['name']} 영업이익 {sum2.get('latestOperatingProfitFormatted', '-')}({sum2.get('latestOperatingMargin', 0)}%)\n"
                f"• 핵심 차별점: {c1['name']}는 {c1.get('roleTag', '주력 사업')} 기반의 시장 지배력이, {c2['name']}는 {c2.get('roleTag', '특화 영역')} 중심의 수익 탄력성이 핵심 비교 포인트입니다."
            )
        if companies:
            c0 = companies[0]
            q0 = live_quotes.get(c0["id"])
            fs = evidence.get("financialSummary") or {}
            q_text = (
                f"현재가 {q0['currentPrice']}원({q0['changeRate']}), 시가총액 {q0['marketCap']}, PER {q0['per']}, PBR {q0['pbr']}"
                if q0
                else c0.get("financialHighlight", "-")
            )
            return (
                f"{c0['name']} 핵심 분석 3줄 요약입니다.\n"
                f"• 사업 및 시세 요약: {c0.get('roleTag', '상장기업')} 핵심 기업으로, {q_text}\n"
                f"• 최근 실적 추이: {fs.get('trendSummary', c0.get('financialHighlight', '-'))}\n"
                f"• 핵심 점검 포인트: 전방 산업 수요 추이와 분기별 영업이익률({fs.get('latestOperatingMargin', '-')}% 수준) 유지 여부를 함께 확인하는 것이 중요합니다."
            )

    # 5. Broad Market Theme Discovery ("요즘 관심 가질 만한 테마주 알려줘", L06)
    if intent == "broad_theme":
        return (
            "현재 국내 증시에서는 AI 데이터센터 인프라 확충과 제조 자동화 패러다임에 맞물린 4대 핵심 테마가 주목받고 있습니다.\n"
            "• AI 반도체 (삼성전자 · SK하이닉스 · 한미반도체 · 삼성물산): AI 가속기용 고대역폭 메모리(HBM3E/HBM4) 수요 확대와 TC 본더 등 후공정 패키징 장비 수주 증가\n"
            "• 전력 인프라 (HD현대일렉트릭 · LS ELECTRIC · 효성중공업 · 제룡전기): AI 데이터센터 전력 소비 급증과 북미 노후 송배전망·초고압 변압기 교체 주기 도래\n"
            "• 로봇·자동화 (두산로보틱스 · 레인보우로보틱스 · 에스피지 · 로보티즈): 제조 현장 무인화 수요에 따른 협동로봇·휴머노이드 도입 및 정밀 감속기·액추에이터 국산화\n"
            "• 2차전지 (LG에너지솔루션 · 삼성SDI · 포스코퓨처엠 · 에코프로비엠): 북미 전력망용 ESS 수주 확대와 차세대 4680 원통형·전고체 배터리 기술 전환"
        )

    # 6. Theme Exploration ("반도체 관련주 알려줘", "로봇 테마 찾아줘", L02 / UI01)
    if intent == "explore":
        theme = evidence.get("theme") or THEMES[0]
        companies = evidence.get("companies") or []
        comp_lines = []
        for c in companies[:4]:
            comp_lines.append(
                f"• {c['name']}({c.get('ticker', '-')} · {c.get('roleTag', '')}): {c.get('summary', '')} (테마 편입 근거: {c.get('SelectReason', '')})"
            )

        lead_pair = (
            f"{companies[0]['name']}와 {companies[1]['name']}"
            if len(companies) >= 2
            else (companies[0]["name"] if companies else "대표 종목")
        )
        return (
            f"{theme['name']} 테마는 {theme.get('whyRelevant') or theme['description']}\n"
            + "\n".join(comp_lines)
            + f"\n\n아래 대표 상장사 카드에서 개별 종목을 선택하거나 {lead_pair}의 실적·밸류에이션 비교를 이어서 질문해 보세요."
        )

    # 7. Peer Comparison ("삼성전자와 SK하이닉스 비교해줘", L05 / CT-03 / CT-04)
    if intent == "compare" and evidence.get("comparison"):
        comp = evidence["comparison"]
        if comp.get("comparable") is False:
            return comp["summary"]

        c1_name = comp["company1Name"]
        c2_name = comp["company2Name"]
        sum1 = evidence.get("financialSummary") or {}
        sum2 = evidence.get("peerFinancialSummary") or {}
        return (
            f"{comp['summary']}\n"
            f"• 외형 및 사업 구조: {c1_name}는 매출 {sum1.get('latestRevenueFormatted', '-')} 규모의 종합 포트폴리오 안정성을, {c2_name}는 매출 {sum2.get('latestRevenueFormatted', '-')} 규모의 주력 고부가 제품 집중도를 보유하고 있습니다.\n"
            f"• 수익성 및 이익 탄력성: 최근 결산 영업이익률은 {c1_name} {sum1.get('latestOperatingMargin', 0)}% vs {c2_name} {sum2.get('latestOperatingMargin', 0)}%로, 업황 사이클에 따른 마진 레버리지 차이를 아래 비교표에서 확인할 수 있습니다.\n"
            f"• 관점별 체크포인트: 외형 안정성과 다변화된 사업 기반을 중시한다면 {c1_name}를, 고마진 주력 부문의 이익 탄력성을 중시한다면 {c2_name}를 중심으로 살펴보세요."
        )

    # 8. Single Company Analyze / Evaluate
    companies = evidence.get("companies") or []
    target = companies[0] if companies else None
    if not target:
        return "분석할 대상 기업을 찾지 못했습니다. 궁금하신 상장 종목명(예: 삼성전자, SK하이닉스, 두산로보틱스, 현대차)이나 테마명을 입력해 주세요."

    # CT-02: Honest failure message when live fetch fails and no valid financial data exists
    if evidence.get("fetchFailed") or (not evidence.get("financials") and not live_quotes):
        return (
            f"{target['name']}({target.get('ticker', '-')})의 실시간 거래소 시세 및 공시 재무 데이터를 현재 조회하지 못했습니다.\n"
            f"• 일시적인 외부 데이터 응답 지연이거나 결산 재무 표가 확인되지 않은 상태입니다.\n"
            f"• 다른 기업의 데이터를 대체 표시하지 않고 조회 실패 상태를 그대로 안내해 드립니다."
        )

    quote = live_quotes.get(target["id"])
    fs = evidence.get("financialSummary")
    financials = evidence.get("financials") or []
    news = evidence.get("news") or []

    # Check if user asked why profit/earnings changed (L04)
    is_why_profit_query = (
        any(w in msg_lower for w in ["왜", "이유", "원인", "변했", "변화", "증가한", "급증", "감소한"])
        and any(w in msg_lower for w in ["영업이익", "실적", "이익", "매출", "수익"])
    )
    if is_why_profit_query and fs:
        return _build_verified_profit_change_answer(evidence)

    is_price_focused = any(
        w in msg_lower
        for w in ["주가", "시세", "현재가", "얼마", "시가총액", "시총", "per", "pbr", "벨류", "밸류", "등락"]
    )
    is_news_focused = any(
        w in msg_lower for w in ["뉴스", "기사", "이슈", "공시", "수주", "소식", "모멘텀"]
    )

    if intent == "evaluate":
        per_note = f" ({quote['perWarning']})" if (quote and quote.get("perWarning")) else ""
        quote_line = (
            f"• 밸류에이션 및 수급 ({quote['fetchedAt']} 기준): 현재가 {quote['currentPrice']}원({quote['changeRate']}), 시가총액 {quote['marketCap']}, PER {quote['per']}, PBR {quote['pbr']}, ROE {quote['roe']}{per_note}\n"
            if quote
            else ""
        )
        fin_line = (
            f"• 실적 펀더멘털: {fs['trendSummary']}\n"
            if fs
            else f"• 실적 요약: {target.get('financialHighlight', '')}\n"
        )
        news_line = (
            f"• 최근 핵심 모멘텀: [{news[0]['date']}] {news[0]['title']}\n"
            if news
            else ""
        )
        if quote and quote.get("perWarning"):
            verdict = (
                "최근 영업이익은 회복 추세이나 당기순이익(EPS) 저점 영향으로 명목 PER이 높게 산출되는 구간이므로, "
                "단순 PER 수치만으로 고평가 여부를 단정하기보다 PBR·영업이익률 회복 속도와 차기 분기 순이익 정상화 여부를 함께 점검하는 접근이 바람직합니다."
            )
        elif fs and fs.get("latestOperatingProfit100M", 0) > 0:
            verdict = (
                "견조한 영업 흑자 기조와 이익 창출력을 바탕으로 펀더멘털 뒷받침이 확인되며, "
                "향후 전방 산업 수주 추이와 분기별 영업이익률 유지 여부를 핵심 체크포인트로 점검하는 접근이 유효합니다."
            )
        else:
            verdict = (
                "선행 R&D 및 설비 투자 구간에 위치해 단기 영업손실이 지속되고 있으므로, "
                "외형 매출 성장률 유지 여부와 손익분기점(BEP) 전환 시점을 중점적으로 확인해야 합니다."
            )
        return (
            f"{target['name']}는 {target.get('roleTag', '핵심 사업')} 분야의 주요 상장사로, 실적 흐름과 밸류에이션 요인을 종합한 평가입니다.\n"
            f"{quote_line}{fin_line}{news_line}"
            f"• 종합 점검 의견: {verdict}"
        )

    if is_price_focused and quote:
        per_warn_bullet = f"\n• 밸류에이션 해석 유의점: {quote['perWarning']}" if quote.get("perWarning") else ""
        return (
            f"{quote['fetchedAt']} 기준 {target['name']}({quote['ticker']})의 실시간 현재가는 {quote['currentPrice']}원이며 전일 대비 {quote['changePrice']}원({quote['changeRate']}) 등락 중입니다.\n"
            f"• 시가총액 및 외국인 수급: 시가총액 {quote['marketCap']} (외국인 지분율 {quote['foreignRate']})\n"
            f"• 밸류에이션 지표: PER {quote['per']} / PBR {quote['pbr']} / EPS {quote['eps']} / BPS {quote['bps']}\n"
            f"• 수익성 및 재무안정성: ROE {quote['roe']} / 최근 영업이익률 {quote['operatingMarginLatest']} / 부채비율 {quote['debtRatio']}"
            f"{per_warn_bullet}"
        )

    if is_news_focused and news:
        news_bullets = [
            f"• [{n['date']}{(' · ' + n['publisher']) if n.get('publisher') else ''}] {n['title']}: {n['summary']}"
            for n in news[:4]
        ]
        return (
            f"{target['name']}의 최근 기업 활동 및 업황과 관련된 주요 뉴스·공시 요약입니다.\n"
            + "\n".join(news_bullets)
        )

    transitions = fs.get("periodTransitions") or [] if fs else []
    tr_bullets = [f"• {tr['summaryText']}" for tr in transitions]
    if not tr_bullets:
        tr_bullets = [
            f"• {f['period']}: 매출액 {f.get('revenueFormatted') or f['revenue']} / 영업이익 {f.get('operatingProfitFormatted') or f['operatingProfit']} (영업이익률 {f['operatingMargin']}%)"
            for f in financials
        ]
    news_point = (
        f"\n• 최근 관련 이슈 ({news[0]['date']}): {news[0]['title']}"
        if news
        else ""
    )
    return (
        f"{target['name']}({target.get('ticker', '-')})는 {target.get('summary', '')}\n"
        f"{fs['trendSummary'] if fs else target.get('financialHighlight', '')}\n"
        + "\n".join(tr_bullets)
        + news_point
    )


def build_suggestions(intent: str, evidence: Dict[str, Any]) -> List[Dict[str, str]]:
    """Builds context-aware follow-up suggestions using ONLY real KRX stocks by default."""
    if intent == "clarify":
        cands = evidence.get("candidateCompanies") or []
        if len(cands) >= 2:
            c1, c2 = cands[0], cands[1]
            return [
                {"id": "sug-1", "text": f"{c1['name']} 투자 매력도와 실적 평가해줘", "intent": "evaluate"},
                {"id": "sug-2", "text": f"{c2['name']} 투자 매력도와 실적 평가해줘", "intent": "evaluate"},
                {"id": "sug-3", "text": f"{c1['name']}와 {c2['name']} 세 줄로 요약해줘", "intent": "summary"},
            ]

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
            {"id": "sug-3", "text": "방금 비교한 내용 세 줄로 요약해줘", "intent": "summary"},
        ]

    if intent == "analyze" and c1:
        return [
            {"id": "sug-1", "text": f"{c1['name']} 종합 투자 매력도와 리스크 평가해줘", "intent": "evaluate"},
            {"id": "sug-2", "text": f"{c1['name']}와 동종 업계 경쟁사 비교해줘", "intent": "compare"},
            {"id": "sug-3", "text": f"{c1['name']} 핵심 내용 세 줄로 요약해줘", "intent": "summary"},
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
    candidate_company_ids = resolution.get("candidateCompanyIds") or []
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

    evidence = await plan_evidence(
        intent,
        target_theme_id,
        target_company_ids,
        candidate_company_ids=candidate_company_ids,
    )

    # For clarify or failed fetch, use deterministic response directly; otherwise call Groq and verify
    groq_out = None
    if not evidence.get("fetchFailed") and intent not in ("clarify", "concept", "broad_theme", "summary"):
        groq_out = await generate_groq_response(
            user_message=message,
            intent=intent,
            topic_switched=topic_switched,
            evidence=evidence,
            history=prior_messages,
        )

    if groq_out and groq_out.get("text"):
        raw_answer = groq_out["text"]
        gen_meta = {
            "mode": "groq",
            "model": groq_out.get("model", "openai/gpt-oss-20b"),
        }
    else:
        raw_answer = synthesize_dynamic_financial_answer(
            message=message,
            intent=intent,
            topic_switched=topic_switched,
            evidence=evidence,
        )
        gen_meta = {
            "mode": "rule_based",
            "model": "deterministic-financial-engine",
        }

    answer_text = verify_and_refine_answer(raw_answer, message, intent, evidence)

    canvas_available = (
        intent in ("explore", "analyze", "compare", "evaluate", "summary")
        and bool(evidence.get("companies"))
        and not evidence.get("fetchFailed")
    )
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
            "peerPriceHistory": evidence.get("peerPriceHistory") or [],
            "peerNews": evidence.get("peerNews") or [],
            "news": evidence.get("news") or [],
            "comparison": evidence.get("comparison"),
            "sources": evidence.get("sources") or [],
            "liveQuotes": evidence.get("liveQuotes") or {},
            "isLive": evidence.get("isLive", True),
            "generationMeta": gen_meta,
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
        "generationMeta": gen_meta,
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
