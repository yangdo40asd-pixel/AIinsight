"""
Groq Cloud LPU Inference Client (`openai/gpt-oss-20b` primary, `llama-3.3-70b-versatile` & `llama-3.1-8b-instant` fallback).
- Passes multi-turn conversation history (`history[-6:]`) so follow-up questions flow naturally.
- Feeds live Naver Finance / KRX / DART real-time market & K-IFRS financial evidence into the prompt.
"""
from __future__ import annotations
import json
import os
import urllib.request
from typing import Any, Dict, List, Optional
from backend.adapters.catalog import THEMES

try:
    import httpx
    HAS_HTTPX = True
except ImportError:
    HAS_HTTPX = False

SYSTEM_PROMPT = """당신은 대화형 금융 AI 리서치 어시스턴트 '테마주 인사이트'입니다.
이 시스템은 네이버 증권 · KRX 한국거래소 실시간 시세 API 및 금융감독원 전자공시(DART) K-IFRS 연결 재무제표·실시간 언론사 뉴스 API와 직접 연동되어 동작합니다.

[핵심 응답 원칙 (Invariants)]
1. [핵심 결론 우선]: 모호한 서두 없이 첫 문장에서 사용자의 질문에 직접 답하세요.
2. [실제 데이터 기반 자연스러운 대화]:
   - 사용자가 인사("안녕", "반가워")나 시스템/데이터 출처 질문("실제 데이터야?", "모크 데이터만 써?")을 하면, 현재 네이버 금융·KRX 실시간 주가/밸류에이션(PER·PBR·ROE·시가총액) 및 DART 연결 재무제표(삼성전자, SK하이닉스, 한미반도체, 두산로보틱스, 레인보우로보틱스, LG에너지솔루션, 삼성SDI, 포스코퓨처엠, HD현대일렉트릭, LS ELECTRIC 및 국내 상장 종목 전체)가 실시간 연동되어 있음을 친절히 안내하고, 궁금한 종목이나 4대 핵심 테마(AI 반도체, 로봇·자동화, 2차전지, 전력 인프라)를 질문해 보도록 자연스럽게 유도하세요.
   - 특정 상장 기업 분석·비교·평가 질문에는 아래 [근거 데이터(Evidence)]에 제공된 실시간 주가, 시가총액, PER/PBR/ROE, 연도별/분기별 매출액·영업이익·영업이익률, 실제 언론사 뉴스를 정확히 인용하여 답변하세요.
3. [가독성 포맷]:
   - 첫 문장에 핵심 결론을 제시한 뒤, 줄바꿈 후 '• 핵심 키워드: 구체적 설명' 형태로 2~4개의 핵심 포인트를 명쾌하게 정리하세요.
   - 절대 별표(**), 샵(#), 언더바(__), 백틱(`) 등 마크다운 강조 기호를 출력하지 마세요.
4. [정직한 근거와 완결성]:
   - 제공된 근거 데이터에 없는 허위 수치나 가짜 URL을 지어내지 마세요.
   - 우측 상세 캔버스를 열지 않아도 채팅 답변만으로 핵심 수치와 판단 근거가 완결되어야 합니다.
"""


