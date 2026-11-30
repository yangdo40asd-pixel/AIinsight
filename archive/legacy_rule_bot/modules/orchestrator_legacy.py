"""
7-Step Conversational Orchestrator Service.
- Handles natural greetings, meta/data-source questions, financial concepts (PER/PBR/ROE/EPS/BPS),
  broad theme discovery, real KRX stock exploration, deep financial/price analysis, peer comparison,
  3-line summaries (`summary`), and ambiguous pronoun clarification (`clarify`).
- Enforces strict period-bound numerical verification, news relevance filtering, and investment-verdict guardrails.
"""
from __future__ import annotations
import asyncio
import logging
import re
from urllib.parse import urlsplit
import time
from copy import deepcopy
from uuid import uuid4
from typing import Any, Dict, List, Optional
from backend.adapters.catalog import THEMES, COMPANIES, COMPANIES_LIST
from backend.adapters.listed_products import cached_direct_match_count, ensure_directory_loaded
from backend.adapters.market_client import COMPANY_NEWS_ALIASES
from backend.services.chat.context_resolver import DEFAULT_REAL_PEER_MAP, resolve_context
from backend.services.chat.turn_planning import pending_company_request, plan_contextual_turn
from backend.services.chat.term_glossary import resolve_concept_entry
from backend.services.chat.conversation_history import compute_conversation_title
from backend.services.finance.result_data import is_forecast_row, requested_price_history_period, select_price_history
from backend.services.documents.attachment_service import (
    DOCUMENT_SUMMARY_UNAVAILABLE,
    prepare_turn_attachments,
    is_document_summary_intent,
    is_reattachment_needed_query,
)
from backend.services.finance.financial_service import plan_evidence
from backend.services.finance.financial_periods import asks_for_performance_comparison, company_performance_scope, preceding_quarter, requested_annual_years, requested_periods, row_matches_period
from backend.llm.generation import generate_response
from backend.core.execution_trace import finish_turn_trace, record_trace_step, reset_turn_trace, start_turn_trace
from backend.core.provider_guard import reset_turn_cooldowns, restore_turn_cooldowns
from backend.llm.turn_output import industry_compound_subject_pattern, news_article_role, news_market_driver
from backend.services.chat.industry_context import INDUSTRY_FOCUS, normalize_user_message
from backend.services.chat.industry_answer import write_industry_answer
from backend.services.chat.industry_discovery import discover_industry_companies
from backend.services.chat.answer_policy import (
    build_performance_results, explain_comparison_profitability, explain_profit_change,
    explain_quarterly_change, performance_results_text, requested_summary_lines,
    summarize_previous_answer, uses_calculated_profit_explanation,
)
from backend.services.chat.answer_presentation import build_answer_sections, build_reading_blocks
from backend.services.chat.answer_requirements import extract_answer_requirements, news_answer_layout
from backend.services.chat.response_scope import resolve_response_scope
from backend.services.chat.concept_response import concept_fallback_text
from backend.services.finance.company_roles import company_role_group, describe_company_role, summarize_company_roles
from backend.services.chat.casual_bridge import build_casual_bridge
from backend.services.chat.intent_router import infer_ambiguous_intent
from backend.services.chat.routing_policy import PENDING_AXIS_CHOICES, should_invoke_intent_router, uses_listed_discovery_gate
from backend.services.chat.question_scope import SCOPE_NOTICES, scope_guidance_plan
from backend.services.market.market_brief import (
    MARKET_INTENTS, WORLD_BRIEF_PROMPT, load_domestic_summary, load_market_brief, market_brief_text,
    compact_domestic_summary, market_refresh, market_sources,
)
from backend.services.market.market_generation import build_market_generation, merge_market_generation
from db.repositories import TurnPersistenceError, UnknownConversationError, conversation_repo, analysis_result_repo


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
        if re.search(r"독점|사상\s*최대|글로벌\s*1위", cleaned):
            return sanitize_answer_text(synthesize_dynamic_financial_answer(message, intent, False, evidence))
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
        (r"화제다\.?$", "화제가 됐습니다."),
        (r"내놨다\.?$", "내놨습니다."),
        (r"한다\.?$", "합니다."),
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


_NEWS_RESPONSE_MODES = {"company_news", "news_refresh", "news_direct", "news_facts", "news_original"}
_PERFORMANCE_SCOPES = {"annual_results": "annual", "quarterly_results": "quarter"}
_FOCUSED_RESPONSE_MODES = _NEWS_RESPONSE_MODES | _PERFORMANCE_SCOPES.keys() | SCOPE_NOTICES.keys() | {
    "profitability", "profitability_cause", "financial_change", "previous_sources", "market_certainty", "company_group", "business_roles", "valuation_reading", "price_trend",
    "industry_discovery", "quote_lookup",
}


def _performance_periods(previous: dict[str, Any]) -> list[str]:
    results = previous.get("quarterlyResults") or previous.get("annualResults") or {}
    displayed = len(results.get("periodSummaries") or [])
    return results.get("selectedPeriods") or [
        period for column in (results.get("columns") or [])[1:displayed + 1]
        for period in requested_periods(column)[:1]
    ]


def _period_follow_up_request(message: str, previous: dict[str, Any]) -> str:
    periods = _performance_periods(previous)
    if re.search(r"지난\s*분기|전\s*분기|직전\s*분기", message):
        anchor = next((period for period in reversed(periods) if "Q" in period), None)
        year, quarter = preceding_quarter(anchor).split("Q")
        return f"{year}년 {quarter}분기 실적"
    if re.search(r"이익\s*(?:쪽은|은|는|도)", message) and periods:
        year, _, quarter = periods[-1].partition("Q")
        return f"{year}년 {quarter}분기 영업이익" if quarter else f"{year}년 연간 영업이익"
    return f"{message.rstrip('?？.!')} 실적"
_NEWS_ORDINAL = re.compile(r"(첫|두|둘|세|셋|네|넷|[1-4])\s*(?:번\s*째|째|번)")
_FORWARD_LOOKING = re.compile(r"전망|기대|예상|가능성|관측|추정|계획|목표|예정|나선다|노린다|노립니다")
_REPORTED_TARGET_CHANGE = re.compile(r"목표\s*(?:주가|가).{0,32}(?:낮췄|올렸|(?:하향|상향)\s*(?:조정|했))")
_FUTURE_COMMITMENT = re.compile(r"(?:향후|앞으로|\d+\s*년간).{0,55}(?:지원|투자|투입|확대|집행)(?:한다|합니다|하기로|할)\b")

_COMPLETED_ACTION = re.compile(
    r"(?P<prefix>.*?)(?P<action>유지|완료|체결|발표|가동|출시|채택|제출|공개|확정|기록|달성)"
    r"(?:하며|했고|했으며|하였고|하였으며)\s+(?P<rest>.+)"
)


def _reported_completed_action(sentence: str) -> str:
    """Isolate a reported completed clause only when its verb and boundary are explicit."""
    reported_state = re.fullmatch(r"(?P<subject>[^.!?]+?)(?P<verb>계약을\s*맺|(?:계약|협약)을\s*체결했)(?:은|던)?\s*(?:상태였는데|상태이며|상태에서|는데|으며),?\s+(?P<rest>.+)", sentence)
    if reported_state and _FORWARD_LOOKING.search(reported_state["rest"]) and not _FORWARD_LOOKING.search(reported_state["subject"]):
        ending = "었습니다." if reported_state["verb"].endswith("맺") else "습니다."
        return f"{reported_state['subject']}{reported_state['verb']}{ending}"
    clause = _COMPLETED_ACTION.fullmatch(sentence)
    if not clause or _FORWARD_LOOKING.search(clause["prefix"]) or not _FORWARD_LOOKING.search(clause["rest"]):
        return ""
    return f"{clause['prefix']}{clause['action']}했습니다."


