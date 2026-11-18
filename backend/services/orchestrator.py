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
from copy import deepcopy
from uuid import uuid4
from typing import Any, Dict, List, Optional
from backend.adapters.catalog import THEMES, COMPANIES, COMPANIES_LIST
from backend.services.context_resolver import DEFAULT_REAL_PEER_MAP, resolve_context
from backend.services.term_glossary import resolve_concept_entry
from backend.services.conversation_history import compute_conversation_title
from backend.services.attachment_service import (
    DOCUMENT_SUMMARY_UNAVAILABLE,
    prepare_turn_attachments,
    is_document_summary_intent,
    is_reattachment_needed_query,
)
from backend.services.financial_service import plan_evidence
from backend.services.financial_periods import requested_periods, row_matches_period
from backend.llm.groq_engine import generate_groq_response
from backend.services.answer_policy import explain_profit_change, summarize_previous_answer, uses_calculated_profit_explanation
from backend.services.answer_presentation import build_answer_sections, build_reading_blocks
from backend.services.answer_requirements import extract_answer_requirements
from backend.services.concept_response import requires_concept_generation, concept_fallback_text
from backend.services.company_roles import summarize_company_roles
from backend.services.market_brief import (
    MARKET_INTENTS, WORLD_BRIEF_PROMPT, load_domestic_summary, load_market_brief, market_brief_text,
)
from db.repositories import UnknownConversationError, conversation_repo, analysis_result_repo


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
    if intent == "explore":
        cleaned = re.sub(r"^\s*(?:대표\s*상장주|카드\s*선택\s*안내)\s*$", "", cleaned, flags=re.MULTILINE)
        cleaned = re.sub(r"^\s*아래\s*(?:2x2\s*)?카드에서.*$", "", cleaned, flags=re.MULTILINE)
        cleaned = re.sub(r"\s*아래\s*(?:2x2\s*)?카드에서[^.\n]*(?:\.|$)", "", cleaned)
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()

    # 계획07 (P07-01): If LLM outputs raw bullet snippets (`• [2026...`) or trailing `...` under 최근 소식, replace with summarized briefing
    news_list = evidence.get("news") or []
    if intent in ("analyze", "evaluate") and news_list:
        comp_name = ((evidence.get("companies") or [{}])[0]).get("name", "")
        news_heading_match = re.search(
            r"(?:^|\n)((?:최근\s*주요\s*소식|최근\s*소식|주요\s*뉴스|뉴스)\s*[:：]?\s*\n)([\s\S]*?)(?=\n\s*\n(?:실적|밸류에이션|지표|시세|강점|위험|리스크|함께|종합)|$)",
            cleaned,
        )
        if news_heading_match:
            news_body = news_heading_match.group(2).strip()
            if (
                re.search(r"•\s*\[20\d{2}", news_body)
                or re.search(r"(?:\.{2,}|…+)", news_body)
                or news_body.count("• ") >= 2
            ):
                summarized_news = summarize_news_articles(news_list, comp_name)
                if summarized_news:
                    cleaned = (
                        cleaned[:news_heading_match.start(2)]
                        + summarized_news
                        + cleaned[news_heading_match.end(2):]
                    )

    # 3. For "why did operating profit / earnings change?" questions, enforce exact period transitions and no invented causes (L04 / Q02 / Q03)
    msg_lower = (message or "").lower()
    is_why_profit_query = (
        intent == "analyze"
        and any(w in msg_lower for w in ["왜", "이유", "원인", "변했", "변화", "증가한", "급증", "감소한"])
        and any(w in msg_lower for w in ["영업이익", "실적", "이익", "매출", "수익"])
    )
    if is_why_profit_query and evidence.get("financialSummary"):
        return _build_verified_profit_change_answer(evidence, message)

    return cleaned


def _build_verified_profit_change_answer(evidence: Dict[str, Any], message: str = "") -> str:
    """Explain the observed direction, without inventing an operational cause."""
    return explain_profit_change(evidence, message)


def _news_topic_tokens(text: str, company_name: str = "") -> set[str]:
    stop = {
        "지난주", "지난", "올해", "국내", "증시", "한국거래소", "한국거래소에", "따르면", "코스피", "코스닥",
        "장중", "기록했다", "기록했습니다", "나타났다", "밝혔다", "보인다", "전했다", "대비", "기준", "관련",
        "소식", "보도", "기사", "최근", "이번", "통해", "대한", "위해", "있는", "있다", "있습니다",
    }
    if company_name:
        stop.add(company_name.lower())
    words = re.findall(r"[가-힣A-Za-z0-9]{2,}", (text or "").lower())
    return {w for w in words if w not in stop and not w.isdigit()}


def _polite_news_sentence(sentence: str) -> str:
    s = re.sub(r"\s+", " ", (sentence or "").strip())
    s = re.sub(r"(?:\.{2,}|…+)\s*$", "", s).strip()
    if not s:
        return ""
    replacements = [
        (r"기록했다\.?$", "기록했습니다."),
        (r"떨어졌다\.?$", "떨어졌습니다."),
        (r"밀렸다\.?$", "밀렸습니다."),
        (r"받고\s*있다\.?$", "받고 있습니다."),
        (r"모습이다\.?$", "모습입니다."),
        (r"밝혔다\.?$", "밝혔습니다."),
        (r"전했다\.?$", "전했습니다."),
        (r"나타났다\.?$", "나타났습니다."),
        (r"분석했다\.?$", "분석했습니다."),
        (r"전망이다\.?$", "전망입니다."),
        (r"추진한다\.?$", "추진합니다."),
        (r"예정이다\.?$", "예정입니다."),
        (r"보인다\.?$", "보입니다."),
        (r"늘었다\.?$", "늘었습니다."),
        (r"줄었다\.?$", "줄었습니다."),
        (r"올랐다\.?$", "올랐습니다."),
        (r"내렸다\.?$", "내렸습니다."),
        (r"됐다\.?$", "됐습니다."),
        (r"되었다\.?$", "되었습니다."),
        (r"있다\.?$", "있습니다."),
        (r"이다\.?$", "입니다."),
        (r"했다\.?$", "했습니다."),
    ]
    for pat, repl in replacements:
        if re.search(pat, s):
            return re.sub(pat, repl, s)
    if s.endswith(("습니다.", "입니다.", "됩니다.", "다.", "요.", "음.", "함.")):
        return s
    # A snippet fragment or a cut-off quotation is not a finished news sentence.
    return ""


def _extract_complete_news_sentences(summary: str) -> List[str]:
    raw = re.sub(r"\s+", " ", (summary or "").strip())
    if not raw:
        return []
    # Strip trailing incomplete fragment ending with ellipsis ('...' or '…')
    cleaned = re.sub(r"[^.!?。]*?(?:\.{2,}|…+)\s*$", "", raw).strip()
    if not cleaned:
        fallback = re.sub(r"(?:\.{2,}|…+)\s*$", "", raw).strip()
        polite = _polite_news_sentence(fallback) if fallback else ""
        return [polite] if polite else []
    parts = [p.strip() for p in re.split(r"(?<=[다요음함])\.(?=\s|$)", cleaned) if p.strip()]
    out: List[str] = []
    for p in parts:
        if re.search(r"(?:\.{2,}|…+)\s*$", p):
            continue
        polite = _polite_news_sentence(p if p.endswith(".") else p + ".")
        if polite and polite not in out:
            out.append(polite)
    return out


