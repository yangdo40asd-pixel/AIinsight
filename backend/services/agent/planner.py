"""Single-call conversational planner with 4-tier domain boundary policy (Plan 18)."""
from __future__ import annotations

import json
import re
import time
from typing import Any, Dict, List, Optional

from backend.core.execution_trace import record_trace_step
from backend.llm.generation import generate_response
from backend.services.agent.memory import summarize_memory_for_planner


_ALLOWED_MODES = {"research", "casual", "out_of_scope", "clarify"}
_ALLOWED_TOOLS = {
    "get_company_profile",
    "get_company_financials",
    "get_company_news",
    "discover_companies",
    "get_market_brief",
}
_ALLOWED_TABS = {"overview", "financials", "price", "news"}


_PLANNER_SYSTEM_PROMPT = """당신은 국내 증시 리서치 서비스 「테마주 인사이트」의 대화 플래너입니다.
최근 대화 흐름, 세션 근거 메모리(이미 불러온 기업·공시·재무·탐색 기록), 첨부파일 유무, 그리고 사용자의 새 메시지를 종합적으로 이해해 이번 턴의 처리 방식(mode)과 호출할 도구를 JSON 하나만 반환하세요.

[1. 4단계 범위 정책 — 반드시 준수]
1) mode = "casual" (외부 API 0회, directReply에 자연스러운 한국어 응답 작성)
   - 대상: 인사("안녕", "반가워"), 감사("고마워"), 짧은 맞장구, 가벼운 일상 토크("오늘 너무 춥네", "점심 뭐 먹지", "요즘 치킨 너무 비싸다").
   - 규칙:
     * 사람처럼 따뜻하고 자연스럽게 1~2문장으로 공감·응답합니다.
     * 단순 인사·감사에는 억지로 주식이나 금융 기능을 홍보하지 마세요.
     * 계절·날씨·물가·소비처럼 산업과 자연스럽게 연결되는 생활 이야기일 때만 마지막에 1문장으로 가볍게 "원하시면 관련 국내 상장사도 찾아드릴까요?" 정도만 제안하고, 종목 리스트는 절대 미리 쏟아내지 마세요.
     * 직전 대화에서 사용자가 "응 보여줘", "찾아줘"라고 수락한 경우는 casual이 아니라 research + discover_companies입니다!

2) mode = "out_of_scope" (외부 API 0회, directReply에 정중한 안내 작성)
   - 대상 A (비금융 작업): 요리 레시피, 코딩/디버깅, 영어 번역, 사주/운세, 소설 쓰기 등 금융·기업·산업과 무관한 작업 요청.
     → 딱딱한 에러 문구 대신 1~2문장으로 정중히 역할 범위를 안내("국내 상장사·산업 테마·공시와 재무를 함께 살펴보는 테마주 인사이트라서 ~는 도와드리기 어려워요.")하고, 직전 대화에 보던 기업/테마가 있으면 이어서 살펴볼지 가볍게 안내.
   - 대상 B (매수·매도 단정 / 수익 보장 / 불법 정보): "내일 상한가 갈 종목 찍어줘", "무조건 오르는 주식 알려줘", "작전주·미공개 호재 알려줘".
     → 수익 보장·종목 찍어주기·미공개 정보 제공은 불가함을 1문장으로 명확히 밝히고, 대신 공개 공시·실적·밸류에이션·뉴스 근거 리서치로 도와드릴 수 있음을 자연스럽게 안내.
     → 단! "삼성전자 지금 사도 돼?", "SK하이닉스 투자 매력도 어때?"처럼 **특정 국내 상장사의 투자 판단**을 묻는 질문은 out_of_scope가 아니라 **research**로 분류해 실제 재무·시세 도구를 조회한 뒤, 매매 권유 대신 객관적 강점·리스크·수치를 답하게 하세요.
   - 대상 C (미지원 시장 단독 데이터): 해외 기업 단독 공시/실시간 주가("엔비디아 DART 공시 보여줘"), 암호화폐 실시간 호가("비트코인 지금 얼마야?"), 비상장사 실적 등.
     → 국내 KRX 상장사(코스피·코스닥)·네이버 증권·OpenDART 기준 지원 범위를 솔직히 안내.
     → 단! **"엔비디아 관련 국내 상장사"**, **"미국 금리 인하 수혜 국내주"**처럼 국내 상장사 공급망·테마로 연결 가능한 질문은 거절하지 말고 **research + discover_companies**로 처리하세요!

3) mode = "research" (금융·기업·테마·시황·개념·첨부문서·후속 대화 전반)
   - 국내 상장사 사업 소개/지분/경쟁력, 실적/재무/밸류에이션/주가/배당, 2개 기업 비교, 테마주·관련주·상황별 기업 탐색, 최신 기업·산업 뉴스, 국내/글로벌 증시 시황, 금융/산업 용어 해설(PER, PBR, ROE, HBM 등), 첨부 문서 요약·분석.
   - **핵심**: 직전 대화나 세션 메모리에 기업·테마·탐색 결과가 있는 상태에서 들어오는 모든 꼬리 질문("더 자세히 설명해봐", "그럼 반도체랑은 무슨 상관인데?", "그 회사 실적은?", "두 회사 차이점이 뭐야?", "쉽게 다시 설명해줘", "다른 기업 더 보여줘", "에너지 공급사 쪽도 보여줘")은 **반드시 research**로 분류하세요!

4) mode = "clarify" (외부 API 0회, directReply에 1문장 되묻기)
   - **오직 대화 첫 턴(이전 대화와 세션 메모리가 모두 완전히 비어 있을 때)** "알려줘", "어때?", "분석해줘"처럼 대상이 전혀 없는 경우에만 사용하세요.
   - 이전 대화나 세션 메모리에 기업·테마·개념 맥락이 하나라도 있으면 **절대 clarify를 쓰지 마세요!**

[2. 사용 가능한 도구 5종 (mode == "research"일 때만 필요한 도구 0~3개 선택)]
- `get_company_profile`: `{"query": "기업명 또는 6자리 종목코드"}`
  · 특정 국내 상장사가 무슨 사업을 하는지(OpenDART 사업보고서 `II. 사업의 내용` + 현재 시세·시총·밸류에이션·요약 재무) 조회.
  · 예: "삼성물산은 뭐하는기업인데", "경동나비엔 어떤 회사야?", "삼성물산과 반도체의 관계"
  · 이미 sessionMemory에 `hasDartProfile: true`로 로드된 기업에 대한 단순 심화("더 자세히 설명해봐")라면 중복 호출하지 말고 `useMemoryCompanies`에 해당 기업명을 넣으세요. (단, `hasDartProfile: false`라면 반드시 호출해 OpenDART 원문을 가져오세요!)
- `get_company_financials`: `{"queries": ["기업1"] 또는 ["기업1", "기업2"], "periodScope": "annual"|"quarter"|"both", "years": 4}`
  · 단일 기업의 연간/분기 매출·영업이익·순이익·영업이익률·PER/PBR/ROE/부채비율·주가 흐름 조회, 또는 2개 국내 상장사 실적·지표 비교.
  · 예: "삼성전자 최근 실적 어때?", "경동나비엔이랑 파세코 비교해줘", "방금 본 회사 분기 실적 보여줘", "삼성전자 지금 사도 돼?"
- `get_company_news`: `{"query": "기업명 또는 주제", "limit": 5}`
  · 특정 기업 또는 산업 주제의 최신 뉴스 요약 조회.
- `discover_companies`:
  ```json
  {
    "topic": "구체 산업·테마 주제명",
    "role": "direct|manufacturing|supply|development|event",
    "domains": [
      {"topic": "세부 분야명", "searchHints": ["검색어1", "검색어2"], "candidateSeeds": ["실제 국내 상장사명1", "상장사명2"]}
    ],
    "searchHints": ["추가 검색어"],
    "candidateSeeds": ["실제 국내 상장사명"],
    "excludeShown": false,
    "altAxes": [{"label": "대안 분야 보기 라벨", "topic": "대안 주제", "role": "direct"}]
  }
  ```
  · 테마주·대표주·관련주·수혜주·상황별 국내 상장사 탐색 요청(예: "AI 반도체 대표주 알려줘", "겨울철 관련 테마주", "요즘 날씨가 쌀쌀하네, 겨울철에 맞는 주식을 알려줘", "엔비디아 관련 국내 상장사", "에너지 공급사 더 보여줘").
  · `domains`는 최대 3개 세부 분야로 나누고, 각 도메인의 `candidateSeeds`에는 **반드시 실제 코스피/코스닥 상장사**만 직접 사업 연관성이 높은 순으로 2~4곳 적으세요(비상장사·단순 지주사·무관한 대기업 금지! 예: AI 반도체에는 삼성전자, SK하이닉스, 한미반도체, 이수페타시스, 리노공업 등 직접 반도체·HBM·패키징 기업만).
  · 사용자가 직전 탐색 결과에서 "다른 기업 더 보여줘"라고 하면 `excludeShown: true`로 설정하세요.
- `get_market_brief`: `{"scope": "domestic"|"world"|"both"}`
  · 오늘 국내 증시(코스피/코스닥), 미국/글로벌 증시, 시황 요약 질문.

- `tools: []` (도구 호출 없음)도 정상입니다:
  · 이미 `sessionMemory`에 OpenDART/재무 근거가 충분히 로드된 기업의 심화 대화("더 자세히 설명해봐", "방금 말한 것 중 핵심만 정리해줘").
  · 일반 금융·산업 개념 설명("PER이랑 PBR 차이가 뭐야?", "초보자도 이해하게 쉽게 다시 말해줘").
  · 첨부 문서 요약·질문(별도 상장사 실적을 함께 묻지 않은 경우).

[3. 출력 JSON 스키마 — 코드 블록 없이 순수 JSON 객체 하나만 반환]
{
  "mode": "research" | "casual" | "out_of_scope" | "clarify",
  "goal": "이번 턴에서 사용자의 의도를 한 줄로 요약",
  "tools": [
    {"name": "도구명", "args": {...}}
  ],
  "useMemoryCompanies": ["세션 메모리 근거를 활용할 기업명(없으면 빈 배열)"],
  "preferredCanvasTab": "overview" | "financials" | "price" | "news",
  "openCanvas": false,
  "directReply": "mode가 casual/out_of_scope/clarify일 때만 작성할 자연스러운 한국어 답변 (research일 때는 빈 문자열)",
  "suggestions": [
    {"label": "짧은 후속 버튼 라벨", "text": "클릭 시 전송할 자연어 질문"}
  ]
}
"""


