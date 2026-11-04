"""
Groq Cloud LPU Inference Client (`openai/gpt-oss-20b` primary, `llama-3.3-70b-versatile` & `llama-3.1-8b-instant` fallback).
- Passes multi-turn conversation history (`history[-6:]`) so follow-up questions flow naturally.
- Feeds live Naver Finance / KRX / DART real-time market & K-IFRS financial evidence into the prompt,
  including pre-calculated multi-year period transitions (`2023 → 2024`, `2024 → 2025`, `2023 → 2025`) and PER distortion warnings.
- Enforces strict evidence grounding: no invented operational causes, no buy/sell advice, and no period mix-ups.
"""
from __future__ import annotations
import json
import os
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional
from backend.adapters.catalog import THEMES, COMPANIES_LIST
from backend.llm.answer_validation import validate_generated_answer

try:
    import httpx
    HAS_HTTPX = True
except ImportError:
    HAS_HTTPX = False

SYSTEM_PROMPT = """당신은 한국어 대화형 금융 리서치 어시스턴트입니다.
아래 [엄격 준수 원칙 (Invariants)]을 예외 없이 지키세요.

[엄격 준수 원칙 (Invariants)]
1. [핵심 결론 우선 및 홍보 문구 금지]:
   - 첫 문장에서 사용자의 질문에 직접 답하세요.
   - 개념 질문(PER, PBR, ROE, EPS, BPS 등)에는 해당 지표의 정의·산출식·해석 시 유의점만 간결하게 답하고, 서비스 홍보나 기능 소개 문구를 붙이지 마세요.
2. [기간별 수치 귀속 엄수 (Period Binding)]:
   - [근거 데이터]에 제공된 연도/분기(예: 2023→2024, 2024→2025, 2023→2025 누적)의 증감률과 금액을 다른 기간의 수치와 절대 섞거나 합산·날조하지 마세요.
   - 제공된 [연도별 구간 전환 지표]의 숫자를 그대로 인용하세요.
   - 사용자가 별도의 기간 범위나 상세 내역을 요청하지 않았다면, 최근 비교 가능한 두 기간의 핵심 변화와 그 의미를 먼저 설명하세요. 모든 과거 기간과 모든 지표를 나열하지 말고 질문에서 요청한 깊이에 맞추세요.
3. [근거 없는 원인 창작 및 기사 과장 금지]:
   - 재무 수치 변화 이유("왜 그렇게 변했어?")를 설명할 때, 제공된 근거 데이터에 명시되지 않은 세부 사업부 원인(예: 근거에 없는 '공급망 최적화', '파운드리 수주', '원가 절감')을 단정적으로 창작하지 마세요.
   - 재무표로 확인되는 외형 성장·영업레버리지(영업이익률 변화)와 실제 뉴스 제목/요약에 있는 사실만 구분해 서술하고, 세부 원가·부문별 내역은 사업보고서 주석 확인이 필요하다고 정직하게 안내하세요.
   - 뉴스 요약(snippet)은 원문 전체가 아니므로 기사에 없는 내용을 추론하지 마세요.
4. [밸류에이션 왜곡 주의 및 매수·매도 자문 금지]:
   - PER의 높고 낮음만으로 '과대평가'나 '저평가'를 단정하지 마세요. 이익 산정 기간·일회성 요인·동일 기준 비교 자료를 확인하고, EPS 저점 영향 역시 근거가 있을 때만 원인으로 설명하세요.
   - PER·PBR 숫자만으로 '안정적인 수준', '합리적인 가격', '매력적인 가격'이라고 평가하지 마세요. 시계열 또는 비교 기준이 없으면 확인된 수치와 그 뜻만 설명하세요.
   - 절대 '매수 권장', '매도 권장', '보수적 매수', '매도 후 추적' 등 직접적인 투자 자문·매매 권고 표현을 사용하지 마세요. 대신 강점(기회 요인)과 리스크(점검 지표)를 균형 있게 제시하세요.
5. [가독성 포맷]:
   - 첫 문장에 핵심 결론을 제시한 뒤, 줄바꿈 후 '• 항목명: 설명' 형태로 정리하세요.
   - 절대 별표(**), 샵(#), 언더바(__), 백틱(`) 등 마크다운 강조 기호를 출력하지 마세요.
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

    if intent == "concept":
        lines.append(
            "[지시사항]: 요청된 금융 지표의 정의, 계산 공식, 해석 시 유의점(업종 비교 필요성, 일시적 순이익 변동에 따른 왜곡 가능성 등)만 첫 문장부터 바로 설명하세요. 불필요한 시스템 소개를 넣지 마세요."
        )
        return "\n".join(lines)

    if intent == "broad_theme":
        lines.append("\n[4대 핵심 테마 및 대표 상장사 매핑 (반드시 아래 소속 테마 매핑만 사용하세요)]:")
        for t in THEMES:
            t_comps = [
                f"{c['name']}({c.get('ticker', '-')}, {c.get('roleTag', '')})"
                for c in COMPANIES_LIST
                if c.get("themeId") == t["id"] and not c.get("isVirtual")
            ]
            lines.append(f"- {t['name']}: {t['description']} | 대표 상장사: {', '.join(t_comps)}")
        lines.append(
            "[지시사항]: 각 기업의 소속 테마를 절대 다른 테마와 섞지 말고(예: HD현대일렉트릭·LS ELECTRIC은 전력 인프라, 두산로보틱스·레인보우로보틱스는 로봇·자동화), 4대 테마별 핵심 동력과 대표 종목을 명확히 정리하세요."
        )
        return "\n".join(lines)

    theme = evidence.get("theme")
    if theme:
        lines.append(f"\n[현재 선택된 테마]: {theme['name']} — {theme.get('whyRelevant') or theme['description']}")

    companies = evidence.get("companies") or []
    if companies:
        lines.append("\n[분석 대상 종목 정보]:")
        for c in companies[:4]:
            lines.append(
                f"- {c['name']} (종목코드: {c.get('ticker', '-')}, 핵심사업: {c.get('roleTag', '')}): "
                f"사업내용={c.get('summary', '')} / 테마편입이유={c.get('SelectReason', '')}"
            )
        if intent == "explore":
            lines.append(
                f"[테마 탐색 지시사항]: 위 {len(companies[:4])}개 대표 기업({', '.join(c['name'] for c in companies[:4])}) 모두에 대해 '어떤 사업을 하는 기업인지'와 '왜 이 테마에 속하는지'를 본문에서 빠짐없이 설명하세요."
            )

    live_quotes = evidence.get("liveQuotes") or {}
    if live_quotes:
        lines.append("\n[네이버 증권에서 조회된 시세 및 밸류에이션 집계]:")
        for quote in live_quotes.values():
            lines.append(
                f"- {quote['companyName']}({quote['ticker']}) [조회시각: {quote['fetchedAt']}]: "
                f"현재가 {quote['currentPrice']}원 (전일대비 {quote['changePrice']}원, {quote['changeRate']}), "
                f"시가총액 {quote['marketCap']}, PER {quote['per']}, PBR {quote['pbr']}, "
                f"EPS {quote.get('eps', '-')}, BPS {quote.get('bps', '-')}, "
                f"ROE {quote['roe']}, 부채비율 {quote['debtRatio']}, 외국인소진율 {quote['foreignRate']}"
            )
            if quote.get("perWarning"):
                lines.append(f"  * [밸류에이션 해석 주의]: {quote['perWarning']}")

    fin_summary = evidence.get("financialSummary")
    if fin_summary and companies:
        c0 = companies[0]
        lines.append(
            f"\n[{c0['name']} 최근 결산 핵심 요약]: {fin_summary['trendSummary']}"
        )
        transitions = fin_summary.get("periodTransitions") or []
        if transitions:
            lines.append(f"[{c0['name']} 연도별 구간 전환 지표 (기간 혼동 절대 금지)]:")
            for tr in transitions:
                lines.append(f"  * [구간 {tr['label']}]: {tr['summaryText']}")
        multi_tr = fin_summary.get("multiYearTransition")
        if multi_tr:
            lines.append(f"  * [다년도 누적 구간 {multi_tr['label']}]: {multi_tr['summaryText']}")

    financials = evidence.get("financials") or []
    if financials and companies:
        c0 = companies[0]
        lines.append(f"\n[{c0['name']} 연도별 결산 실적 원천 표]:")
        for f in financials:
            rev_str = f.get("revenueFormatted") or f"{f.get('revenue')}{f.get('unit', '조 원')}"
            op_str = f.get("operatingProfitFormatted") or f"{f.get('operatingProfit')}{f.get('unit', '조 원')}"
            net_str = f.get("netIncomeFormatted") or (
                "미공시" if f.get("netIncome") is None else f"{f.get('netIncome')}{f.get('unit', '조 원')}"
            )
            lines.append(
                f"- {f['period']} ({f.get('basis') or 'UNKNOWN'}): 매출액 {rev_str}, 영업이익 {op_str}, 당기순이익 {net_str}, 영업이익률 {f['operatingMargin']}%"
            )

    peer_fin = evidence.get("peerFinancials") or []
    peer_sum = evidence.get("peerFinancialSummary")
    if peer_fin and peer_sum and len(companies) > 1:
        c1 = companies[1]
        lines.append(f"\n[{c1['name']} 핵심 실적 요약]: {peer_sum['trendSummary']}")
        for tr in peer_sum.get("periodTransitions") or []:
            lines.append(f"  * [{c1['name']} 구간 {tr['label']}]: {tr['summaryText']}")

    comparison = evidence.get("comparison")
    if comparison:
        lines.append(f"\n[양사 핵심 비교 요약 (비교가능여부={comparison.get('comparable', True)})]: {comparison['summary']}")
        for m in comparison.get("metrics") or []:
            lines.append(
                f"- {m['metricName']}: {comparison['company1Name']}={m['comp1Value']} vs "
                f"{comparison['company2Name']}={m['comp2Value']}"
            )
        if intent == "compare":
            lines.append(
                "[비교 답변 지시사항]: 하단에 상세 비교표가 함께 표시되므로, 본문에서는 모든 숫자를 나열하지 말고 외형 규모·수익성(영업이익률)·밸류에이션 관점의 핵심 차이와 각 기업이 어떤 관점의 투자자에게 적합한지 3~4문장으로 간결하게 해설하세요."
            )

    news = evidence.get("news") or []
    if news:
        lines.append("\n[실시간 관련 뉴스 제목 및 요약 스니펫 (원문 전체가 아니므로 과장 추론 금지)]:")
        for n in news[:4]:
            pub_str = f", {n['publisher']}" if n.get("publisher") else ""
            lines.append(f"- [{n['date']}{pub_str}] {n['title']}: {n['summary']}")

    if intent == "summary":
        lines.append(
            "\n[요약 지시사항]: 직전 분석/비교 내용을 바탕으로 가장 중요한 핵심만 정확히 3줄('• 핵심 1...', '• 핵심 2...', '• 핵심 3...')로 간결하게 요약하세요."
        )

    lines.append(
        "\n[최종 점검]: 1) 각 연도(2023→2024 vs 2024→2025) 수치를 절대 뒤섞지 말 것, 2) 근거에 없는 사업부 원인(공급망 최적화 등)을 지어내지 말 것, 3) 매수/매도 권고 표현을 쓰지 말 것."
    )
    return "\n".join(lines)


async def generate_groq_response(
    user_message: str,
    intent: str,
    topic_switched: bool,
    evidence: Dict[str, Any],
    history: Optional[List[Dict[str, str]]] = None,
) -> Optional[Dict[str, Any]]:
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

    provider_errors = []
    for model in candidate_models:
        payload = {
            "model": model,
            "messages": chat_messages,
            "temperature": 0.15,
            "max_tokens": 900,
        }
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        try:
            if HAS_HTTPX:
                async with httpx.AsyncClient(timeout=4.5) as client:
                    resp = await client.post(
                        "https://api.groq.com/openai/v1/chat/completions",
                        headers=headers,
                        json=payload,
                    )
                    if resp.status_code != 200:
                        provider_errors.append({"model": model, "status": resp.status_code})
                        if resp.status_code in (401, 403, 429):
                            # Credentials and account-level limits are shared by
                            # model candidates. Do not multiply failing requests.
                            return {"text": "", "model": model,
                                    "mode": "rate_limited" if resp.status_code == 429 else "provider_error",
                                    "providerErrors": provider_errors,
                                    "retryAfter": resp.headers.get("retry-after")}
                        continue
                    data = resp.json()
            else:
                req = urllib.request.Request(
                    "https://api.groq.com/openai/v1/chat/completions",
                    data=json.dumps(payload).encode("utf-8"),
                    headers=headers,
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=4.5) as r:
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
                findings = validate_generated_answer(text, evidence)
                if findings:
                    return {"text": "", "model": model, "mode": "validation_rejected",
                            "validationErrors": findings}
                return {"text": text, "model": model, "mode": "groq"}
        except urllib.error.HTTPError as exc:
            provider_errors.append({"model": model, "status": exc.code})
            if exc.code in (401, 403, 429):
                return {"text": "", "model": model,
                        "mode": "rate_limited" if exc.code == 429 else "provider_error",
                        "providerErrors": provider_errors,
                        "retryAfter": exc.headers.get("retry-after") if exc.headers else None}
        except Exception as exc:
            provider_errors.append({"model": model, "error": type(exc).__name__})
            continue

    return {"text": "", "model": primary_model, "mode": "provider_error",
            "providerErrors": provider_errors}