_QUOTED_SPAN = re.compile(r"[\"“”'‘’「」『』][^\"“”'‘’「」『』]{0,500}[\"“”'‘’「」『』]")
_VALUATION_READING = (
    "이 배수는 조회 시각의 주가를 최근 이익·자산 지표와 나눈 값입니다. "
    "실적이 늘거나 줄었다는 사실만으로 주가가 이익 대비 어느 수준인지는 정하지 않습니다."
)


def _company_mentioned_as_news_subject(item: Dict[str, Any], company_name: str) -> bool:
    """A name that appears only inside someone else's quotation is not that company's news."""
    if not company_name:
        return True
    title = str(item.get("title") or "")
    summary = str(item.get("summary") or "")
    if company_name in title or company_name not in summary:
        return True
    unquoted = _QUOTED_SPAN.sub(" ", summary)
    return company_name in unquoted


def summarize_news_articles(news: List[Dict[str, Any]], company_name: str = "") -> str:
    """
    계획07 (P07-01, P07-02): Summarizes collected news articles into a clean, complete 1~2 sentence
    Korean briefing paragraph without raw `• [date · publisher] title: snippet...` dumps or duplicate stories.
    """
    valid_news = [
        n for n in (news or [])
        if isinstance(n, dict) and (n.get("title") or n.get("summary"))
        and _company_mentioned_as_news_subject(n, company_name)
    ]
    if not valid_news:
        return ""

    # 1. Group overlapping press-release / wire articles into topic clusters
    clusters: List[List[Dict[str, Any]]] = []
    cluster_title_tokens: List[set[str]] = []
    cluster_all_tokens: List[set[str]] = []

    for item in valid_news[:4]:
        t_tokens = _news_topic_tokens(str(item.get("title") or ""), company_name)
        a_tokens = _news_topic_tokens(f"{item.get('title', '')} {str(item.get('summary') or '')[:90]}", company_name)
        matched_idx = None
        for idx, (ct_tok, ca_tok) in enumerate(zip(cluster_title_tokens, cluster_all_tokens)):
            title_overlap = len(t_tokens & ct_tok)
            all_overlap = len(a_tokens & ca_tok)
            union_len = len(a_tokens | ca_tok) or 1
            if title_overlap >= 2 or all_overlap >= 3 or (all_overlap / union_len) >= 0.28:
                matched_idx = idx
                break
        if matched_idx is not None:
            clusters[matched_idx].append(item)
            cluster_title_tokens[matched_idx] |= t_tokens
            cluster_all_tokens[matched_idx] |= a_tokens
        else:
            clusters.append([item])
            cluster_title_tokens.append(set(t_tokens))
            cluster_all_tokens.append(set(a_tokens))

    # 2. Synthesize up to 2 distinct topic clusters into natural briefing sentences
    briefing_paragraphs: List[str] = []
    for cluster in clusters[:2]:
        primary = cluster[0]
        date_str = str(primary.get("date") or "").strip()
        pubs = list(dict.fromkeys(str(a.get("publisher") or "").strip() for a in cluster if a.get("publisher")))
        if len(pubs) >= 3:
            pub_label = f"{pubs[0]}·{pubs[1]} 등 주요 보도에 따르면"
        elif len(pubs) == 2:
            pub_label = f"{pubs[0]}·{pubs[1]} 보도에 따르면"
        elif len(pubs) == 1:
            pub_label = f"{pubs[0]} 보도에 따르면"
        else:
            pub_label = "관련 보도에 따르면"
        prefix = f"{date_str} {pub_label}" if date_str and date_str != "미확인" else pub_label

        clean_title = re.sub(r"(?:\.{2,}|…+)", " ", str(primary.get("title") or "")).strip()
        clean_title = re.sub(r"\s+", " ", clean_title).strip(" '‘’\"“”")

        cluster_sentences: List[str] = []
        seen_sent_tokens: List[set[str]] = []
        for art in cluster:
            for sent in _extract_complete_news_sentences(str(art.get("summary") or "")):
                if re.search(r"한국거래소에\s*따르면.*?\d+곳\s*관련\s*소식이", sent):
                    continue
                s_tok = _news_topic_tokens(sent, company_name)
                if any(len(s_tok & prev_tok) >= max(2, int(len(s_tok) * 0.6)) for prev_tok in seen_sent_tokens):
                    continue
                cluster_sentences.append(sent)
                seen_sent_tokens.append(s_tok)
                if len(cluster_sentences) >= 2:
                    break
            if len(cluster_sentences) >= 2:
                break

        if cluster_sentences:
            first_sent = cluster_sentences[0]
            title_core = clean_title[:10].strip()
            if clean_title and len(clean_title) <= 22 and title_core not in first_sent:
                lead = f"{prefix} '{clean_title}' 소식과 관련하여 {first_sent}"
            else:
                lead = f"{prefix} {first_sent}"
            if len(cluster_sentences) > 1:
                briefing_paragraphs.append(f"{lead} 또한 {cluster_sentences[1]}")
            else:
                briefing_paragraphs.append(lead)
        elif clean_title:
            briefing_paragraphs.append(f"{prefix} '{clean_title}' 관련 동향이 전해졌습니다.")

    return "\n".join(briefing_paragraphs).strip()