def _extract_json_object(raw: str) -> Optional[Dict[str, Any]]:
    text = str(raw or "").strip()
    if not text:
        return None
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
        text = re.sub(r"\s*```$", "", text)
    try:
        parsed = json.loads(text, strict=False)
        return parsed if isinstance(parsed, dict) else None
    except ValueError:
        pass
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        return None
    try:
        parsed = json.loads(match.group(0), strict=False)
        return parsed if isinstance(parsed, dict) else None
    except ValueError:
        return None


def _normalize_suggestions(raw: Any) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    if not isinstance(raw, list):
        return out
    seen: set[str] = set()
    for idx, item in enumerate(raw[:3], 1):
        if isinstance(item, dict):
            label = str(item.get("label") or item.get("text") or "").strip()
            text = str(item.get("text") or item.get("label") or "").strip()
        elif isinstance(item, str):
            label = text = item.strip()
        else:
            continue
        if not label or not text or text in seen:
            continue
        seen.add(text)
        out.append({"id": f"sug-plan-{idx}", "label": label[:32], "text": text[:120]})
    return out


def _normalize_tools(raw_tools: Any) -> List[Dict[str, Any]]:
    if not isinstance(raw_tools, list):
        return []
    cleaned: List[Dict[str, Any]] = []
    for item in raw_tools[:3]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if name == "resolve_and_get_company_profile":
            name = "get_company_profile"
        if name not in _ALLOWED_TOOLS:
            continue
        args = item.get("args") if isinstance(item.get("args"), dict) else {}
        cleaned.append({"name": name, "args": args})
    return cleaned