def _related_article_context(lead: str, sentences: list[str], name: str) -> str:
    """Keep the next complete sentence when it develops the same event."""
    lead_index = sentences.index(lead)
    if lead_index + 1 == len(sentences):
        return ""
    following = sentences[lead_index + 1]
    lead_terms = _news_topic_tokens(lead, name)
    following_terms = {
        re.sub(r"(?:에서|에게|으로|의|을|를|은|는|이|가|에)$", "", term)
        for term in _news_topic_tokens(following, name)
    }
    if any(len(term) >= 2 and term not in {"기업", "회사", "지원", "관련"}
           and any(term in earlier for earlier in lead_terms) for term in following_terms):
        return _polite_news_sentence(following)
    return ""


def _news_issue_limit(message: str, *, paired: bool) -> int:
    explicit = extract_answer_requirements(message)["requestedLines"]
    return explicit or (4 if paired else requested_summary_lines(message))


_NEWS_MARKET_FOCUS = re.compile(r"목표\s*(?:주가|가)|주가|등락|수급|증권사\s*전망")
_NEWS_ROLE_PRIORITY = {"business": 0, "other": 1, "market": 2}


def _displayed_company_news(evidence: dict[str, Any], limit: int, *, direct: bool, paired_limit: int = 2,
                            prioritize_business: bool = False) -> list[dict[str, Any]]:
    companies = evidence.get("companies") or []
    articles = sorted(evidence.get("news") or [], key=lambda item: (item.get("date") or "", item.get("publishedAt") or ""), reverse=True)
    if prioritize_business:
        articles.sort(key=lambda article: _NEWS_ROLE_PRIORITY[news_article_role(article.get("title") or "", article.get("summary") or "")])
    names = {c.get("name") for c in companies}
    picked = []
    used_topics: dict[str, list[set[str]]] = {}
    used_drivers: set[tuple[str, str]] = set()
    per_company_limit = paired_limit if len(companies) > 1 else limit
    for article in articles:
        name = article.get("companyName", "")
        title = str(article.get("title") or "")
        topics = used_topics.setdefault(name, [])
        if len(topics) >= per_company_limit or (name and name not in names):
            continue
        aliases = {name, *COMPANY_NEWS_ALIASES.get(name, [])} - {""}
        if direct and not any(alias in title for alias in aliases):
            continue
        url = str(article.get("articleUrl") or "")
        if urlsplit(url).scheme != "https" or not urlsplit(url).hostname:
            continue
        if any(prior.get("articleUrl") == url for prior in picked):
            continue
        snippet = re.sub(r"\s+", " ", str(article.get("summary") or "")).strip()
        # An individual's trade or portfolio can mention the ticker without
        # reporting any event at the company.
        if (re.search(r"개인\s*투자자|개미\s*투자자|개투자자|빚투|영끌|투자자\s*[A-Z]씨", f"{title} {snippet}")
                and re.search(r"주식담보대출|대출을\s*(?:받|활용)|매매\s*사례|투자\s*후기|투자\s*수기", f"{title} {snippet}")):
            continue
        complete_sentences = [part.strip() for part in re.findall(r"(?:^|(?<=[.!?])\s+)([^.!?]+(?:[.](?=\d)[^.!?]+)*[다요][.](?=\s|$))", snippet)]
        sentence = next((part.strip() for part in complete_sentences
                         if any(alias in part for alias in aliases) and not re.search(r"정리해\s*드립니다|하였습니다\s*<", part)
                         and (not direct or not re.search(r"순매수\s*\d|주간추천|리포트\s*정리", part))), "")
        if len(companies) > 1:
            # When attributing an issue to one of two companies, require it in
            # the headline or as the subject of the retained source sentence.
            if not any(alias in title or re.search(re.escape(alias) + r"(?:은|는|이|가)\s", sentence)
                       for alias in aliases):
                continue
        if not sentence:
            continue
        if not _company_mentioned_as_news_subject(article, name):
            continue
        driver = news_market_driver(title, sentence)
        if driver and (name, driver) in used_drivers:
            continue
        terms = _news_topic_tokens(title, name)
        if any(len(terms & existing) >= 3 and len(terms & existing) / max(1, min(len(terms), len(existing))) >= 0.6
               for existing in topics):
            continue
        topics.append(terms)
        if driver:
            used_drivers.add((name, driver))
        picked.append({**article, "brief": _polite_news_sentence(sentence), "newsRole": news_article_role(title, sentence),
                       "newsContext": _related_article_context(sentence, complete_sentences, name)})
        if len(picked) >= limit:
            break
    return picked