def synthesize_dynamic_financial_answer(
    message: str,
    intent: str,
    topic_switched: bool,
    evidence: Dict[str, Any],
) -> str:
    msg_lower = (message or "").strip().lower()
    live_quotes = evidence.get("liveQuotes") or {}

    if evidence.get('responseMode') == 'company_roles':
        return summarize_company_roles(evidence.get('companies') or [])

    # 1. General Greeting / System / Data Source Meta Question / Short Confirmation or Rejection / Attachment Summary
    if intent == "general":
        if evidence.get("reattachmentNotice"):
            return str(evidence["reattachmentNotice"])
        if evidence.get("documentSummaryText"):
            return str(evidence["documentSummaryText"])
        short_ack = evidence.get("shortAck")
        if short_ack == "proposal_declined":
            return "네, 관련 종목 탐색은 생략하겠습니다. 다른 궁금한 용어나 상장 기업·테마가 있으시면 언제든 말씀해 주세요."
        if short_ack == "ack_only":
            return "네, 확인했습니다. 추가로 궁금한 종목이나 산업 테마, 금융 용어가 생기면 언제든 편하게 질문해 주세요."
        if short_ack == "no_pending_proposal":
            return "네, 듣고 있습니다. 살펴보고 싶은 상장 기업명이나 산업 테마, 또는 궁금한 금융 용어를 말씀해 주세요."
        if any(w in msg_lower for w in ["mock", "모크", "목데이터", "가짜", "실제 데이터", "무슨 데이터", "어디 데이터", "출처"]):
            return (
                "현재 네이버 증권에서 시세·재무·뉴스 자료를 조회합니다.\n"
                "연간 확정 실적의 연결·별도 회계 기준은 가능한 경우 OpenDART 원금액과 대조해 확인하며, 네이버 재무 숫자를 교체하지 않습니다.\n"
                "KRX 직접 연동은 제공하지 않습니다. 뉴스는 기사 제목·요약을 활용하며 원문 전체로 취급하지 않습니다."
            )
        if any(w in msg_lower for w in ["고마워", "감사", "오케이", "알겠어"]):
            return "언제든 궁금한 상장 기업이나 산업 테마가 생기면 편하게 질문해 주세요. 실시간 시세와 공시 실적을 바탕으로 함께 살펴보겠습니다."
        return (
            "안녕하세요! 시세·재무·뉴스 자료를 살펴보는 대화형 금융 리서치 어시스턴트입니다.\n"
            "• 핵심 테마 탐색: AI 반도체, 로봇·자동화, 2차전지, 전력 인프라 등 주도 섹터의 밸류체인과 대표 상장사를 한눈에 정리해 드립니다.\n"
            "• 실시간 종목 분석·비교: 삼성전자, SK하이닉스, 한미반도체, 두산로보틱스, LG에너지솔루션, HD현대일렉트릭 등 국내 상장사의 실시간 주가·PER·PBR과 최근 실적 추이를 비교·평가합니다.\n"
            "• 아래 추천 질문을 눌러보시거나 궁금한 종목명·테마를 자유롭게 입력해 보세요."
        )

    # 2. Industry & Financial Term / Concept Explanation (Plan 08 Step 1: P08-01 ~ P08-06, P08-16, P08-18)
    if intent == "concept":
        concept_info = evidence.get("conceptInfo") or resolve_concept_entry(message)
        if concept_info and concept_info.get("answerText"):
            return concept_fallback_text(concept_info, evidence.get('answerRequirements') or extract_answer_requirements(message))
        return "지금은 이 용어의 설명을 제공하기 어렵습니다. 잠시 후 다시 물어봐 주세요."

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

    # Summarize the answer the user just read, without collecting a new result.
    if intent == "summary":
        return summarize_previous_answer(message, evidence)
    # 5. Broad Market Theme Discovery ("요즘 관심 가질 만한 테마주 알려줘", L06)
    if intent == "broad_theme":
        return (
            "관심 분야를 찾는 출발점으로 반도체·전력 인프라·로봇·2차전지를 살펴볼 수 있습니다. 다음은 사업 분야별 소개이며, 오늘의 상승률이나 투자 매력 순위는 아닙니다.\n"
            "• 반도체: 삼성전자·SK하이닉스의 메모리와 한미반도체의 제조 장비처럼 공급망 안의 역할을 비교할 수 있습니다.\n"
            "• 전력 인프라: HD현대일렉트릭·LS ELECTRIC 등 전력기기 기업의 사업과 실적을 살펴볼 수 있습니다.\n"
            "• 로봇·자동화: 두산로보틱스·레인보우로보틱스의 로봇과 에스피지·로보티즈의 구동 부품을 구분해 탐색할 수 있습니다.\n"
            "• 2차전지: LG에너지솔루션·삼성SDI의 배터리 셀과 포스코퓨처엠·에코프로비엠의 소재 사업을 비교할 수 있습니다."
        )

    # 6. Theme Exploration ("반도체 관련주 알려줘", "로봇 테마 찾아줘", "이거 말고 더 없어?", L02 / UI01 / P08-F1)
    if intent == "explore":
        theme = evidence.get("theme") or THEMES[0]
        companies = evidence.get("companies") or []
        previous_companies = evidence.get("previousCompanies") or []

        if evidence.get("candidateExhausted"):
            confirmed_list = previous_companies or [
                c for c in COMPANIES_LIST
                if c.get("themeId") == theme["id"] and not c.get("isVirtual")
            ]
            confirmed_names = ", ".join(c["name"] for c in confirmed_list if c.get("name"))
            role_groups: List[str] = []
            for c in confirmed_list:
                role_groups.append(f"{c['name']}({c.get('roleTag', '핵심 기업')})")
            role_summary = ", ".join(role_groups[:6])
            lead_pair = (
                f"{confirmed_list[-2]['name']}와 {confirmed_list[-1]['name']}"
                if len(confirmed_list) >= 2
                else (confirmed_list[0]["name"] if confirmed_list else "대표 종목")
            )
            return (
                f"현재 {theme['name']} 테마에서 근거가 확인된 상장 후보({confirmed_names})를 모두 안내해 드렸습니다.\n"
                f"• 확인된 공급망 역할 구성: {role_summary}\n"
                f"• 검증되지 않은 외부 기업명을 임의로 추가하지 않고, 이미 확인된 후보 중에서 세부 역할(셀·소재·장비·부품 등)을 좁혀 살펴보실 수 있습니다.\n\n"
                f"궁금한 세부 분야를 말씀해 주시거나, 앞서 제시된 기업 중 {lead_pair}의 실적·밸류에이션 비교 또는 개별 종목 심층 분석을 선택해 보세요."
            )

        if evidence.get("fetchFailed") and companies:
            comp_lines = [
                f"• {c['name']}({c.get('ticker', '-')} · {c.get('roleTag', '')}): {c.get('summary', '')} (테마 연결 근거: {c.get('SelectReason', '')})"
                for c in companies[:4]
            ]
            return (
                f"{theme['name']} 테마의 추가 후보인 {', '.join(c['name'] for c in companies[:4])}에 대해 외부 실시간 시세·재무 수집이 일시적으로 지연되어, 확인된 사업 역할과 테마 연결 근거만 먼저 안내해 드립니다.\n"
                + "\n".join(comp_lines)
                + "\n\n수집되지 않은 시세·재무 수치나 미검증 기업명을 임의로 생성하지 않았습니다. 개별 기업을 선택해 다시 조회하거나 비교 질문을 이어가실 수 있습니다."
            )

        lead_pair = (
            f"{companies[0]['name']}와 {companies[1]['name']}"
            if len(companies) >= 2
            else (companies[0]["name"] if companies else "대표 종목")
        )
        if evidence.get("isFollowUpExplore") and previous_companies:
            prev_names = ", ".join(c["name"] for c in previous_companies[:4] if c.get("name"))
            new_role_parts = [f"{c['name']}({c.get('roleTag', '핵심 기업')})" for c in companies[:4]]
            return f"앞서 살펴본 {prev_names} 외에 {theme['name']} 밸류체인에서 추가로 살펴볼 수 있는 상장 기업은 {', '.join(new_role_parts)}입니다."

        theme_id = theme.get("id", "")
        c_names = [c["name"] for c in companies[:4]]
        if theme_id == "secondary-battery" and len(c_names) >= 4:
            intro = (
                f"2차전지 테마는 전기차 및 에너지저장장치(ESS)에 탑재되는 '배터리 셀 제조사({c_names[0]}·{c_names[1]})'와 "
                f"핵심 원료를 공급하는 '양·음극재 소재사({c_names[2]}·{c_names[3]})'로 밸류체인이 구성됩니다."
            )
        elif theme_id == "semiconductor" and len(c_names) >= 4:
            intro = (
                f"AI·반도체 테마는 HBM·선단 메모리를 공급하는 '종합·메모리 반도체 기업({c_names[0]}·{c_names[1]})'과 "
                f"패키징·검사 공정을 뒷받침하는 '핵심 후공정 장비·부품사({c_names[2]}·{c_names[3]})'로 구성됩니다."
            )
        elif theme_id == "robotics" and len(c_names) >= 4:
            intro = (
                f"로봇·스마트팩토리 테마는 산업·협동·휴머노이드 로봇을 제작하는 '로봇 완제품 기업({c_names[0]}·{c_names[1]})'과 "
                f"정밀 제어의 핵심인 '감속기·액추에이터 부품사({c_names[2]}·{c_names[3]})'로 구분됩니다."
            )
        elif theme_id == "power-infra" and len(c_names) >= 4:
            intro = (
                f"전력설비·그리드 테마는 AI 데이터센터와 북미 노후 전력망 교체 수요를 이끄는 '초고압 변압기·차단기 주력 기업({c_names[0]}·{c_names[1]}·{c_names[2]})'과 "
                f"'배전·특수 변압기 강소기업({c_names[3]})'으로 나뉩니다."
            )
        else:
            role_parts = [f"{c['name']}({c.get('roleTag', '핵심 기업')})" for c in companies[:4]]
            intro = f"{theme['name']} 테마는 {', '.join(role_parts)} 등 핵심 밸류체인 상장사로 구성됩니다."

        return intro

    # 7. Peer Comparison ("삼성전자와 SK하이닉스 비교해줘", L05 / CT-03 / CT-04)
    if intent == "compare" and evidence.get("comparison"):
        comp = evidence["comparison"]
        if comp.get("comparable") is False:
            return comp["summary"]

        # The comparison service already checks matching periods and accounting
        # bases. Company position in the list is not evidence of business quality.
        return comp["summary"]

    # 8. Single Company Analyze / Evaluate
    companies = evidence.get("companies") or []
    target = companies[0] if companies else None
    if not target:
        return "분석할 대상 기업을 찾지 못했습니다. 궁금하신 상장 종목명(예: 삼성전자, SK하이닉스, 두산로보틱스, 현대차)이나 테마명을 입력해 주세요."

    # CT-02: Honest failure message when live fetch fails and no valid financial/quote/news data exists
    if evidence.get("fetchFailed") or (
        not evidence.get("financials") and not live_quotes and not evidence.get("news")
    ):
        return (
            f"{target['name']}({target.get('ticker', '-')})의 시세와 재무 자료를 현재 조회하지 못했습니다.\n"
            f"• 일시적인 외부 데이터 응답 지연이거나 결산 재무 표가 확인되지 않은 상태입니다.\n"
            f"• 다른 기업의 데이터를 대체 표시하지 않고 조회 실패 상태를 그대로 안내해 드립니다."
        )

    quote = live_quotes.get(target["id"])
    quote_avail = bool(quote and quote.get("quoteAvailable", quote.get("currentPrice") not in (None, "", "-", "0")))
    fs = evidence.get("financialSummary")
    financials = evidence.get("financials") or []
    has_fin_rows = bool(financials and fs and fs.get("latestPeriod") not in (None, "", "-"))
    news = evidence.get("news") or []

    # Check if user asked why profit/earnings changed (L04)
    is_why_profit_query = (
        any(w in msg_lower for w in ["왜", "이유", "원인", "변했", "변화", "증가한", "급증", "감소한"])
        and any(w in msg_lower for w in ["영업이익", "실적", "이익", "매출", "수익"])
    )
    if is_why_profit_query and has_fin_rows:
        return _build_verified_profit_change_answer(evidence, message)

    is_price_focused = any(
        w in msg_lower
        for w in ["주가", "시세", "현재가", "얼마", "시가총액", "시총", "per", "pbr", "벨류", "밸류", "등락"]
    )
    is_news_focused = any(
        w in msg_lower for w in ["뉴스", "기사", "이슈", "공시", "수주", "소식", "모멘텀"]
    )

    has_financial_request = any(
        word in msg_lower for word in ("실적", "재무", "매출", "영업이익", "순이익", "수익성", "추이", "분석", "현황")
    )
    is_price_only = is_price_focused and not has_financial_request and not is_news_focused

    if intent == "evaluate":
        per_str = (quote.get("perDisplay") or quote.get("per", "-")) if quote else "-"
        per_note = f" {quote['perWarning']}" if (quote and quote.get("perWarning")) else ""
        sections_out: List[str] = [
            f"{target['name']}({target.get('ticker', '-')})는 {target.get('roleTag', '핵심 사업')} 분야의 주요 상장사로, 최근 실적 추이와 밸류에이션·재무 지표를 종합한 평가입니다."
        ]
        if has_fin_rows:
            latest_row = financials[-1] if financials else {}
            ctrl_note = (
                f", 지배주주순이익 {latest_row['controllingNetIncomeFormatted']}"
                if latest_row.get("controllingNetIncomeFormatted")
                else (f", 당기순이익 {latest_row['netIncomeFormatted']}" if latest_row.get("netIncomeFormatted") and latest_row.get("netIncomeFormatted") != "자료 없음" else "")
            )
            if fs.get("periodTransitions"):
                change_text = explain_profit_change(evidence, message)
                sections_out.append(f"실적 흐름:\n{change_text}{ctrl_note}")
            else:
                sections_out.append(f"실적 흐름:\n{fs['trendSummary']}{ctrl_note}")
        else:
            sections_out.append("실적 흐름:\n확정 결산 재무 데이터가 현재 일부 확인되지 않아 공시 원문을 함께 점검해야 합니다.")

        if quote:
            price_part = f"현재가 {quote['currentPrice']}원({quote.get('changeRate', '-')})" if quote_avail else "현재가 미확인"
            opm_str = f"{fs['latestOperatingMargin']}%" if has_fin_rows else quote.get("operatingMarginLatest", "-")
            sections_out.append(
                f"밸류에이션:\n"
                f"조회 시각 {quote.get('fetchedAt', '-')} 기준 {price_part}, 시가총액 {quote.get('marketCap', '-')}(외국인 지분율 {quote.get('foreignRate', '-')})이며, "
                f"투자 지표는 PER {per_str}, PBR {quote.get('pbr', '-')}, ROE {quote.get('roe', '-')}, 영업이익률 {opm_str}, 부채비율 {quote.get('debtRatio', '-')}입니다. "
                f"{_VALUATION_READING}"
                f"{per_note}"
            )
        else:
            sections_out.append("밸류에이션:\n현재 실시간 시세 및 투자 지표가 일부 미확인 상태입니다.")

        if news:
            summarized_news = summarize_news_articles(news, target["name"])
            if summarized_news:
                sections_out.append("최근 소식:\n" + summarized_news)

        if quote and quote.get("perWarning"):
            risk_text = (
                f"{quote['perWarning']} "
                "영업이익 추이와 당기·지배주주순이익 및 부채비율 변화를 함께 점검하는 것이 중요합니다."
            )
        elif has_fin_rows and fs.get("latestOperatingProfit100M", 0) > 0:
            risk_text = (
                f"최근 결산 기준 영업흑자({fs.get('latestOperatingProfitFormatted')}, 영업이익률 {fs.get('latestOperatingMargin')}%)를 기록 중이며, "
                f"향후 분기 실적에서도 매출 성장과 영업이익률 유지 여부, 부채비율({quote.get('debtRatio', '-') if quote else '-'}) 추이를 함께 확인할 필요가 있습니다."
            )
        elif has_fin_rows:
            risk_text = (
                "영업손실이 확인되는 구간이므로 매출 외형 회복과 손실 축소 속도, 재무 건전성 지표를 면밀히 점검해야 합니다."
            )
        else:
            risk_text = "일부 재무 또는 시세 섹션이 확인되지 않았으므로 확보된 공시·보도 근거 범위 내에서만 참고하시기 바랍니다."

        sections_out.append(f"위험 요인:\n{risk_text}")
        return "\n\n".join(sections_out)

    if is_price_only and quote:
        per_str = quote.get("perDisplay") or quote.get("per", "-")
        per_warn_bullet = f"\n• 밸류에이션 해석 유의점: {quote['perWarning']}" if quote.get("perWarning") else ""
        if quote_avail:
            head_line = (
                f"조회 시각 {quote['fetchedAt']} 기준 {target['name']}({quote['ticker']})의 실시간 현재가는 {quote['currentPrice']}원이며 전일 대비 {quote['changePrice']}원({quote['changeRate']}) 등락 중입니다."
            )
        else:
            head_line = (
                f"조회 시각 {quote.get('fetchedAt', '-')} 기준 {target['name']}({quote.get('ticker', '-')})의 실시간 현재가는 일시적으로 미확인 상태이나, 확인된 투자·재무 지표를 안내해 드립니다."
            )
        return (
            f"{head_line}\n"
            f"• 시가총액 및 외국인 수급: 시가총액 {quote.get('marketCap', '-')} (외국인 지분율 {quote.get('foreignRate', '-')})\n"
            f"• 밸류에이션 지표: PER {per_str} / PBR {quote.get('pbr', '-')} / EPS {quote.get('eps', '-')} / BPS {quote.get('bps', '-')}\n"
            f"• 수익성 및 재무안정성: ROE {quote.get('roe', '-')} / 최근 영업이익률 {quote.get('operatingMarginLatest', '-')} / 부채비율 {quote.get('debtRatio', '-')}"
            f"{per_warn_bullet}"
        )

    if is_news_focused and news and not has_financial_request and not is_price_focused:
        summarized_news = summarize_news_articles(news, target["name"])
        return (
            f"{target['name']}의 최근 기업 활동 및 업황과 관련된 주요 뉴스·공시 요약입니다.\n"
            + "\n최근 소식:\n" + summarized_news
        )

    # 계획02 D03: Comprehensive 3-part Single-Stock Analysis when both quote and financials exist
    if quote and has_fin_rows:
        per_str = quote.get("perDisplay") or quote.get("per", "-")
        price_lead = (
            f"현재가 {quote['currentPrice']}원(전일 대비 {quote.get('changePrice', '-')}원, {quote.get('changeRate', '-')})"
            if quote_avail
            else "현재가 미확인"
        )
        latest_row = financials[-1] if financials else {}
        ctrl_net_part = (
            f", 지배주주순이익 {latest_row['controllingNetIncomeFormatted']}"
            if latest_row.get("controllingNetIncomeFormatted")
            else (
                f", 당기순이익 {latest_row['netIncomeFormatted']}"
                if latest_row.get("netIncomeFormatted") and latest_row.get("netIncomeFormatted") != "자료 없음"
                else ""
            )
        )
        out_blocks: List[str] = []
        if fs.get("periodTransitions"):
            change_parts = explain_profit_change(evidence, message).split("\n\n", 1)
            out_blocks.append(
                f"조회 시각 {quote.get('fetchedAt', '-')} 기준 {target['name']}({quote.get('ticker', '-')})는 {price_lead}, "
                f"시가총액 {quote.get('marketCap', '-')}(외국인 지분율 {quote.get('foreignRate', '-')})이며, {change_parts[0]}"
            )
            fin_detail = change_parts[1] if len(change_parts) > 1 else fs["trendSummary"]
            out_blocks.append(f"실적 흐름:\n{fin_detail}{ctrl_net_part}")
        else:
            out_blocks.append(
                f"조회 시각 {quote.get('fetchedAt', '-')} 기준 {target['name']}({quote.get('ticker', '-')})는 {price_lead}, "
                f"시가총액 {quote.get('marketCap', '-')}(외국인 지분율 {quote.get('foreignRate', '-')})입니다."
            )
            out_blocks.append(f"실적 흐름:\n{fs['trendSummary']}{ctrl_net_part}")

        per_warn_txt = f"\n{quote['perWarning']}" if quote.get("perWarning") else ""
        out_blocks.append(
            f"밸류에이션:\n"
            f"PER {per_str}, PBR {quote.get('pbr', '-')}, EPS {quote.get('eps', '-')}, BPS {quote.get('bps', '-')}, "
            f"ROE {quote.get('roe', '-')}, 부채비율 {quote.get('debtRatio', '-')}{per_warn_txt}\n"
            f"{_VALUATION_READING}"
        )
        if news:
            summarized_news = summarize_news_articles(news, target["name"])
            if summarized_news:
                out_blocks.append("최근 소식:\n" + summarized_news)
        return "\n\n".join(out_blocks)

    paragraphs = []
    if has_fin_rows and fs.get("periodTransitions"):
        change = explain_profit_change(evidence, message).split('\n\n', 1)
        paragraphs.append(change[0])
        if len(change) > 1:
            paragraphs.append('실적 흐름:\n' + change[1])
    elif has_fin_rows:
        paragraphs.append(f"{target['name']}: {fs['trendSummary']}")
    elif quote_avail:
        paragraphs.append(
            f"조회 시각 {quote.get('fetchedAt', '-')} 기준 {target['name']}의 현재가는 {quote['currentPrice']}원({quote.get('changeRate', '-')})입니다. 결산 재무 표는 현재 확인되지 않아 시세 중심으로 안내해 드립니다."
        )
    elif news:
        paragraphs.append(
            f"{target['name']}의 실시간 시세 및 결산 재무 표가 현재 일부 미확인 상태여서, 확인된 최근 주요 소식을 먼저 안내해 드립니다."
        )
    if news:
        summarized_news = summarize_news_articles(news, target["name"])
        if summarized_news:
            paragraphs.append(f"최근 소식:\n{summarized_news}")
    return "\n\n".join(paragraphs)