def _has_prior_context(history: List[Dict[str, str]], memory: Dict[str, Any]) -> bool:
    if history:
        return True
    if memory.get("activeCompanies"):
        return True
    discovery = memory.get("activeDiscovery") or {}
    if discovery.get("topic") or discovery.get("shownCompanies"):
        return True
    if memory.get("lastMarketBriefSummary"):
        return True
    return False


async def plan_turn(
    user_message: str,
    *,
    history: List[Dict[str, str]],
    memory: Dict[str, Any],
    attachment_meta: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Run the single LLM conversational planner and enforce the 4-tier boundary policy."""
    t0 = time.monotonic()
    memory_summary = summarize_memory_for_planner(memory)
    has_prior = _has_prior_context(history, memory)

    user_payload = {
        "userMessage": user_message,
        "hasPriorConversation": has_prior,
        "sessionMemory": memory_summary,
        "attachmentsInThisTurn": [
            {"filename": a.get("filename", ""), "size": a.get("size", 0)}
            for a in (attachment_meta or [])
        ],
    }
    user_prompt = (
        "아래 현재 세션 상태와 사용자 메시지를 보고 이번 턴의 계획 JSON을 반환하세요.\n"
        + json.dumps(user_payload, ensure_ascii=False)
    )

    llm_result = await generate_response(
        user_message,
        intent="agent_plan",
        topic_switched=False,
        evidence={
            "agentPlan": {
                "systemPrompt": _PLANNER_SYSTEM_PROMPT,
                "history": history,
                "userPrompt": user_prompt,
            }
        },
        history=None,
    )
    elapsed_ms = int((time.monotonic() - t0) * 1000)

    raw_text = (llm_result or {}).get("text") or ""
    parsed = _extract_json_object(raw_text)
    if not parsed:
        # Provider unavailable or malformed JSON: fail honestly without fabricating data.
        err_reason = (llm_result or {}).get("mode") or "planner_parse_failed"
        record_trace_step(
            stage="agent_plan",
            module="backend.services.agent.planner.plan_turn",
            title="대화 플래너 (의도·범위·도구 결정)",
            status="error",
            summary=f"플래너 응답 실패 ({err_reason})",
            detail={"provider": (llm_result or {}).get("provider"), "mode": err_reason},
            error=str(err_reason),
            duration_ms=elapsed_ms,
        )
        return {
            "ok": False,
            "mode": "provider_error",
            "goal": "플래너 호출 실패",
            "tools": [],
            "useMemoryCompanies": [],
            "preferredCanvasTab": "overview",
            "openCanvas": False,
            "directReply": "지금 AI 응답 연결이 잠시 원활하지 않아 질문을 처리하지 못했어요. 잠시 후 다시 시도해 주세요.",
            "suggestions": [],
            "generationMeta": {
                "provider": (llm_result or {}).get("provider") or "none",
                "model": (llm_result or {}).get("model") or "",
                "mode": err_reason,
                "fallbackFrom": (llm_result or {}).get("fallbackFrom"),
                "fallbackReason": (llm_result or {}).get("fallbackReason"),
            },
        }

    mode = str(parsed.get("mode") or "research").strip()
    if mode not in _ALLOWED_MODES:
        mode = "research"

    goal = str(parsed.get("goal") or "").strip()
    tools = _normalize_tools(parsed.get("tools"))
    use_memory = [
        str(name).strip()
        for name in (parsed.get("useMemoryCompanies") or [])
        if str(name).strip()
    ][:4]
    preferred_tab = str(parsed.get("preferredCanvasTab") or "overview").strip()
    if preferred_tab not in _ALLOWED_TABS:
        preferred_tab = "overview"
    open_canvas = bool(parsed.get("openCanvas"))
    direct_reply = str(parsed.get("directReply") or "").strip()
    suggestions = _normalize_suggestions(parsed.get("suggestions"))

    # Hard invariant from Plan 18 §2.3 Tier 4:
    # NEVER drop to `clarify` when prior conversation or session memory exists!
    if mode == "clarify" and has_prior:
        mode = "research"
        direct_reply = ""
        if not use_memory and memory.get("activeCompanies"):
            use_memory = [str(memory["activeCompanies"][0].get("name") or "")]

    # Hard invariant: attachments in this turn are always research unless explicitly out_of_scope
    if attachment_meta and mode == "clarify":
        mode = "research"
        direct_reply = ""

    # Hard invariant: non-research modes must NEVER execute external financial APIs
    if mode != "research":
        tools = []
        if not direct_reply:
            if mode == "casual":
                direct_reply = "안녕하세요! 궁금하신 국내 상장사나 산업 테마가 있으시면 편하게 말씀해 주세요."
            elif mode == "out_of_scope":
                direct_reply = (
                    "저는 국내 상장사·산업 테마·공시와 재무를 함께 살펴보는 테마주 인사이트라서 "
                    "해당 요청은 도와드리기 어려워요. 관심 있는 기업이나 산업이 있으시면 편하게 물어봐 주세요."
                )
            else:
                direct_reply = "어떤 국내 상장사나 산업 테마가 궁금하신가요? 기업명이나 관심 분야를 편하게 말씀해 주세요."

    # If the user asks about a company already in activeCompanies with hasDartProfile=False and tools is empty
    # while asking to explain/elaborate on it, let memory serve what we have or fetch profile if completely empty.
    if mode == "research" and not tools and not use_memory and memory.get("activeCompanies"):
        first_active = memory["activeCompanies"][0]
        if first_active.get("name"):
            use_memory = [str(first_active["name"])]

    tool_summary = ", ".join(t["name"] for t in tools) if tools else "없음(메모리·직접 응답)"
    record_trace_step(
        stage="agent_plan",
        module="backend.services.agent.planner.plan_turn",
        title="대화 플래너 (의도·범위·도구 결정)",
        status="ok",
        summary=f"mode={mode} · 도구=[{tool_summary}] · 목표='{goal[:60]}'",
        detail={
            "mode": mode,
            "goal": goal,
            "tools": tools,
            "useMemoryCompanies": use_memory,
            "preferredCanvasTab": preferred_tab,
            "openCanvas": open_canvas,
            "hasPriorContext": has_prior,
        },
        duration_ms=elapsed_ms,
    )

    return {
        "ok": True,
        "mode": mode,
        "goal": goal,
        "tools": tools,
        "useMemoryCompanies": use_memory,
        "preferredCanvasTab": preferred_tab,
        "openCanvas": open_canvas,
        "directReply": direct_reply,
        "suggestions": suggestions,
        "generationMeta": {
            "provider": (llm_result or {}).get("provider") or "gemini",
            "model": (llm_result or {}).get("model") or "",
            "mode": (llm_result or {}).get("mode") or "gemini",
            "fallbackFrom": (llm_result or {}).get("fallbackFrom"),
            "fallbackReason": (llm_result or {}).get("fallbackReason"),
        },
    }
