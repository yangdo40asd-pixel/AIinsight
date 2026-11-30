"""Session evidence memory and conversation history formatting for the conversational agent."""
from __future__ import annotations

from copy import deepcopy
from typing import Any, Dict, List, Optional


MAX_ACTIVE_COMPANIES = 4
MAX_DART_PASSAGES_PER_COMPANY = 8
MAX_DART_CHARS_PER_COMPANY = 3600
MAX_NEWS_TITLES_PER_COMPANY = 6
MAX_HISTORY_TURNS = 8
MAX_HISTORY_MSG_CHARS = 750


def empty_agent_memory() -> Dict[str, Any]:
    return {
        "activeCompanies": [],
        "activeDiscovery": {},
        "lastMarketBriefSummary": "",
    }


def get_agent_memory(context: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Return a clean, bounded copy of session agentMemory from conversation context."""
    raw = (context or {}).get("agentMemory")
    if not isinstance(raw, dict):
        return empty_agent_memory()
    companies = []
    for item in raw.get("activeCompanies") or []:
        if not isinstance(item, dict) or not (item.get("name") or item.get("ticker")):
            continue
        companies.append({
            "id": str(item.get("id") or ""),
            "name": str(item.get("name") or ""),
            "ticker": str(item.get("ticker") or ""),
            "themeId": item.get("themeId"),
            "lastResultId": str(item.get("lastResultId") or ""),
            "quoteSummary": str(item.get("quoteSummary") or ""),
            "valuationSummary": str(item.get("valuationSummary") or ""),
            "dartTitle": str(item.get("dartTitle") or ""),
            "dartDate": str(item.get("dartDate") or ""),
            "dartUrl": str(item.get("dartUrl") or ""),
            "dartSourceId": str(item.get("dartSourceId") or ""),
            "dartPassages": _cap_passages(item.get("dartPassages") or []),
            "financialSummary": str(item.get("financialSummary") or ""),
            "financialTable": list(item.get("financialTable") or [])[:8],
            "newsTitles": [str(t) for t in (item.get("newsTitles") or []) if str(t).strip()][:MAX_NEWS_TITLES_PER_COMPANY],
            "sources": _compact_sources(item.get("sources") or []),
        })
    discovery = raw.get("activeDiscovery")
    if not isinstance(discovery, dict):
        discovery = {}
    return {
        "activeCompanies": companies[:MAX_ACTIVE_COMPANIES],
        "activeDiscovery": deepcopy(discovery),
        "lastMarketBriefSummary": str(raw.get("lastMarketBriefSummary") or "")[:800],
    }


def _cap_passages(passages: List[Any]) -> List[str]:
    result: List[str] = []
    total = 0
    for raw in passages:
        text = " ".join(str(raw or "").split()).strip()
        if not text:
            continue
        if len(result) >= MAX_DART_PASSAGES_PER_COMPANY:
            break
        remaining = MAX_DART_CHARS_PER_COMPANY - total
        if remaining < 60:
            break
        clipped = text[:remaining]
        result.append(clipped)
        total += len(clipped)
    return result


def _compact_sources(sources: List[Any]) -> List[Dict[str, Any]]:
    compacted: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for src in sources:
        if not isinstance(src, dict):
            continue
        sid = str(src.get("sourceId") or "")
        if not sid or sid in seen:
            continue
        seen.add(sid)
        entry: Dict[str, Any] = {
            "sourceId": sid,
            "type": str(src.get("type") or "official"),
            "title": str(src.get("title") or ""),
            "shortLabel": str(src.get("shortLabel") or src.get("title") or ""),
            "companyName": str(src.get("companyName") or ""),
            "publisher": str(src.get("publisher") or ""),
            "date": str(src.get("date") or ""),
            "url": src.get("url"),
            "snippet": str(src.get("snippet") or "")[:400],
        }
        if src.get("companyId"):
            entry["companyId"] = src["companyId"]
        if isinstance(src.get("citedFacts"), list):
            entry["citedFacts"] = src["citedFacts"][:6]
        compacted.append(entry)
        if len(compacted) >= 6:
            break
    return compacted


def merge_company_memory(memory: Dict[str, Any], update: Dict[str, Any]) -> Dict[str, Any]:
    """Upsert a company's grounded evidence into memory and promote it to most-recent."""
    ticker = str(update.get("ticker") or "").strip()
    comp_id = str(update.get("id") or "").strip()
    name = str(update.get("name") or "").strip()
    if not (ticker or name):
        return memory

    existing_list: List[Dict[str, Any]] = list(memory.get("activeCompanies") or [])
    matched: Optional[Dict[str, Any]] = None
    remaining: List[Dict[str, Any]] = []
    for item in existing_list:
        same_ticker = bool(ticker and item.get("ticker") == ticker)
        same_id = bool(comp_id and item.get("id") == comp_id)
        same_name = bool(name and item.get("name") == name)
        if matched is None and (same_ticker or same_id or same_name):
            matched = dict(item)
        else:
            remaining.append(item)

    merged = dict(matched or {})
    for scalar_key in (
        "id", "name", "ticker", "themeId", "lastResultId",
        "quoteSummary", "valuationSummary", "dartTitle", "dartDate",
        "dartUrl", "dartSourceId", "financialSummary",
    ):
        val = update.get(scalar_key)
        if val not in (None, ""):
            merged[scalar_key] = val
        elif scalar_key not in merged:
            merged[scalar_key] = "" if scalar_key != "themeId" else None

    if update.get("dartPassages"):
        merged["dartPassages"] = _cap_passages(update["dartPassages"])
    else:
        merged["dartPassages"] = _cap_passages(merged.get("dartPassages") or [])

    if update.get("financialTable"):
        merged["financialTable"] = list(update["financialTable"])[:8]
    else:
        merged["financialTable"] = list(merged.get("financialTable") or [])[:8]

    if update.get("newsTitles"):
        merged["newsTitles"] = list(dict.fromkeys([
            *(str(t) for t in update["newsTitles"] if str(t).strip()),
            *(str(t) for t in (merged.get("newsTitles") or []) if str(t).strip()),
        ]))[:MAX_NEWS_TITLES_PER_COMPANY]
    else:
        merged["newsTitles"] = list(merged.get("newsTitles") or [])[:MAX_NEWS_TITLES_PER_COMPANY]

    merged_sources = list(update.get("sources") or []) + list(merged.get("sources") or [])
    merged["sources"] = _compact_sources(merged_sources)

    memory["activeCompanies"] = [merged, *remaining][:MAX_ACTIVE_COMPANIES]
    return memory


def record_discovery_memory(
    memory: Dict[str, Any],
    *,
    topic: str,
    shown_companies: List[Dict[str, str]],
    domains: List[str],
    pending_alt_axes: List[Dict[str, Any]],
    industry_focus: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Store recent discovery topic, shown tickers, and alt axes for natural follow-up turns."""
    prev = memory.get("activeDiscovery") if isinstance(memory.get("activeDiscovery"), dict) else {}
    same_topic = bool(topic and prev.get("topic") == topic)
    prior_shown = list(prev.get("shownCompanies") or []) if same_topic else []
    prior_tickers = list(prev.get("shownTickers") or []) if same_topic else []

    new_names = [str(c.get("name") or "").strip() for c in shown_companies if str(c.get("name") or "").strip()]
    new_tickers = [str(c.get("ticker") or "").strip() for c in shown_companies if str(c.get("ticker") or "").strip()]

    memory["activeDiscovery"] = {
        "topic": topic,
        "shownCompanies": list(dict.fromkeys([*prior_shown, *new_names]))[:20],
        "shownTickers": list(dict.fromkeys([*prior_tickers, *new_tickers]))[:20],
        "domains": list(dict.fromkeys(domains))[:5],
        "pendingAltAxes": deepcopy(pending_alt_axes[:4]),
        "industryFocus": deepcopy(industry_focus) if isinstance(industry_focus, dict) else {},
    }
    return memory


def format_recent_history(
    messages: Optional[List[Dict[str, Any]]],
    *,
    max_turns: int = MAX_HISTORY_TURNS,
    max_chars: int = MAX_HISTORY_MSG_CHARS,
) -> List[Dict[str, str]]:
    """Extract clean recent conversation history for planner and responder prompts."""
    if not messages:
        return []
    cleaned: List[Dict[str, str]] = []
    for msg in messages[-(max_turns * 2):]:
        role = msg.get("role")
        if role not in ("user", "assistant"):
            continue
        content = str(msg.get("content") or "").strip()
        if not content:
            continue
        if len(content) > max_chars:
            content = content[:max_chars].rstrip() + "…"
        cleaned.append({"role": role, "content": content})
    return cleaned[-(max_turns * 2):]


def summarize_memory_for_planner(memory: Dict[str, Any]) -> Dict[str, Any]:
    """Return a compact memory index so the planner knows what facts are already loaded."""
    companies_summary = []
    for item in memory.get("activeCompanies") or []:
        companies_summary.append({
            "name": item.get("name", ""),
            "ticker": item.get("ticker", ""),
            "hasDartProfile": bool(item.get("dartPassages")),
            "hasFinancials": bool(item.get("financialTable") or item.get("financialSummary")),
            "hasQuote": bool(item.get("quoteSummary")),
            "hasNews": bool(item.get("newsTitles")),
            "quoteSummary": item.get("quoteSummary", ""),
        })
    discovery = memory.get("activeDiscovery") or {}
    discovery_summary = {}
    if discovery.get("topic"):
        discovery_summary = {
            "topic": discovery.get("topic", ""),
            "shownCompanies": discovery.get("shownCompanies") or [],
            "domains": discovery.get("domains") or [],
            "pendingAltAxes": [
                {"label": ax.get("label", ""), "topic": ax.get("topic", ""), "role": ax.get("role", "direct")}
                for ax in (discovery.get("pendingAltAxes") or [])
                if isinstance(ax, dict) and ax.get("topic")
            ],
        }
    return {
        "activeCompanies": companies_summary,
        "activeDiscovery": discovery_summary,
        "hasMarketBrief": bool(memory.get("lastMarketBriefSummary")),
    }


def build_memory_evidence_for_responder(
    memory: Dict[str, Any],
    requested_names: Optional[List[str]] = None,
) -> tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Select grounded company/discovery memory records and their official sources for the responder."""
    active = memory.get("activeCompanies") or []
    selected: List[Dict[str, Any]] = []
    if requested_names:
        norm_targets = {name.replace(" ", "").casefold() for name in requested_names if name}
        for item in active:
            item_name = str(item.get("name") or "").replace(" ", "").casefold()
            item_ticker = str(item.get("ticker") or "").casefold()
            if item_name in norm_targets or item_ticker in norm_targets:
                selected.append(item)
    if not selected and active:
        selected = active[:2]

    sources: List[Dict[str, Any]] = []
    seen_src: set[str] = set()
    companies_payload = []
    for item in selected:
        companies_payload.append({
            "name": item.get("name", ""),
            "ticker": item.get("ticker", ""),
            "quoteSummary": item.get("quoteSummary", ""),
            "valuationSummary": item.get("valuationSummary", ""),
            "dartTitle": item.get("dartTitle", ""),
            "dartDate": item.get("dartDate", ""),
            "dartPassages": item.get("dartPassages") or [],
            "financialSummary": item.get("financialSummary", ""),
            "financialTable": item.get("financialTable") or [],
            "newsTitles": item.get("newsTitles") or [],
        })
        for src in item.get("sources") or []:
            sid = str(src.get("sourceId") or "")
            if sid and sid not in seen_src:
                seen_src.add(sid)
                sources.append(dict(src))

    payload: Dict[str, Any] = {
        "companies": companies_payload,
    }
    discovery = memory.get("activeDiscovery") or {}
    if discovery.get("topic"):
        payload["activeDiscovery"] = {
            "topic": discovery.get("topic"),
            "shownCompanies": discovery.get("shownCompanies") or [],
            "domains": discovery.get("domains") or [],
        }
    if memory.get("lastMarketBriefSummary"):
        payload["lastMarketBriefSummary"] = memory["lastMarketBriefSummary"]
    return payload, sources