def build_suggestions(intent: str, evidence: Dict[str, Any]) -> List[Dict[str, str]]:
    """Builds context-aware follow-up suggestions using ONLY real KRX stocks by default."""
    if intent == "market_summary":
        return [{"id": "world-market-brief", "text": WORLD_BRIEF_PROMPT, "intent": "market_brief"}]
    if intent == "clarify":
        cands = evidence.get("candidateCompanies") or []
        if len(cands) >= 2:
            c1, c2 = cands[0], cands[1]
            return [
                {"id": "sug-1", "text": f"{c1['name']} 투자 매력도와 실적 평가해줘", "intent": "evaluate"},
                {"id": "sug-2", "text": f"{c2['name']} 투자 매력도와 실적 평가해줘", "intent": "evaluate"},
                {"id": "sug-3", "text": f"{c1['name']}와 {c2['name']} 세 줄로 요약해줘", "intent": "summary"},
            ]

    theme = evidence.get("theme")
    companies = evidence.get("companies") or []
    previous_companies = evidence.get("previousCompanies") or []
    real_companies = [c for c in companies if not c.get("isVirtual")]
    active_list = real_companies if real_companies else companies
    if not active_list and previous_companies:
        active_list = [c for c in previous_companies if not c.get("isVirtual")] or previous_companies

    if intent == "concept":
        concept_info = evidence.get("conceptInfo")
        if concept_info and concept_info.get("suggestions"):
            return list(concept_info["suggestions"])
        req_msg = str(evidence.get("requestMessage") or "")
        if req_msg:
            resolved_c = resolve_concept_entry(req_msg)
            if resolved_c.get("suggestions"):
                return list(resolved_c["suggestions"])

    if intent in ("general", "concept", "broad_theme"):
        if theme and intent == "general":
            theme_comps = active_list or [
                c for c in COMPANIES_LIST
                if c.get("themeId") == theme.get("id") and not c.get("isVirtual")
            ]
            if len(theme_comps) >= 2:
                tc1, tc2 = theme_comps[0], theme_comps[1]
                return [
                    {"id": "sug-1", "text": f"{tc1['name']} 현재 주가와 최근 실적 분석해줘", "intent": "analyze"},
                    {"id": "sug-2", "text": f"{tc1['name']}와 {tc2['name']} 실적·밸류에이션 비교해줘", "intent": "compare"},
                    {"id": "sug-3", "text": f"{theme['name']} 다른 관련주는 더 없어?", "intent": "explore"},
                ]
        return [
            {"id": "sug-1", "text": "삼성전자 현재 주가와 최근 실적 분석해줘", "intent": "analyze"},
            {"id": "sug-2", "text": "SK하이닉스와 삼성전자 실적·밸류에이션 비교해줘", "intent": "compare"},
            {"id": "sug-3", "text": "반도체 테마 대표 상장주 알려줘", "intent": "explore"},
            {"id": "sug-4", "text": "전력설비 테마 대표 종목 보여줘", "intent": "explore"},
        ]

    c1 = active_list[0] if len(active_list) > 0 else None
    c2 = active_list[1] if len(active_list) > 1 else None

    if intent == "explore":
        if evidence.get("candidateExhausted") and len(active_list) >= 2:
            # Use the most recently explored candidates in the current theme
            p1, p2 = active_list[-2], active_list[-1]
            return [
                {"id": "sug-1", "text": f"{p1['name']} 현재 주가와 실적 분석해줘", "intent": "analyze"},
                {"id": "sug-2", "text": f"{p1['name']}와 {p2['name']} 실적·밸류에이션 비교해줘", "intent": "compare"},
                {"id": "sug-3", "text": f"{p1['name']} 지금 투자 매력도 종합 평가해줘", "intent": "evaluate"},
            ]
        if c1:
            if c2:
                peer_name = c2["name"]
            elif previous_companies:
                peer_name = previous_companies[0]["name"]
            else:
                same_theme_peers = [
                    c for c in COMPANIES_LIST
                    if theme and c.get("themeId") == theme.get("id") and c["id"] != c1["id"] and not c.get("isVirtual")
                ]
                peer_name = same_theme_peers[0]["name"] if same_theme_peers else "동종 업계 경쟁사"
            suggestions = [
                {"id": "sug-1", "text": f"{c1['name']} 현재 주가와 실적 분석해줘", "intent": "analyze"},
                {"id": "sug-2", "text": f"{c1['name']}와 {peer_name} 실적·밸류에이션 비교해줘", "intent": "compare"},
                {"id": "sug-3", "text": f"{c1['name']} 지금 투자 매력도 종합 평가해줘", "intent": "evaluate"},
            ]
            if theme and not evidence.get("candidateExhausted"):
                suggestions.append(
                    {"id": "sug-4", "text": f"{theme['name']} 다른 관련주는 더 없어?", "intent": "explore"}
                )
            return suggestions

    if intent == "compare" and c1 and c2:
        t_name = theme["name"] if theme and theme.get("name") else None
        sug_list = [
            {"id": "sug-1", "text": f"{c1['name']} 최근 핵심 뉴스와 투자 매력도 평가해줘", "intent": "evaluate"},
            {"id": "sug-2", "text": f"{c2['name']} 실시간 주가와 재무 추이 자세히 보여줘", "intent": "analyze"},
            {"id": "sug-3", "text": "방금 비교한 내용 세 줄로 요약해줘", "intent": "summary"},
        ]
        if t_name:
            sug_list.append({"id": "sug-4", "text": f"{t_name} 다른 관련주는 더 없어?", "intent": "explore"})
        return sug_list

    if intent in ("analyze", "evaluate", "summary") and c1:
        peer_id = DEFAULT_REAL_PEER_MAP.get(c1["id"])
        peer_comp = COMPANIES.get(peer_id) if peer_id else None
        if not peer_comp and theme:
            same_theme_peers = [
                c for c in COMPANIES_LIST
                if c.get("themeId") == theme.get("id") and c["id"] != c1["id"] and not c.get("isVirtual")
            ]
            if same_theme_peers:
                peer_comp = same_theme_peers[0]
        peer_name = peer_comp["name"] if peer_comp else "동종 업계 경쟁사"
        t_name = theme["name"] if theme and theme.get("name") else None

        if intent == "analyze":
            sugs = [
                {"id": "sug-1", "text": f"{c1['name']} 종합 투자 매력도와 리스크 평가해줘", "intent": "evaluate"},
                {"id": "sug-2", "text": f"{c1['name']}와 {peer_name} 실적·밸류에이션 비교해줘", "intent": "compare"},
                {"id": "sug-3", "text": f"{c1['name']} 핵심 내용 세 줄로 요약해줘", "intent": "summary"},
            ]
        elif intent == "evaluate":
            sugs = [
                {"id": "sug-1", "text": f"{c1['name']}와 {peer_name} 실적·밸류에이션 비교해줘", "intent": "compare"},
                {"id": "sug-2", "text": f"{c1['name']} 현재 주가와 실적 분석해줘", "intent": "analyze"},
                {"id": "sug-3", "text": f"{c1['name']} 핵심 내용 세 줄로 요약해줘", "intent": "summary"},
            ]
        else:
            if c2:
                sugs = [
                    {"id": "sug-1", "text": f"{c1['name']} 지금 투자 매력도 종합 평가해줘", "intent": "evaluate"},
                    {"id": "sug-2", "text": f"{c2['name']} 현재 주가와 실적 분석해줘", "intent": "analyze"},
                ]
            else:
                sugs = [
                    {"id": "sug-1", "text": f"{c1['name']}와 {peer_name} 실적·밸류에이션 비교해줘", "intent": "compare"},
                    {"id": "sug-2", "text": f"{c1['name']} 지금 투자 매력도 종합 평가해줘", "intent": "evaluate"},
                ]
            if t_name:
                sugs.append({"id": "sug-3", "text": f"{t_name} 다른 관련주는 더 없어?", "intent": "explore"})
        return sugs

    return [
        {"id": "sug-1", "text": f"{c1['name'] if c1 else '삼성전자'} 현재 주가와 실적 추이 분석해줘", "intent": "analyze"},
        {"id": "sug-2", "text": "SK하이닉스와 삼성전자 실적 비교해줘", "intent": "compare"},
        {"id": "sug-3", "text": "반도체 테마 대표 상장주 알려줘", "intent": "explore"},
    ]