def build_evidence_prompt(
    user_message: str,
    intent: str,
    topic_switched: bool,
    evidence: Dict[str, Any],
) -> str:
    lines: List[str] = []
    lines.append(f"[사용자 질문]: {user_message}")
    lines.append(f"[질문 의도(Intent)]: {intent}")

    theme_overview = " / ".join(f"{t['name']}({t['description']})" for t in THEMES)
    lines.append(f"[실시간 연동 4대 핵심 테마]: {theme_overview}")
    lines.append(
        "[데이터 연동 상태]: 네이버 금융 · KRX 한국거래소 실시간 시세 + DART 연결 재무제표 + 실시간 언론사 뉴스 API 정상 연동 중 (실제 상장 종목 실시간 조회 가능)"
    )

    theme = evidence.get("theme")
    if theme:
        lines.append(f"\n[현재 선택된 테마]: {theme['name']} — {theme.get('whyRelevant') or theme['description']}")

    companies = evidence.get("companies") or []
    if companies:
        lines.append("\n[분석 대상 종목 정보]:")
        for c in companies[:5]:
            lines.append(
                f"- {c['name']} (종목코드: {c.get('ticker', '-')}, {c.get('roleTag', '')}): "
                f"{c.get('summary', '')} / 핵심지표: {c.get('financialHighlight', '')}"
            )

    live_quotes = evidence.get("liveQuotes") or {}
    if live_quotes:
        lines.append("\n[실시간 거래소 시세 및 밸류에이션 (KRX / 네이버 금융 실시간)]:")
        for quote in live_quotes.values():
            lines.append(
                f"- {quote['companyName']}({quote['ticker']}) [조회시각: {quote['fetchedAt']}]: "
                f"현재가 {quote['currentPrice']}원 (전일대비 {quote['changePrice']}원, {quote['changeRate']}), "
                f"시가총액 {quote['marketCap']}, PER {quote['per']}, PBR {quote['pbr']}, "
                f"EPS {quote.get('eps', '-')}, BPS {quote.get('bps', '-')}, "
                f"ROE {quote['roe']}, 부채비율 {quote['debtRatio']}, 외국인소진율 {quote['foreignRate']}"
            )

    fin_summary = evidence.get("financialSummary")
    if fin_summary and companies:
        c0 = companies[0]
        lines.append(
            f"\n[{c0['name']} 핵심 실적 요약]: {fin_summary['trendSummary']} "
            f"(전기 대비 매출 증감률 {'+' if fin_summary['revenueGrowthRate'] > 0 else ''}{fin_summary['revenueGrowthRate']}%, "
            f"영업이익 흐름: {fin_summary.get('opProfitStatusText', '-')})"
        )

    financials = evidence.get("financials") or []
    if financials and companies:
        c0 = companies[0]
        lines.append(f"\n[{c0['name']} 최근 결산 실적 추이]:")
        for f in financials:
            rev_str = f.get("revenueFormatted") or f"{f.get('revenue')}{f.get('unit', '조 원')}"
            op_str = f.get("operatingProfitFormatted") or f"{f.get('operatingProfit')}{f.get('unit', '조 원')}"
            net_str = f.get("netIncomeFormatted") or f"{f.get('netIncome')}{f.get('unit', '조 원')}"
            lines.append(
                f"- {f['period']}: 매출액 {rev_str}, 영업이익 {op_str}, 당기순이익 {net_str}, 영업이익률 {f['operatingMargin']}%"
            )

    peer_fin = evidence.get("peerFinancials") or []
    peer_sum = evidence.get("peerFinancialSummary")
    if peer_fin and peer_sum and len(companies) > 1:
        c1 = companies[1]
        lines.append(f"\n[{c1['name']} 핵심 실적 요약]: {peer_sum['trendSummary']}")
        for f in peer_fin:
            rev_str = f.get("revenueFormatted") or f"{f.get('revenue')}{f.get('unit', '조 원')}"
            op_str = f.get("operatingProfitFormatted") or f"{f.get('operatingProfit')}{f.get('unit', '조 원')}"
            lines.append(
                f"- {f['period']}: 매출액 {rev_str}, 영업이익 {op_str}, 영업이익률 {f['operatingMargin']}%"
            )

    comparison = evidence.get("comparison")
    if comparison:
        lines.append(f"\n[양사 핵심 비교 요약]: {comparison['summary']}")
        for m in comparison.get("metrics") or []:
            lines.append(
                f"- {m['metricName']}: {comparison['company1Name']}={m['comp1Value']} vs "
                f"{comparison['company2Name']}={m['comp2Value']}"
            )

    news = evidence.get("news") or []
    if news:
        lines.append("\n[실시간 관련 뉴스 및 공시 요약]:")
        for n in news[:4]:
            pub_str = f", {n['publisher']}" if n.get("publisher") else ""
            lines.append(f"- [{n['date']}{pub_str}] {n['title']}: {n['summary']}")

    lines.append("\n위 실시간 데이터와 대화 맥락을 바탕으로 사용자의 질문에 자연스럽고 명확하게 한국어로 답변하세요.")
    return "\n".join(lines)


async def generate_groq_response(
    user_message: str,
    intent: str,
    topic_switched: bool,
    evidence: Dict[str, Any],
    history: Optional[List[Dict[str, str]]] = None,
) -> Optional[Dict[str, str]]:
    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not api_key:
        return None

    primary_model = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b").strip()
    candidate_models = list(
        dict.fromkeys([primary_model, "llama-3.3-70b-versatile", "llama-3.1-8b-instant"])
    )
    prompt = build_evidence_prompt(user_message, intent, topic_switched, evidence)

    chat_messages: List[Dict[str, str]] = [{"role": "system", "content": SYSTEM_PROMPT}]
    if history:
        for h in history[-6:]:
            role = h.get("role", "user")
            content = (h.get("content") or "").strip()
            if role in ("user", "assistant") and content:
                chat_messages.append({"role": role, "content": content})
    chat_messages.append({"role": "user", "content": prompt})

    for model in candidate_models:
        payload = {
            "model": model,
            "messages": chat_messages,
            "temperature": 0.25,
            "max_tokens": 950,
        }
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        try:
            if HAS_HTTPX:
                async with httpx.AsyncClient(timeout=4.0) as client:
                    resp = await client.post(
                        "https://api.groq.com/openai/v1/chat/completions",
                        headers=headers,
                        json=payload,
                    )
                    if resp.status_code != 200:
                        continue
                    data = resp.json()
            else:
                req = urllib.request.Request(
                    "https://api.groq.com/openai/v1/chat/completions",
                    data=json.dumps(payload).encode("utf-8"),
                    headers=headers,
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=4.0) as r:
                    if r.status != 200:
                        continue
                    data = json.loads(r.read().decode("utf-8"))

            text = (
                data.get("choices", [{}])[0]
                .get("message", {})
                .get("content", "")
                .strip()
            )
            if text:
                return {"text": text, "model": model}
        except Exception:
            continue

    return None