def _company_news_reply(message: str, mode: str, evidence: dict[str, Any], previous: dict[str, Any]) -> str:
    companies = evidence.get("companies") or []
    names = "·".join(c["name"] for c in companies)
    prior = previous.get("displayedNews") or []
    if mode == "news_original":
        match = _NEWS_ORDINAL.search(message)
        ordinals = {"첫": 1, "두": 2, "둘": 2, "세": 3, "셋": 3, "네": 4, "넷": 4}
        ordinal = (ordinals.get(match[1]) or int(match[1])) if match else 1
        article = prior[ordinal - 1] if ordinal <= len(prior) else None
        evidence["displayedNews"] = prior
        evidence["newsSourceIds"] = [article["sourceId"]] if article and article.get("sourceId") else []
        if not article:
            evidence["sources"] = []
            return f"직전 답변에서 원문을 연결할 수 있는 소식은 {len(prior)}건입니다."
        evidence["sources"] = [source for source in previous.get("sources", [])
                               if source.get("sourceId") == article.get("sourceId")]
        return f"{ordinal}번 소식은 {article['publisher']}({article['date']}) 보도입니다. 아래 출처를 누르면 원문을 볼 수 있습니다."

    paired = len(companies) > 1
    limit = _news_issue_limit(message, paired=paired)
    extended = bool(evidence.pop("_focusedNews", False))
    displayed = prior if mode == "news_facts" and prior else _displayed_company_news(
        evidence, 8 if extended else limit, direct=mode == "news_direct", paired_limit=4 if extended else 2,
        prioritize_business=extended and not _NEWS_MARKET_FOCUS.search(message),
    )
    if mode == "news_refresh" and prior:
        last_date = max(str(article.get("date") or "") for article in prior)
        last_time = max((article.get("publishedAt") or "" for article in prior if article.get("date") == last_date), default="")
        prior_urls = {article.get("articleUrl") for article in prior}
        displayed = [article for article in displayed
                     if article.get("articleUrl") not in prior_urls and (
                         article.get("date", "") > last_date or
                         (article.get("date") == last_date and last_time and article.get("publishedAt", "") > last_time)
                     )]
        if not displayed:
            evidence["displayedNews"] = prior
            evidence["sources"] = [source for source in previous.get("sources") or [] if source.get("type") == "news"]
            return f"{names} 관련 기사 중 직전에 확인한 {last_date} 보도보다 새로운 소식은 이번 조회에서 확인되지 않았습니다."

    if extended and displayed:
        if not _NEWS_MARKET_FOCUS.search(message):
            displayed.sort(key=lambda article: _NEWS_ROLE_PRIORITY[article["newsRole"]])
        evidence["_newsCandidates"] = displayed
        if paired:
            by_company = [[article for article in displayed if article.get("companyName") == company["name"]]
                          for company in companies]
            displayed = [articles[index] for index in range(2) for articles in by_company if len(articles) > index][:limit]
        else:
            displayed = displayed[:limit]
    evidence["displayedNews"] = displayed
    if not displayed:
        return f"{names} 관련 소식 중 기사 요약으로 내용을 확인하고 원문까지 연결할 수 있는 보도를 찾지 못했습니다."
    if mode == "news_facts":
        fact_lines = []
        outlook_lines = []
        for index, item in enumerate(displayed, 1):
            prefix = f"{index}. {item['publisher']} · "
            brief = item["brief"]
            if _REPORTED_TARGET_CHANGE.search(brief) and not re.search(r"예정|가능성|검토", brief):
                fact_lines.append(prefix + brief)
            elif _FORWARD_LOOKING.search(brief) or _FUTURE_COMMITMENT.search(brief):
                outlook_lines.append(prefix + brief)
                if completed := _reported_completed_action(brief):
                    fact_lines.append(prefix + completed)
            else:
                fact_lines.append(prefix + brief)
        evidence["newsFactGroups"] = [
            {"title": "보도에서 확인되는 내용", "items": fact_lines or ["확정 사실로 분리해 인용할 수 있는 내용은 확인되지 않았습니다."]},
            {"title": "전망·계획으로 언급된 내용", "items": outlook_lines or ["확인한 기사 요약에서 전망이나 계획은 확인되지 않았습니다."]},
        ]
        return "\n\n".join(group["title"] + "\n" + "\n".join(group["items"]) for group in evidence["newsFactGroups"])
    paragraphs = ["최근 주요 소식"]
    for idx, article in enumerate(displayed, 1):
        company = f"{article.get('companyName')} · " if paired and article.get("companyName") else ""
        context = article.get("newsContext") or ""
        explanation = " ".join(filter(None, (article["brief"], context)))
        paragraphs.append(f"{idx}. {company}{article['publisher']} 보도에 따르면, {explanation}")
    notes = []
    if paired:
        shown = {article.get("companyName") for article in displayed}
        for company in companies:
            if company["name"] not in shown:
                notes.append(f"{company['name']}의 사업을 별도로 설명할 수 있는 최근 보도는 이번 조회에서 확인하지 못했습니다.")
    evidence["newsCards"] = [{"sourceId": article["sourceId"],
                              "summary": " ".join(filter(None, (article["brief"], article.get("newsContext"))))}
                             for article in displayed if article.get("sourceId")]
    evidence["newsCoverageNote"] = " ".join(notes)
    return "\n".join([*paragraphs, *notes])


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
        if names := evidence.get("unverifiedCompanyNames"):
            subjects = ", ".join(f"‘{name}’" for name in names)
            return f"국내 상장 종목에서 {subjects} 이름을 확인하지 못했습니다. 정식 종목명이나 종목 코드를 알려주세요."
        cands = evidence.get("candidateCompanies") or []
        if len(cands) >= 2:
            n1, n2 = cands[0]["name"], cands[1]["name"]
            if evidence.get("companyActions"):
                return f"{n1}와 {n2} 중 어느 회사에 대해 이어서 볼까요? 아래에서 회사를 고르거나 이름을 입력해 주세요."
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
            if roles := evidence.get("exploreRoleFilter"):
                area = "·".join(roles)
                if not previous_companies:
                    return f"현재 확인한 후보 중 {theme['name']}의 {area} 범위에 맞는 상장사를 찾지 못했습니다."
                confirmed = ", ".join(company["name"] for company in previous_companies)
                return (
                    f"현재 확인한 후보 중 {theme['name']}의 {area} 범위에서 추가로 소개할 상장사는 찾지 못했습니다. "
                    f"앞서 살펴본 기업은 {confirmed}입니다.\n\n"
                    "같은 조건을 유지할까요, 아니면 테마 전체로 범위를 넓혀 볼까요?"
                )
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

        group_labels = {"배터리 셀": "배터리 셀 제조사", "배터리 소재": "배터리 소재사"}
        roles: dict[str, list[str]] = {}
        for company in companies:
            if company.get("name"):
                role = company_role_group(company)
                roles.setdefault(group_labels.get(role, role), []).append(company["name"])
        role_parts = [f"{role}({', '.join(names)})" for role, names in roles.items()]
        if not role_parts:
            return f"{theme['name']} 관련 상장 기업을 현재 확인하지 못했습니다."
        scope = "추가로 살펴볼" if evidence.get("isFollowUpExplore") else "살펴볼"
        introduction = f"{theme['name']} 테마에서 {scope} 기업과 사업 역할입니다.\n\n" + " · ".join(role_parts)
        if evidence.get("isFollowUpExplore") and previous_companies:
            prior = ", ".join(c["name"] for c in previous_companies[-4:] if c.get("name"))
            if prior:
                introduction = f"앞서 살펴본 {prior} 외에, 다음 기업을 더 볼 수 있습니다.\n\n" + " · ".join(role_parts)
        if evidence.get("fetchFailed"):
            introduction += "\n\n시세와 재무는 현재 조회하지 못했습니다."
        return introduction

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
        lead = f"{target['name']}의 실적과 주가 수준을 함께 평가하려면 비교 가능한 결산 자료가 더 필요합니다."
        sections_out: List[str] = []
        if has_fin_rows:
            latest_row = financials[-1] if financials else {}
            ctrl_note = (
                f", 지배주주순이익 {latest_row['controllingNetIncomeFormatted']}"
                if latest_row.get("controllingNetIncomeFormatted")
                else (f", 당기순이익 {latest_row['netIncomeFormatted']}" if latest_row.get("netIncomeFormatted") and latest_row.get("netIncomeFormatted") != "자료 없음" else "")
            )
            if fs.get("periodTransitions"):
                change_text = explain_profit_change(evidence, message)
                lead, _, financial_detail = change_text.partition("\n\n")
                if financial_detail:
                    sections_out.append(f"실적 흐름:\n{financial_detail}{ctrl_note}")
            else:
                lead = fs['trendSummary'].rstrip('.') + '.'

        sections_out.insert(0, lead)

        if news and (summarized_news := summarize_news_articles(news, target["name"])):
            sections_out.append("최근 소식:\n" + summarized_news)

        if quote:
            quote_note = (f"{quote.get('quoteLabel') or '조회 주가'}는 {quote['currentPrice']}원입니다. "
                          if quote_avail else "현재가는 이번 조회에서 미확인입니다. ")
            sections_out.append(
                f"밸류에이션:\n"
                f"{quote_note}"
                f"PER은 {per_str}, PBR은 {quote.get('pbr', '-')}입니다. 주가가 이익과 장부상 순자산의 몇 배인지 보여줍니다. "
                f"ROE {quote.get('roe', '-')}와 부채비율 {quote.get('debtRatio', '-')}는 각각 자본의 수익성과 재무 부담을 살펴볼 지표입니다. "
                "주가 수준을 판단하려면 같은 기준의 동종 기업이나 이 기업의 과거 배수와 비교할 필요가 있습니다."
                f"{per_note}"
            )

        if quote and quote.get("perWarning"):
            risk_text = (
                f"{quote['perWarning']} "
                "영업이익 추이와 당기·지배주주순이익 및 부채비율 변화를 함께 점검하는 것이 중요합니다."
            )
        elif has_fin_rows and fs.get("latestOperatingProfit100M", 0) > 0:
            risk_text = (
                "다음 분기에는 매출 증가세와 이익률이 이어지는지, 재무 부담이 커지는지 함께 확인할 필요가 있습니다."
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
                f"{target['name']}({quote['ticker']}) {quote.get('quoteLabel') or '조회 시세'}는 {quote['currentPrice']}원입니다. 전일 대비 {quote['changePrice']}원({quote['changeRate']})입니다."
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
            f"{quote.get('quoteLabel') or '조회 시세'} {quote['currentPrice']}원(전일 대비 {quote.get('changePrice', '-')}원, {quote.get('changeRate', '-')})"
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
        if evidence.get("marketSummary", {}).get("sourcesOnly"):
            return []
        return [{"id": "world-market-brief", "text": WORLD_BRIEF_PROMPT, "intent": "market_brief"}]
    if intent == "market_brief":
        return []
    if intent == "clarify":
        if evidence.get("unverifiedCompanyNames"):
            return []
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
        if concept_info and concept_info.get("isKnownGlossaryTerm"):
            return list(concept_info.get("suggestions") or [])
        if concept_info and concept_info.get("financeImpact") and theme:
            return [{"id": "related-industry", "text": f"{theme['name']} 관련 대표 기업 알려줘", "intent": "explore"}]
        return []
    if intent == "broad_theme":
        return [
            {"id": item["id"], "text": f"{item['name']} 관련 대표 기업 알려줘", "intent": "explore"}
            for item in THEMES
        ]

    c1 = active_list[0] if len(active_list) > 0 else None
    c2 = active_list[1] if len(active_list) > 1 else None

    if intent == "explore":
        if evidence.get("candidateExhausted") and evidence.get("exploreRoleFilter") and theme:
            actions = [{"id": "widen-exploration", "text": f"{theme['name']} 전체에서 다른 관련주 더 있어?", "intent": "explore"}]
            if active_list:
                actions.append({"id": "review-explored-roles", "text": "앞서 본 기업을 하는 일에 따라 나눠줘", "intent": "general"})
            return actions
        if evidence.get("candidateExhausted") and len(active_list) >= 2:
            # Use the most recently explored candidates in the current theme
            p1, p2 = active_list[-2], active_list[-1]
            return [
                {"id": "sug-1", "text": f"{p1['name']} 현재 주가와 실적 분석해줘", "intent": "analyze"},
                {"id": "sug-2", "text": f"{p1['name']}와 {p2['name']} 실적·밸류에이션 비교해줘", "intent": "compare"},
                {"id": "sug-3", "text": f"{p1['name']} 지금 투자 매력도 종합 평가해줘", "intent": "evaluate"},
            ]
        if c1:
            suggestions = [
                {"id": "sug-1", "text": f"{c1['name']} 현재 주가와 실적 분석해줘", "intent": "analyze"},
                {"id": "sug-3", "text": f"{c1['name']} 지금 투자 매력도 종합 평가해줘", "intent": "evaluate"},
            ]
            peer = c2 or next((company for company in previous_companies
                               if company["id"] != c1["id"] and not company.get("isVirtual")), None)
            if peer:
                suggestions.insert(1, {"id": "sug-2", "text": f"{c1['name']}와 {peer['name']} 실적·밸류에이션 비교해줘", "intent": "compare"})
            if theme and not evidence.get("candidateExhausted"):
                suggestions.append(
                    {"id": "sug-4", "text": "이 범위에서 다른 관련주 더 있어?" if evidence.get("exploreRoleFilter")
                     else f"{theme['name']} 다른 관련주는 더 없어?", "intent": "explore"}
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
        peer_name = peer_comp["name"] if peer_comp and not peer_comp.get("isVirtual") else ""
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
        return [suggestion for suggestion in sugs if suggestion["intent"] != "compare" or peer_name]

    return []


def _answer_followups(intent: str, mode: str, evidence: dict) -> list[dict]:
    if mode == "quote_lookup":
        company = (evidence.get("companies") or [{}])[0]
        return [{"id": "quote-chart", "label": "주가 차트 보기",
                 "text": f"{company['name']} 주가 흐름을 차트로 보여줘", "intent": "analyze"}] if company else []
    if mode == "news_original":
        return []
    if intent == "clarify" and evidence.get("companyActions"):
        return [{"id": f"clarify-{company['id']}", "label": company["name"],
                 "text": evidence["companyActions"][company["id"]], "intent": "analyze"}
                for company in evidence.get("candidateCompanies") or []]
    if mode in {"company_news", "news_refresh", "news_direct", "news_facts"} and evidence.get("displayedNews"):
        actions = [
            {"id": "news-open", "text": "첫 번째 소식의 원문을 보여줘", "intent": intent},
        ]
        if mode != "news_refresh":
            actions.append({"id": "news-refresh", "text": "이보다 더 최근 소식이 있어?", "intent": intent})
        if mode != "news_facts":
            actions.append({"id": "news-facts", "text": "보도된 사실과 앞으로의 전망을 나눠줘", "intent": intent})
        return actions
    return build_suggestions(intent, evidence)


def _select_answer_actions(decisions: dict, candidates: list[dict]) -> list[dict]:
    action_ids = decisions.get("actions")
    if not isinstance(action_ids, list) or len(action_ids) > 3:
        return candidates
    by_id = {action["id"]: action for action in candidates}
    if any(not isinstance(key, str) or key not in by_id for key in action_ids):
        return candidates
    return [by_id[key] for key in dict.fromkeys(action_ids)]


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

    trace_token = start_turn_trace()
    cooldown_token = reset_turn_cooldowns()
    try:
        t_context_start = time.monotonic()
        conversation = {**conversation, "context": deepcopy(conversation["context"])}
        if client_context:
            client_context = {key: value for key, value in client_context.items() if key not in {INDUSTRY_FOCUS, PENDING_AXIS_CHOICES}}
            conversation["context"].update(deepcopy(client_context))

        prior_messages = list(conversation.get("messages") or [])
        had_prior_attachments = bool(conversation["context"].get("hasUsedAttachment")) or any(
            bool(m.get("attachments")) for m in prior_messages
        )
        reattachment_needed = is_reattachment_needed_query(
            message, bool(runtime_attachments), had_prior_attachments
        )
        doc_summary_only = is_document_summary_intent(message, bool(runtime_attachments))
        unverified_company_names: list[str] = []
        explore_role_filter = []

        plan_meta = {}
        company_actions = {}
        industry_request = None
        resumed_company_request = ""
        quote_scope = None
        scope_mentioned_company = None
        inferred_casual_chat = False
        theme_rationale = ""
        routing_mode = "document" if runtime_attachments or reattachment_needed else "fast_path"
        routing_reason = "document" if routing_mode == "document" else "explicit_request"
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
            if next_context.get("pendingCompanyActions"):
                next_context["pendingCompanyActions"] = None
            next_context["intent"] = "general"
            if runtime_attachments:
                next_context["hasUsedAttachment"] = True
            conversation["context"] = next_context
        else:
            if not runtime_attachments:
                resumed_company_request = pending_company_request(message, conversation["context"])
            resolution = resolve_context(resumed_company_request or message, conversation["context"])
            if (not runtime_attachments and resolution["intent"] == "analyze"
                    and len(resolution["targetCompanyIds"]) == 1 and not resolution.get("responseMode")
                    and not resolution.get("isCanvasExplicit")):
                request_scope = resolve_response_scope(resolution.get("effectiveMessage") or message, "analyze")
                if request_scope["pointQuote"]:
                    quote_scope = request_scope
                    resolution.update(responseMode="quote_lookup", preferredCanvasTab="price")
            if not runtime_attachments and not resumed_company_request and not quote_scope:
                routing = should_invoke_intent_router(message, resolution)
                discovery = resolution.get("industryDiscovery") or {}
                discovery_turn = resolution.get("responseMode") == "industry_discovery"
                if discovery_turn and not routing.use_ai_router and routing.reason == "explicit_discovery" and uses_listed_discovery_gate(discovery):
                    subject = industry_compound_subject_pattern(discovery["topic"])
                    hits = cached_direct_match_count(subject)
                    if hits is None:
                        try:
                            await asyncio.wait_for(ensure_directory_loaded(), timeout=2.5)
                        except TimeoutError:
                            pass
                        hits = cached_direct_match_count(subject)
                    # A directory that still is not loaded cannot confirm a registry match.
                    routing = should_invoke_intent_router(
                        message, resolution, krx_direct_hits=hits, krx_unavailable=hits is None,
                    )
                if discovery_turn and routing.use_ai_router:
                    original = resolution
                    resolution, route_meta = await infer_ambiguous_intent(
                        message, conversation["context"], resolution, routing=routing,
                    )
                    routing_mode, routing_reason = "ai_first", routing.reason
                    plan_meta = {"intentRoute": route_meta}
                    if resolution is original and discovery.get("background"):
                        resolution, context_meta = await plan_contextual_turn(
                            message, conversation["context"], prior_messages, resolution,
                        )
                        plan_meta.update(context_meta)
                else:
                    resolution, plan_meta = await plan_contextual_turn(
                        message, conversation["context"], prior_messages, resolution,
                    )
                    routing = should_invoke_intent_router(message, resolution)
                    routing_reason = routing.reason
                    if routing.use_ai_router and not plan_meta:
                        resolution, route_meta = await infer_ambiguous_intent(
                            message, conversation["context"], resolution,
                        )
                        if route_meta:
                            routing_mode = "ai_first"
                            plan_meta = {"intentRoute": route_meta}
                    elif plan_meta:
                        routing_mode = "contextual"
                        routing_reason = "previous_turn"
            theme_rationale = str(resolution.get("themeRationale") or "")
            company_actions = resolution.get("companyActions") or {}
            if not company_actions and conversation["context"].get("pendingCompanyActions"):
                resolution["nextContext"]["pendingCompanyActions"] = None
            response_mode = resolution.get('responseMode', '')
            industry_request = resolution.get("industryDiscovery")
            intent = resolution["intent"]
            target_theme_id = resolution["targetThemeId"]
            target_company_ids = resolution["targetCompanyIds"]
            candidate_company_ids = resolution.get("candidateCompanyIds") or []
            previous_company_ids = resolution.get("previousCompanyIds") or []
            is_follow_up_explore = bool(resolution.get("isFollowUpExplore", False))
            candidate_exhausted = bool(resolution.get("candidateExhausted", False))
            explore_role_filter = resolution.get("exploreRoleFilter") or []
            topic_switched = resolution["topicSwitched"]
            preferred_canvas_tab = resolution["preferredCanvasTab"]
            is_canvas_explicit = bool(resolution.get("isCanvasExplicit", False))
            effective_message = str(resolution.get("effectiveMessage") or resumed_company_request or message)
            short_ack = resolution.get("shortAck")
            concept_info = resolution.get("conceptInfo")
            unverified_company_names = resolution.get("unverifiedCompanyNames") or []
            scope_mentioned_company = resolution.get("scopeMentionedCompany")
            inferred_casual_chat = bool(resolution.get("inferredCasualChat"))
            if runtime_attachments:
                resolution["nextContext"]["hasUsedAttachment"] = True
            conversation["context"].update(resolution["nextContext"])

        if PENDING_AXIS_CHOICES in conversation["context"]:
            conversation["context"][PENDING_AXIS_CHOICES] = None
        record_trace_step(
            stage="context", module="backend.services.chat.context_resolver.resolve_context",
            title="질문 해석 및 처리 경로", summary=f"의도 {intent} · {response_mode or '기본 처리'}",
            detail={"intent": intent, "responseMode": response_mode, "targetCompanyCount": len(target_company_ids or []),
                    "industryRole": (industry_request or {}).get("role"), "usedAttachments": bool(runtime_attachments),
                    "routingMode": routing_mode, "routingReason": routing_reason},
            duration_ms=int((time.monotonic() - t_context_start) * 1000),
        )
        user_msg_id = f"msg-user-{uuid4().hex}"
        user_msg_record: Dict[str, Any] = {
            "id": user_msg_id,
            "role": "user",
            "content": message,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        if attachment_meta_list:
            user_msg_record["attachments"] = deepcopy(attachment_meta_list)
        evidence = None
        reuse_previous_answer = False
        last_answer = next((m for m in reversed(prior_messages) if m.get("role") == "assistant"), {})
        summarize_notice = (
            intent == "summary" and last_answer.get("responseMode") in SCOPE_NOTICES
            and bool(re.search(r"(?:이|방금|직전)\s*(?:답변|안내|문구)", effective_message))
        )
        previous_answer = last_answer if summarize_notice else next((
            m for m in reversed(prior_messages)
            if m.get("role") == "assistant" and m.get("responseMode") not in SCOPE_NOTICES
        ), {})
        market_field = "marketSummary" if intent == "market_summary" else "marketBrief"
        market_line_limit = None

        if response_mode in SCOPE_NOTICES:
            evidence = {}
        elif industry_request:
            evidence = await discover_industry_companies(
                effective_message, industry_request, prior=conversation["context"].get(INDUSTRY_FOCUS),
            )
            await write_industry_answer(effective_message, evidence)
        elif summarize_notice:
            evidence = {}
            reuse_previous_answer = True
        elif reattachment_needed:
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
        elif intent in MARKET_INTENTS:
            previous_brief = {}
            if response_mode in {"market_refresh", "market_sources"} and previous_answer.get("resultId"):
                previous_result = await analysis_result_repo.get_result(previous_answer["resultId"], session_id=session_id)
                previous_brief = (previous_result or {}).get(market_field) or {}
            if response_mode == "market_sources":
                brief = market_sources(previous_brief)
            elif intent == "market_summary":
                brief = await load_domestic_summary()
                if response_mode == "market_refresh":
                    brief = market_refresh(brief, previous_brief)
                market_line_limit = extract_answer_requirements(effective_message)["requestedLines"]
            else:
                brief = await load_market_brief()
            evidence = {market_field: brief}
        elif intent == "summary" and previous_answer.get("resultId"):
            previous_result = await analysis_result_repo.get_result(previous_answer["resultId"], session_id=session_id)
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

        previous_focus_result = {}
        if response_mode in {"previous_sources", "financial_change", "period_follow_up", "profitability", "profitability_cause"}:
            focus_answer = next((
                m for m in reversed(prior_messages) if m.get("role") == "assistant" and m.get("resultId")
                and (response_mode not in {"profitability", "profitability_cause"} or m.get("comparison"))
                and (response_mode not in {"financial_change", "period_follow_up"} or m.get("responseMode") != "quote_lookup")
                and (not target_company_ids or not m.get("companies")
                     or [c.get("id") for c in m["companies"]] == target_company_ids)
            ), {})
        else:
            focus_answer = previous_answer
        if (response_mode in (_FOCUSED_RESPONSE_MODES - SCOPE_NOTICES.keys() - {"quote_lookup"}) | {"period_follow_up"}
                and focus_answer.get("resultId")):
            previous_focus_result = await analysis_result_repo.get_result(
                focus_answer["resultId"], session_id=session_id
            ) or {}
        if response_mode in {"profitability", "profitability_cause", "news_original", "news_facts"}:
            previous_ids = [c["id"] for c in previous_focus_result.get("companies") or []]
            if previous_ids == target_company_ids and (response_mode in {"news_original", "news_facts"} or previous_focus_result.get("comparison")):
                evidence = deepcopy(previous_focus_result)

        same_company = len(target_company_ids) == 1 and [
            company["id"] for company in previous_focus_result.get("companies") or []
        ] == target_company_ids
        if response_mode == "period_follow_up":
            effective_message = _period_follow_up_request(effective_message, previous_focus_result if same_company else {})
            # The saved snapshot supports exact-period follow-up if it contains the new period.
            periods = requested_periods(effective_message)
            scope = company_performance_scope(effective_message)
            series = "quarterlyFinancials" if scope == "quarter" else "annualFinancials"
            if same_company and periods and all(
                any(row_matches_period(row, period) and not is_forecast_row(row)
                    for row in previous_focus_result.get(series) or [])
                for period in periods
            ):
                evidence = deepcopy(previous_focus_result)
            response_mode = ""

        comparison_periods = _performance_periods(previous_focus_result) if same_company else []
        bound_change = (response_mode == "financial_change" and bool(comparison_periods)
                and not requested_annual_years(effective_message)
                and not re.search(r"최근|최신|직전\s*분기|전\s*분기|이번\s*분기|연간|누적", effective_message)
                and not runtime_attachments)
        if bound_change:
            evidence = deepcopy(previous_focus_result)
            labels = [
                f"{year}년 {quarter}분기" if quarter else f"{year}년"
                for period in comparison_periods for year, _, quarter in [period.partition("Q")]
            ]
            effective_message = f"{effective_message.rstrip('?？.!')} ({' → '.join(labels)})"
            used = set((evidence.get("quarterlyResults") or evidence.get("annualResults") or {}).get("sourceIds") or [])
            if used:
                evidence["sources"] = [
                    source for source in evidence.get("sources") or []
                    if (source.get("sourceId") or source.get("id")) in used
                ]

        if evidence is None:
            if response_mode == "previous_sources":
                presentation = (previous_focus_result.get("quarterlyResults")
                                or previous_focus_result.get("annualResults") or {})
                used = set(presentation.get("sourceIds") or [])
                evidence = {"sources": deepcopy([
                    source for source in previous_focus_result.get("sources") or []
                    if not used or (source.get("sourceId") or source.get("id")) in used
                ])}
            elif response_mode == 'company_roles':
                previous = await analysis_result_repo.get_result(previous_answer.get('resultId', ''), session_id=session_id)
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
                        **({"explore_role_filter": explore_role_filter} if explore_role_filter else {}),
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
                    **({"refresh": True} if response_mode == "news_refresh" else {}),
                    **({"news_only": True} if response_mode in {"company_news", "news_refresh", "news_direct"} else {}),
                    **({"quote_scope": quote_scope} if quote_scope else {}),
                )

        preferred_price_period = requested_price_history_period(effective_message) if preferred_canvas_tab == "price" and is_canvas_explicit else None
        if intent == "analyze" and not response_mode:
            if preferred_price_period:
                response_mode = "price_trend"
            elif len(target_company_ids) == 1 and not runtime_attachments:
                scope = company_performance_scope(effective_message)
                response_mode = {"annual": "annual_results", "quarter": "quarterly_results"}.get(scope, "")

        performance = None
        performance_key = ""
        if response_mode in _PERFORMANCE_SCOPES:
            scope = _PERFORMANCE_SCOPES[response_mode]
            performance = build_performance_results(effective_message, evidence, scope=scope)
            explicit_period = bool(requested_annual_years(effective_message)
                                   or re.search(r"분기|(?<![a-z])Q\s*[1-4]", effective_message, re.I))
            if scope == "quarter" and not performance.get("rows") and not explicit_period:
                if "분석" in effective_message:
                    performance, response_mode = None, ""
                else:
                    annual = build_performance_results(effective_message, evidence, scope="annual")
                    if annual.get("rows"):
                        annual["headline"] = "확인 가능한 최신 확정 분기 자료가 없어 최근 확정 연간 실적을 보여드립니다. " + annual["headline"]
                        performance, response_mode = annual, "annual_results"
            performance_key = "quarterlyResults" if response_mode == "quarterly_results" else "annualResults"

        evidence["intent"] = intent
        evidence["requestMessage"] = effective_message
        evidence["originalMessage"] = message
        if company_actions:
            evidence["companyActions"] = company_actions
        if explore_role_filter:
            evidence["exploreRoleFilter"] = explore_role_filter
        evidence['answerRequirements'] = extract_answer_requirements(effective_message)
        if unverified_company_names:
            evidence["unverifiedCompanyNames"] = unverified_company_names
        if short_ack:
            evidence["shortAck"] = short_ack
        if concept_info:
            evidence["conceptInfo"] = concept_info
        if runtime_attachments and response_mode not in SCOPE_NOTICES:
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
            evidence["previousQuestion"] = (previous_answer.get("question")
                or next((m.get("content", "") for m in reversed(prior_messages) if m.get("role") == "user"), "")) if reuse_previous_answer else ""

        news_answer = None
        narrative_evidence = evidence
        selected_news = []
        if response_mode in _NEWS_RESPONSE_MODES:
            news_answer = _company_news_reply(effective_message, response_mode, evidence, previous_focus_result)
            selected_news = evidence.pop("_newsCandidates", None) or evidence.get("displayedNews") or []
            if (selected_news and response_mode not in {"news_original", "news_facts"}
                    and (response_mode != "news_refresh" or selected_news != previous_focus_result.get("displayedNews"))):
                narrative_evidence = {
                    "intent": intent,
                    "companies": evidence.get("companies") or [],
                    "news": [
                        {"sourceId": article.get("sourceId"), "companyId": article.get("companyId"),
                         "companyName": article.get("companyName"), "publisher": article.get("publisher"),
                         "date": article.get("date"), "title": article.get("title"), "summary": article["brief"],
                         "role": article.get("newsRole"),
                         "context": article.get("newsContext") or ""}
                        for article in selected_news
                    ],
                    "answerRequirements": evidence["answerRequirements"],
                    "confirmedNarrative": news_answer,
                    "narrativeKind": "news",
                    "newsSectionLimit": _news_issue_limit(effective_message, paired=len(evidence.get("companies") or []) > 1),
                    "newsMarketFocus": bool(_NEWS_MARKET_FOCUS.search(effective_message)),
                }

        summary_reference = (
            summarize_previous_answer(effective_message, evidence)
            if intent == "summary" and evidence.get("previousAnswer") and not summarize_notice else ""
        )
        if summary_reference:
            narrative_evidence = {
                **evidence, "confirmedNarrative": summary_reference, "narrativeKind": "summary",
                "narrativeLineLimit": requested_summary_lines(effective_message),
            }

        # State notices and direct facts stay deterministic. A glossary match
        # provides grounding and fallback text for a concept explanation.
        generated = None
        market_request = (
            build_market_generation(evidence[market_field], max_lines=market_line_limit)
            if intent in MARKET_INTENTS else None
        )
        calculated_profit = response_mode == "financial_change" or uses_calculated_profit_explanation(effective_message, intent, evidence)
        incompatible_comparison = (evidence.get("comparison") or {}).get("comparable") is False
        performance_comparison = (intent == "compare" and bool((evidence.get("comparison") or {}).get("summary"))
                                  and asks_for_performance_comparison(effective_message))
        comparison_explanation = (
            performance_comparison and not incompatible_comparison
            and response_mode in {"", "profitability"}
            and bool(re.search(r"의미|해석|쉽게|초보", effective_message))
        )
        if comparison_explanation:
            narrative_evidence = {
                **evidence, "confirmedNarrative": evidence["comparison"]["summary"],
                "narrativeKind": "performance_comparison",
                "news": [], "primaryNews": [], "peerNews": [],
                "sources": [source for source in evidence.get("sources") or [] if source.get("type") != "news"],
            }
        narrative_requested = narrative_evidence is not evidence
        is_known_concept = bool(intent == "concept" and concept_info and concept_info.get("isKnownGlossaryTerm"))
        generation_requested = bool(market_request) or narrative_requested or (
            not evidence.get("fetchFailed")
            and not evidence.get("candidateExhausted")
            and not calculated_profit
            and not incompatible_comparison
            and not performance_comparison
            and not short_ack
            and response_mode not in _FOCUSED_RESPONSE_MODES | {'company_roles'}
            and not reattachment_needed
            and (intent != "explore" or bool(evidence.get("companies")))
            and (intent != "general" or bool(runtime_attachments))
            and intent not in ("clarify", "broad_theme", "summary", *MARKET_INTENTS)
        )
        if generation_requested:
            generation_evidence = {**evidence, "marketGeneration": market_request} if market_request else narrative_evidence
            if not market_request and not runtime_attachments and intent not in MARKET_INTENTS:
                answer_actions = _answer_followups(intent, response_mode, evidence)
                news_choices = selected_news if narrative_evidence.get("narrativeKind") == "news" else []
                if answer_actions or news_choices:
                    generation_evidence = {**generation_evidence, "turnChoices": {
                        "actions": {item["id"]: item["text"] for item in answer_actions},
                        "sources": {article["sourceId"]: article["brief"] for article in news_choices if article.get("sourceId")},
                    }}
            generated = await generate_response(
                user_message=effective_message,
                intent=intent,
                topic_switched=topic_switched,
                evidence=generation_evidence,
                history=prior_messages,
            )

        decisions = (generated or {}).get("decisions") or {}
        if generated and generated.get("text") and narrative_evidence.get("narrativeKind") == "news":
            by_id = {article["sourceId"]: article for article in selected_news if article.get("sourceId")}
            cited_ids = decisions.get("sources")
            if (isinstance(cited_ids, list) and cited_ids and len(cited_ids) <= len(by_id)
                    and all(isinstance(key, str) and key in by_id for key in cited_ids)
                    and {by_id[key].get("companyName") for key in cited_ids} == {item.get("companyName") for item in by_id.values()}):
                evidence["displayedNews"] = [by_id[key] for key in dict.fromkeys(cited_ids)]
                evidence["newsSourceIds"] = list(dict.fromkeys(cited_ids))
                if decisions.get("newsCards"):
                    evidence["newsCards"] = decisions["newsCards"]
                    evidence["newsCoverageNote"] = decisions.get("newsCoverageNote", "")

        if response_mode in SCOPE_NOTICES:
            previous_companies = {company.get("id") for company in previous_answer.get("companies") or []}
            can_resume = bool(
                previous_answer.get("resultId") and previous_companies
                and previous_companies == set(conversation["context"].get("companyIds") or [])
            )
            scope_plan = scope_guidance_plan(
                response_mode, message,
                can_resume_analysis=can_resume,
                mentioned_company=scope_mentioned_company,
            )
            gen_meta = {"mode": "rule_based", "reason": response_mode}
            if scope_plan.category == "casual_chat" or inferred_casual_chat:
                scope_plan, gen_meta = await build_casual_bridge(message)
            raw_answer = scope_plan.text
            scope_actions = scope_plan.suggestions
            if scope_plan.pending_action:
                conversation["context"]["pendingAction"] = scope_plan.pending_action
            gen_meta["scopeCategory"] = scope_plan.category
        elif industry_request:
            raw_answer = evidence["industryAnswer"]
            gen_meta = evidence["industryGeneration"]
        elif intent in MARKET_INTENTS:
            brief = evidence[market_field]
            gen_meta = {
                "mode": "rule_based",
                "reason": "domestic_market_evidence" if intent == "market_summary" else "world_market_evidence",
            }
            if market_request and generated and generated.get("text"):
                merged, findings = merge_market_generation(brief, generated["text"], market_request)
                if merged is not brief:
                    gen_meta.update(mode=generated.get("mode", "groq"), model=generated.get("model"))
                    gen_meta.pop("reason")
                    brief = merged
                if findings:
                    gen_meta["validationErrors"] = findings
            elif generated and generated.get("validationErrors"):
                gen_meta["validationErrors"] = generated["validationErrors"]
            if market_line_limit:
                brief = compact_domestic_summary(brief, market_line_limit)
            evidence[market_field] = brief
            raw_answer = market_brief_text(brief)
        elif news_answer is not None and not (generated and generated.get("text")):
            raw_answer = news_answer
            gen_meta = {"mode": "rule_based", "reason": response_mode}
            if generated and generated.get("validationErrors"):
                gen_meta["validationErrors"] = generated["validationErrors"]
        elif response_mode in {"profitability", "profitability_cause"} and not (
            comparison_explanation and generated and generated.get("text")
        ):
            raw_answer = explain_comparison_profitability(evidence.get("comparison") or {}, asks_cause=response_mode == "profitability_cause")
            gen_meta = {"mode": "rule_based", "reason": response_mode}
        elif response_mode == "financial_change":
            if bound_change and evidence.get("quarterlyResults"):
                raw_answer = explain_quarterly_change(evidence["quarterlyResults"], comparison_periods, effective_message)
            else:
                raw_answer = explain_profit_change(evidence, effective_message)
            gen_meta = {"mode": "rule_based", "reason": "calculated_financial_change"}
        elif response_mode == "previous_sources":
            sources = evidence.get("sources") or []
            labels = list(dict.fromkeys(str(source.get("title") or source.get("publisher") or "").strip()
                                        for source in sources if source.get("type") != "news"))
            labels = [label for label in labels if label]
            raw_answer = ("직전 답변에는 " + " · ".join(labels[:4]) + " 자료가 연결되어 있습니다. 아래 출처에서 확인할 수 있습니다."
                          if labels else "직전 답변의 출처는 아래에서 확인할 수 있습니다."
                          if sources else "직전 답변에는 연결된 외부 자료가 없습니다.")
            gen_meta = {"mode": "rule_based", "reason": response_mode}
        elif performance is not None:
            raw_answer = performance_results_text(performance)
            gen_meta = {"mode": "rule_based", "reason": response_mode}
        elif response_mode == "price_trend":
            company = (evidence.get("companies") or [{}])[0]
            name = company.get("name") or "해당 기업"
            points = select_price_history(evidence.get("priceHistory") or [], preferred_price_period)
            if len(points) >= 2 and points[0]["closePrice"] > 0:
                start, finish = points[0], points[-1]
                direction = (finish["closePrice"] / start["closePrice"] - 1) * 100
                raw_answer = (
                    f"{name}의 조회된 일별 주가는 {start['date']} {start['closePrice']:,.0f}원에서 "
                    f"{finish['date']} {finish['closePrice']:,.0f}원으로 움직였습니다({direction:+.2f}%)."
                    "\n\n캔버스에서 기간 중 일별 흐름을 확인할 수 있습니다."
                )
            else:
                raw_answer = f"{name}의 요청 기간 주가 흐름을 비교할 일별 시세가 부족합니다."
            gen_meta = {"mode": "rule_based", "reason": response_mode}
        elif response_mode == "quote_lookup":
            company = (evidence.get("companies") or [{}])[0]
            quote = (evidence.get("liveQuotes") or {}).get(company.get("id")) or {}
            name = company.get("name") or "해당 종목"
            ticker = quote.get("ticker") or company.get("ticker")
            heading = f"{name}({ticker})" if ticker else name
            if facts := quote.get("quoteFacts"):
                fields = " · ".join(f"{fact['label']} {fact['value'] or '미확인'}" for fact in facts)
                raw_answer = f"{heading} · {fields}"
            else:
                basis = (quote_scope or {}).get("quoteBasis")
                lookup = {"today_close": "오늘 종가", "close": "종가"}.get(basis, "요청하신 시세·지표")
                raw_answer = f"{heading}의 {lookup}를 이번 조회에서 확인하지 못했습니다."
            gen_meta = {"mode": "rule_based", "reason": response_mode}
        elif response_mode == "valuation_reading":
            company = (evidence.get("companies") or [{}])[0]
            quote = (evidence.get("liveQuotes") or {}).get(company.get("id")) or {}
            name = company.get("name") or "해당 기업"
            per = quote.get("perDisplay") or quote.get("per")
            pbr = quote.get("pbr")
            readings = []
            if re.search(r"(?<![a-z])per(?![a-z])", effective_message, re.I):
                readings.append(f"PER {per or '미확인'} · 주당순이익에 비해 주가가 어느 수준인지 보여줍니다. "
                                "일시적으로 이익이 변하면 배수도 크게 달라질 수 있습니다.")
            if re.search(r"(?<![a-z])pbr(?![a-z])", effective_message, re.I):
                readings.append(f"PBR {pbr or '미확인'} · 장부상 주당순자산과 주가를 비교한 값입니다. "
                                "같은 업종의 자기자본이익률(ROE)과 함께 보면 차이를 해석하기 쉽습니다.")
            raw_answer = name + "의 조회 지표입니다.\n\n" + "\n\n".join(readings)
            if warning := quote.get("perWarning"):
                raw_answer += "\n\n" + str(warning)
            gen_meta = {"mode": "rule_based", "reason": response_mode}
        elif response_mode == "business_roles":
            companies = evidence.get("companies") or []
            lines = []
            for company in companies:
                lines.append(f"{company['name']} · {describe_company_role(company)}")
            raw_answer = "\n\n".join(lines) or "확인된 기업 사업 정보가 없습니다."
            gen_meta = {"mode": "rule_based", "reason": response_mode}
        elif response_mode == "company_group":
            names = " · ".join(company["name"] for company in evidence.get("candidateCompanies") or [])
            raw_answer = f"삼성 계열사 중 어디를 살펴볼까요? {names} 중에서 고르거나 원하는 종목명을 알려주세요."
            gen_meta = {"mode": "rule_based", "reason": response_mode}
        elif response_mode == "market_certainty":
            raw_answer = "내일 상승이 확실하다고 판단할 수 있는 종목은 없습니다. 발표 일정이나 최근 거래량, 확인된 시장 이슈를 기준으로 변동 가능성을 살펴볼 수 있습니다."
            gen_meta = {"mode": "rule_based", "reason": response_mode}
        elif generated and generated.get("text"):
            raw_answer = generated["text"]
            gen_meta = {
                "mode": generated.get("mode", "groq"),
                "model": generated.get("model", "openai/gpt-oss-20b"),
            }
        elif doc_summary_only:
            raw_answer = DOCUMENT_SUMMARY_UNAVAILABLE
            gen_meta = {
                "mode": "rule_based",
                "model": "deterministic-financial-engine",
                "reason": "document_summary_unavailable",
            }
            if generated:
                gen_meta["providerStatus"] = generated.get("mode")
                gen_meta["validationErrors"] = generated.get("validationErrors", [])
                gen_meta["providerErrors"] = generated.get("providerErrors", [])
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
            elif performance_comparison:
                gen_meta["reason"] = "performance_comparison"
            elif evidence.get("candidateExhausted"):
                gen_meta["reason"] = "candidate_exhausted"
            elif short_ack:
                gen_meta["reason"] = f"short_ack:{short_ack}"
            elif is_known_concept:
                gen_meta["reason"] = "verified_glossary_term"
            elif reattachment_needed:
                gen_meta["reason"] = "reattachment_needed"
            if generated:
                gen_meta["reason"] = generated.get("mode", "empty_response")
                gen_meta["validationErrors"] = generated.get("validationErrors", [])
                gen_meta["providerStatus"] = generated.get("status")
                gen_meta["providerErrors"] = generated.get("providerErrors", [])
                gen_meta["retryAfter"] = generated.get("retryAfter")

        if theme_rationale and intent == "explore" and theme_rationale not in raw_answer:
            raw_answer = f"{theme_rationale}\n\n{raw_answer}"
        if generated:
            for key in ("provider", "fallbackFrom", "fallbackReason", "fallbackStatus"):
                if key in generated:
                    gen_meta[key] = generated[key]
        gen_meta["requested"] = generation_requested or gen_meta.get("scopeCategory") == "casual_chat"
        if plan_meta:
            gen_meta["planning"] = plan_meta
        if generation_requested:
            gen_meta["providerOutcome"] = (
                generated.get("mode", "generated") if generated else "missing_api_key"
            )

        answer_text = (sanitize_answer_text(raw_answer) if response_mode in _FOCUSED_RESPONSE_MODES
                       else verify_and_refine_answer(raw_answer, effective_message, intent, evidence))
        if runtime_attachments and not doc_summary_only and response_mode not in SCOPE_NOTICES:
            att_note = _build_attachment_reference_note(evidence)
            if att_note and "첨부 문서 참고" not in answer_text:
                answer_text = f"{answer_text}\n\n{att_note}"

        # Strip transient attachment raw text before persisting anywhere (P08-13)
        evidence.pop("_turnAttachments", None)
        evidence.pop("_turnAttachmentTexts", None)
        evidence.pop("_documentSummaryOnly", None)

        if response_mode in _NEWS_RESPONSE_MODES and "newsSourceIds" not in evidence:
            evidence["newsSourceIds"] = [article.get("sourceId") for article in evidence.get("displayedNews") or []]
        news_presentation = {}
        if response_mode == "news_facts" and evidence.get("newsFactGroups"):
            news_presentation["newsFactGroups"] = evidence["newsFactGroups"]
        elif response_mode in {"company_news", "news_refresh", "news_direct"} and evidence.get("newsCards"):
            news_presentation.update(newsCards=evidence["newsCards"], newsCoverageNote=evidence.get("newsCoverageNote", ""),
                                     newsLayout=news_answer_layout(evidence["answerRequirements"], len(evidence["newsCards"])))
        answer_sections = build_answer_sections(answer_text, intent, gen_meta.get('reason', ''))
        reading_blocks = build_reading_blocks(
            answer_text, comparison=str((concept_info or {}).get('conceptKey', '')).startswith('compare:')
        ) if intent == 'concept' or response_mode in {"company_roles", "business_roles"} else []

        quote_result = response_mode == "quote_lookup" or (
            reuse_previous_answer and evidence.get("responseMode") == "quote_lookup"
        )
        canvas_available = (
            intent in ("explore", "analyze", "compare", "evaluate", "summary")
            and bool(evidence.get("companies"))
            and not evidence.get("fetchFailed")
            and not quote_result
        )
        market_report = evidence.get(market_field)
        save_quote = quote_result and bool(evidence.get("sources"))
        result_id = f"res-{uuid4().hex}" if canvas_available or market_report or save_quote else ""
        if performance is not None:
            years = performance.get("comparisonYears") or []
            companies = evidence.get("companies") or []
            suggestions = [
                {
                    "id": "annual-explain-change",
                    "label": "실적이 달라진 이유",
                    "text": f"{companies[0]['name']} {years[0]}과 {years[1]} 실적이 왜 달라졌어?",
                    "intent": "analyze",
                }
            ] if response_mode == "annual_results" and companies and len(years) == 2 else []
        elif response_mode in SCOPE_NOTICES:
            suggestions = scope_actions
        elif industry_request:
            suggestions = evidence.get("industrySuggestions", [])
        else:
            suggestions = _select_answer_actions(decisions, _answer_followups(intent, response_mode, evidence))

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
        elif canvas_available or save_quote:
            stored_result = {
                "resultId": result_id,
                "conversationId": conv_id,
                "sessionId": (session_id or "default-session").strip() or "default-session",
                "question": effective_message,
                "originalQuestion": message,
                "effectiveQuestion": effective_message,
                "intent": intent,
                "canvasAvailable": canvas_available,
                "preferredCanvasTab": preferred_canvas_tab,
                "preferredPricePeriod": preferred_price_period,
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
                "displayedNews": evidence.get("displayedNews") or [],
                "newsSourceIds": evidence.get("newsSourceIds"),
                **news_presentation,
                "responseMode": response_mode,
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
                "suggestions": deepcopy(suggestions),
                "attachments": deepcopy(attachment_meta_list),
                "createdAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
            if performance is not None:
                stored_result[performance_key] = performance
            elif bound_change:
                previous_key = "quarterlyResults" if evidence.get("quarterlyResults") else "annualResults"
                stored_result[previous_key] = evidence[previous_key]

        assistant_msg = {
            "id": f"msg-ai-{uuid4().hex}",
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
        if response_mode in _NEWS_RESPONSE_MODES:
            assistant_msg["newsSourceIds"] = evidence.get("newsSourceIds")
            assistant_msg.update(news_presentation)
        if performance is not None:
            assistant_msg[performance_key] = performance
        if industry_request:
            assistant_msg["industryPresentation"] = evidence.get("industryPresentation")
            conversation["context"][INDUSTRY_FOCUS] = evidence["industryFocus"]
            if axis_choices := evidence.get(PENDING_AXIS_CHOICES):
                conversation["context"][PENDING_AXIS_CHOICES] = axis_choices

        assistant_msg["executionTrace"] = finish_turn_trace(intent=intent, response_mode=response_mode)
        computed_title = compute_conversation_title(
            intent=intent,
            first_question=effective_message,
            theme=evidence.get("theme"),
            companies=evidence.get("companies") or [],
        )
        try:
            await conversation_repo.commit_turn(
                conv_id, messages=[user_msg_record, assistant_msg], next_context=conversation["context"],
                title_candidate=computed_title, result=stored_result, result_repo=analysis_result_repo,
                session_id=session_id,
            )
        except TurnPersistenceError:
            record_trace_step(stage="storage", module="db.repositories", title="대화 저장",
                              status="error", error="turn_persistence_failed")
            return {"error": "대화를 저장하지 못했어요. 잠시 후 다시 보내 주세요.", "conversationId": conv_id,
                    "executionTrace": finish_turn_trace(intent=intent, response_mode=response_mode)}

        updated_conv = await conversation_repo.get_or_create_conversation(conv_id, session_id=session_id)
        return {
            "conversationId": conv_id,
            "context": updated_conv["context"],
            "message": assistant_msg,
            "result": stored_result,
        }
    except Exception as exc:
        logging.getLogger(__name__).exception("Chat turn failed")
        record_trace_step(stage="processing", module=__name__ + ".process_chat_message", title="대화 처리",
                          status="error", error=type(exc).__name__)
        return {"error": "자료를 처리하는 중 문제가 발생했어요. 잠시 후 다시 시도해 주세요.",
                "conversationId": conv_id, "executionTrace": finish_turn_trace()}
    finally:
        restore_turn_cooldowns(cooldown_token)
        reset_turn_trace(trace_token)
        conversation_repo.release_conversation_lock(conv_id)