def _build_attachment_reference_note(evidence: Dict[str, Any]) -> str:
    turn_atts = evidence.get("_turnAttachments") or []
    if not turn_atts:
        return ""
    att_names = ", ".join(a["filename"] for a in turn_atts if a.get("filename"))
    notes: List[str] = []
    for a in turn_atts:
        first_line = next((ln.strip() for ln in str(a.get("text") or "").splitlines() if ln.strip()), "")
        if first_line:
            notes.append(f"{a.get('filename', '첨부 문서')}({first_line[:120]})")
    detail = " / ".join(notes) if notes else att_names
    return (
        f"첨부 문서 참고 ({att_names}):\n"
        f"사용자가 첨부한 문서 {detail} 내용을 참고 맥락으로 반영했으며, "
        f"위의 시세·재무 수치는 공식 조회 자료를 기준으로 구분해 표시했습니다."
    )


async def process_chat_message(
    message: str,
    conversation_id: Optional[str] = None,
    client_context: Optional[Dict[str, Any]] = None,
    session_id: Optional[str] = None,
    attachments: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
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

    raw_message = (message or "").strip()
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

    try:
        if client_context:
            await conversation_repo.update_context(
                conv_id, client_context, session_id=session_id
            )
            conversation = await conversation_repo.get_or_create_conversation(conv_id, session_id=session_id)

        prior_messages = list(conversation.get("messages") or [])
        had_prior_attachments = any(bool(m.get("attachments")) for m in prior_messages)
        reattachment_needed = is_reattachment_needed_query(
            message, bool(runtime_attachments), had_prior_attachments
        )
        doc_summary_only = is_document_summary_intent(message, bool(runtime_attachments))

        if reattachment_needed or doc_summary_only:
            response_mode = ''
            intent = "general"
            target_theme_id = conversation["context"].get("themeId")
            target_company_ids: List[str] = []
            candidate_company_ids: List[str] = []
            previous_company_ids: List[str] = []
            is_follow_up_explore = False
            candidate_exhausted = False
            topic_switched = False
            preferred_canvas_tab = "overview"
            is_canvas_explicit = False
            effective_message = message
            short_ack = None
            concept_info = None
            next_context = deepcopy(conversation["context"])
            next_context["intent"] = "general"
            await conversation_repo.update_context(
                conv_id, next_context, session_id=session_id
            )
        else:
            resolution = resolve_context(message, conversation["context"])
            response_mode = resolution.get('responseMode', '')
            intent = resolution["intent"]
            target_theme_id = resolution["targetThemeId"]
            target_company_ids = resolution["targetCompanyIds"]
            candidate_company_ids = resolution.get("candidateCompanyIds") or []
            previous_company_ids = resolution.get("previousCompanyIds") or []
            is_follow_up_explore = bool(resolution.get("isFollowUpExplore", False))
            candidate_exhausted = bool(resolution.get("candidateExhausted", False))
            topic_switched = resolution["topicSwitched"]
            preferred_canvas_tab = resolution["preferredCanvasTab"]
            is_canvas_explicit = bool(resolution.get("isCanvasExplicit", False))
            effective_message = str(resolution.get("effectiveMessage") or message)
            short_ack = resolution.get("shortAck")
            concept_info = resolution.get("conceptInfo")
            await conversation_repo.update_context(
                conv_id, resolution["nextContext"], session_id=session_id
            )

        user_msg_id = f"msg-user-{int(time.time() * 1000)}"
        user_msg_record: Dict[str, Any] = {
            "id": user_msg_id,
            "role": "user",
            "content": message,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        if attachment_meta_list:
            user_msg_record["attachments"] = deepcopy(attachment_meta_list)
        await conversation_repo.append_message(
            conv_id, user_msg_record, session_id=session_id
        )

        evidence = None
        reuse_previous_answer = False
        previous_answer = next((m for m in reversed(prior_messages) if m.get("role") == "assistant"), {})

        if reattachment_needed:
            evidence = {
                "intent": "general",
                "theme": None,
                "companies": [],
                "financials": [],
                "news": [],
                "sources": [],
                "liveQuotes": {},
                "isLive": False,
                "reattachmentNotice": (
                    "첨부 문서는 업로드한 해당 질문 턴에서만 일회성으로 사용되며 서버나 대화 기록에 원문이 저장되지 않습니다. "
                    "이전 첨부 파일에 대해 추가로 질문하시려면 파일을 다시 첨부해 주세요."
                ),
            }
        elif doc_summary_only:
            evidence = {
                "intent": "general",
                "theme": None,
                "companies": [],
                "financials": [],
                "news": [],
                "sources": [
                    {
                        "id": f"att-src-{i}",
                        "sourceId": f"att-src-{i}",
                        "type": "attachment",
                        "title": f"사용자 첨부 문서 ({att['filename']})",
                        "shortLabel": f"사용자 첨부 문서 · {att['filename']}",
                        "publisher": "사용자 직접 첨부 (외부 검증 출처 아님)",
                        "date": "현재 턴 일회성 참고",
                        "snippet": "첨부 파일 내용은 현재 질문 답변에만 일회성으로 사용되며 공식 공시·보도 출처가 아닙니다.",
                    }
                    for i, att in enumerate(runtime_attachments)
                ],
                "liveQuotes": {},
                "isLive": False,
                "_documentSummaryOnly": True,
            }
        elif intent == "market_brief":
            evidence = {"marketBrief": await load_market_brief()}
        elif intent == "market_summary":
            evidence = {"marketSummary": await load_domestic_summary()}
        elif intent == "summary" and previous_answer.get("resultId"):
            previous_result = await analysis_result_repo.get_result(previous_answer["resultId"])
            previous_ids = [c["id"] for c in (previous_result or {}).get("companies", [])]
            requested = requested_periods(effective_message)
            comparison = (previous_result or {}).get('comparison')
            same_periods = True  # Preserve the existing single-company reuse policy.
            if requested and isinstance(comparison, dict):
                selection = comparison.get('selection') or {}
                same_periods = False
                if isinstance(selection, dict):
                    selected = [p for p in (selection.get('fromPeriod'), selection.get('toPeriod')) if p]
                    same_periods = requested == selection.get('requested') or (
                        len(requested[-2:]) == len(selected)
                        and all(row_matches_period({'period': period, 'periodType': selection.get('periodType')}, wanted)
                                and ('Q' in wanted or selection.get('periodType') == 'annual')
                                for period, wanted in zip(selected, requested[-2:])))
            if (previous_result and previous_result.get("intent") not in MARKET_INTENTS
                    and set(previous_ids) == set(target_company_ids) and same_periods):
                evidence = deepcopy(previous_result)
                reuse_previous_answer = True

        if evidence is None:
            if response_mode == 'company_roles':
                previous = await analysis_result_repo.get_result(previous_answer.get('resultId', ''))
                by_id = {c['id']: deepcopy(c) for c in (previous or {}).get('companies', [])}
                evidence = {
                    'companies': [by_id.get(cid, deepcopy(COMPANIES.get(cid, {}))) for cid in target_company_ids],
                    'sources': [deepcopy(s) for s in (previous or {}).get('sources', []) if s.get('type') != 'news'],
                    'theme': (previous or {}).get('theme'), 'responseMode': response_mode,
                    'financials': [], 'news': [], 'liveQuotes': {},
                }
            elif is_follow_up_explore or candidate_exhausted or previous_company_ids:
                try:
                    evidence = await plan_evidence(
                        intent, target_theme_id, target_company_ids,
                        candidate_company_ids=candidate_company_ids,
                        request_message=effective_message,
                        previous_company_ids=previous_company_ids,
                        is_follow_up_explore=is_follow_up_explore,
                        candidate_exhausted=candidate_exhausted,
                    )
                except TypeError:
                    evidence = await plan_evidence(
                        intent, target_theme_id, target_company_ids,
                        candidate_company_ids=candidate_company_ids,
                        request_message=effective_message,
                    )
            else:
                evidence = await plan_evidence(
                    intent, target_theme_id, target_company_ids,
                    candidate_company_ids=candidate_company_ids,
                    request_message=effective_message,
                )

        evidence["intent"] = intent
        evidence["requestMessage"] = effective_message
        evidence["originalMessage"] = message
        evidence['answerRequirements'] = extract_answer_requirements(message)
        if short_ack:
            evidence["shortAck"] = short_ack
        if concept_info:
            evidence["conceptInfo"] = concept_info
        if runtime_attachments:
            evidence["_turnAttachments"] = runtime_attachments
            evidence["_turnAttachmentTexts"] = [a["text"] for a in runtime_attachments]
            if not doc_summary_only:
                existing_sources = list(evidence.get("sources") or [])
                for i, att in enumerate(runtime_attachments):
                    existing_sources.append({
                        "id": f"att-src-{i}",
                        "type": "attachment",
                        "title": f"사용자 첨부 문서 ({att['filename']})",
                        "shortLabel": f"사용자 첨부 문서 · {att['filename']}",
                        "publisher": "사용자 직접 첨부 (외부 검증 출처 아님)",
                        "date": "현재 턴 일회성 참고",
                        "snippet": "첨부 파일 내용은 현재 질문 답변에만 일회성으로 사용되며 공식 공시·보도 출처가 아닙니다.",
                    })
                evidence["sources"] = existing_sources

        if intent == "summary":
            evidence["previousAnswer"] = previous_answer.get("content", "") if reuse_previous_answer else ""
            evidence["previousSections"] = deepcopy(previous_answer.get("answerSections") or []) if reuse_previous_answer else ""
            evidence["previousQuestion"] = next((m.get("content", "") for m in reversed(prior_messages) if m.get("role") == "user"), "") if reuse_previous_answer else ""

        # For clarify, candidate exhaustion, short ack, known glossary terms, document summary, or failed fetch, use deterministic response directly; otherwise call Groq and verify
        groq_out = None
        calculated_profit = uses_calculated_profit_explanation(effective_message, intent, evidence)
        incompatible_comparison = (evidence.get("comparison") or {}).get("comparable") is False
        is_known_concept = bool(intent == "concept" and concept_info and concept_info.get("isKnownGlossaryTerm"))
        fixed_concept = is_known_concept and not requires_concept_generation(message, concept_info, evidence['answerRequirements'])
        if (
            not evidence.get("fetchFailed")
            and not evidence.get("candidateExhausted")
            and not calculated_profit
            and not incompatible_comparison
            and not short_ack
            and not fixed_concept
            and response_mode != 'company_roles'
            and not reattachment_needed
            and intent not in ("clarify", "broad_theme", "summary", *MARKET_INTENTS)
        ):
            groq_out = await generate_groq_response(
                user_message=effective_message,
                intent=intent,
                topic_switched=topic_switched,
                evidence=evidence,
                history=prior_messages,
            )

        if intent == "market_brief":
            raw_answer = market_brief_text(evidence["marketBrief"])
            gen_meta = {"mode": "rule_based", "reason": "world_market_evidence"}
        elif intent == "market_summary":
            raw_answer = market_brief_text(evidence["marketSummary"])
            gen_meta = {"mode": "rule_based", "reason": "domestic_market_evidence"}
        elif groq_out and groq_out.get("text"):
            raw_answer = groq_out["text"]
            gen_meta = {
                "mode": "groq",
                "model": groq_out.get("model", "openai/gpt-oss-20b"),
            }
        elif doc_summary_only:
            raw_answer = DOCUMENT_SUMMARY_UNAVAILABLE
            gen_meta = {
                "mode": "rule_based",
                "model": "deterministic-financial-engine",
                "reason": "document_summary_unavailable",
            }
            if groq_out:
                gen_meta["providerStatus"] = groq_out.get("mode")
                gen_meta["validationErrors"] = groq_out.get("validationErrors", [])
                gen_meta["providerErrors"] = groq_out.get("providerErrors", [])
        else:
            raw_answer = synthesize_dynamic_financial_answer(
                message=effective_message,
                intent=intent,
                topic_switched=topic_switched,
                evidence=evidence,
            )
            gen_meta = {
                "mode": "rule_based",
                "model": "deterministic-financial-engine",
            }
            if calculated_profit:
                gen_meta["reason"] = "calculated_financial_change"
            elif incompatible_comparison:
                gen_meta["reason"] = "incompatible_comparison"
            elif evidence.get("candidateExhausted"):
                gen_meta["reason"] = "candidate_exhausted"
            elif short_ack:
                gen_meta["reason"] = f"short_ack:{short_ack}"
            elif is_known_concept:
                gen_meta["reason"] = "verified_glossary_term"
            elif reattachment_needed:
                gen_meta["reason"] = "reattachment_needed"
            if groq_out:
                gen_meta["reason"] = groq_out.get("mode", "empty_response")
                gen_meta["validationErrors"] = groq_out.get("validationErrors", [])
                gen_meta["providerStatus"] = groq_out.get("status")
                gen_meta["providerErrors"] = groq_out.get("providerErrors", [])
                gen_meta["retryAfter"] = groq_out.get("retryAfter")

        answer_text = verify_and_refine_answer(raw_answer, effective_message, intent, evidence)
        if runtime_attachments and not doc_summary_only:
            att_note = _build_attachment_reference_note(evidence)
            if att_note and "첨부 문서 참고" not in answer_text:
                answer_text = f"{answer_text}\n\n{att_note}"

        # Strip transient attachment raw text before persisting anywhere (P08-13)
        evidence.pop("_turnAttachments", None)
        evidence.pop("_turnAttachmentTexts", None)
        evidence.pop("_documentSummaryOnly", None)

        answer_sections = build_answer_sections(answer_text, intent, gen_meta.get('reason', ''))
        reading_blocks = build_reading_blocks(
            answer_text, comparison=str((concept_info or {}).get('conceptKey', '')).startswith('compare:')
        ) if intent == 'concept' or response_mode == 'company_roles' else []

        canvas_available = (
            intent in ("explore", "analyze", "compare", "evaluate", "summary")
            and bool(evidence.get("companies"))
            and not evidence.get("fetchFailed")
        )
        market_field = "marketSummary" if intent == "market_summary" else "marketBrief"
        market_report = evidence.get(market_field)
        result_id = f"res-{uuid4().hex}" if canvas_available or market_report else ""

        stored_result = None
        if market_report:
            has_market_sources = market_report.get("sources") or any(
                issue["sources"] for issue in market_report.get("issues", [])
            )
            stored_result = {
                "resultId": result_id,
                "conversationId": conv_id,
                "sessionId": (session_id or "default-session").strip() or "default-session",
                "intent": intent,
                "mode": "live" if has_market_sources else "unavailable",
                market_field: market_report,
                "createdAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
            await analysis_result_repo.save_result(stored_result)
        elif canvas_available:
            stored_result = {
                "resultId": result_id,
                "conversationId": conv_id,
                "sessionId": (session_id or "default-session").strip() or "default-session",
                "question": effective_message,
                "originalQuestion": message,
                "effectiveQuestion": effective_message,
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
                "primaryNews": evidence.get("primaryNews") or [],
                "news": evidence.get("news") or [],
                "comparison": evidence.get("comparison"),
                "sources": evidence.get("sources") or [],
                "liveQuotes": evidence.get("liveQuotes") or {},
                "isLive": evidence.get("isLive", True),
                "missingSections": list(evidence.get("missingSections") or []),
                "collectionIssues": list(evidence.get("collectionIssues") or []),
                "generationMeta": gen_meta,
                "causalEvidence": deepcopy(evidence.get("causalEvidence") or []),
                "answerSections": deepcopy(answer_sections),
                "attachments": deepcopy(attachment_meta_list),
                "createdAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
            await analysis_result_repo.save_result(stored_result)

        suggestions = build_suggestions(intent, evidence)
        assistant_msg = {
            "id": f"msg-ai-{int(time.time() * 1000)}",
            "role": "assistant",
            "content": answer_text,
            "question": effective_message,
            "originalQuestion": message,
            "effectiveQuestion": effective_message,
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
            "missingSections": list(evidence.get("missingSections") or []),
            "collectionIssues": list(evidence.get("collectionIssues") or []),
            "generationMeta": gen_meta,
            "causalEvidence": deepcopy(evidence.get("causalEvidence") or []),
            "answerSections": answer_sections,
            "readingBlocks": reading_blocks,
            "responseMode": response_mode,
            "attachments": deepcopy(attachment_meta_list),
            "suggestions": suggestions,
        }
        if market_report:
            assistant_msg[market_field] = market_report
        await conversation_repo.append_message(
            conv_id, assistant_msg, session_id=session_id
        )

        computed_title = compute_conversation_title(
            intent=intent,
            first_question=effective_message,
            theme=evidence.get("theme"),
            companies=evidence.get("companies") or [],
        )
        await conversation_repo.finalize_turn_metadata(
            conv_id, computed_title, session_id=session_id
        )

        updated_conv = await conversation_repo.get_or_create_conversation(conv_id, session_id=session_id)
        return {
            "conversationId": conv_id,
            "context": updated_conv["context"],
            "message": assistant_msg,
            "result": stored_result,
        }
    finally:
        conversation_repo.release_conversation_lock(conv_id)

