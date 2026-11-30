"""Compose enterprise lookup replies and preserve facts as individually sourced items."""
from __future__ import annotations

import re
import time

from backend.llm.generation import generate_response
from backend.llm.industry_narrative import read_industry_narrative
from backend.services.chat.discovery_diagnostics import unsearched_axes


_ACTIVITY = {
    "manufacturing": "제조·생산",
    "development": "개발·운영",
    "operation": "운영",
    "supply": "공급·납품",
    "release": "제품 출시",
    "business": "관련 사업",
    "app_provider": "앱 제공",
    "contract": "공급계약",
    "exposure": "사업 영향 보도",
    "listed_product": "거래소 주요제품",
    "listed_sector": "거래소 업종",
    "product_context": "제품 연관 확인",
}


def build_industry_reply(
    request: dict, meta: dict, companies: list[dict], focus: dict, *, empty: str = "", partial: str = "",
) -> dict:
    sources = {}
    items = []
    candidates = []
    topic = " ".join(request["topic"].split())
    for position, company in enumerate(companies, 1):
        display = company["name"]
        if request["listedOnly"] and company.get("ticker"):
            display += f" ({company['ticker']})"
        primary = company["evidence"]
        supporting = [primary, *company.get("detailEvidence", [])]
        passages = []
        for source in supporting:
            if not source.get("sourceId") or not source.get("url"):
                continue
            source_id = source["sourceId"]
            sources[source_id] = source
            article_title = source.get("title") or ""
            snippet = source.get("snippet") or ""
            # Use a candidate-specific approved quote instead of the entire article
            # excerpt when the extractor selected one. Secondary records were
            # already assigned to this company by the discovery service.
            proof = company.get("quote") if source is primary else None
            if not proof:
                proof = snippet
            passage = f"{article_title}\n{proof}" if article_title else proof
            if passage.strip():
                passages.append({"id": source_id, "text": passage[:720]})
        detail = next((source for source in supporting if source.get("displayText")), None)
        reference_ids = [primary["sourceId"]] if primary.get("sourceId") in sources else []
        if detail and detail.get("sourceId") in sources:
            reference_ids.insert(0, detail["sourceId"])
        # Preserve all verified secondary supporting sources rather than only the first displayText item.
        extra_detail_ids = [
            source["sourceId"]
            for source in company.get("detailEvidence", [])
            if source.get("sourceId") in sources
        ]
        pre_explained = str(company.get("groundedExplanation") or "").strip()
        description = pre_explained or _fallback_detail(company, topic, detail)
        if not pre_explained and company["role"] == "app_provider":
            operator = next((source for source in supporting if source.get("appActivity") == "운영"), None)
            if operator and operator.get("sourceId") in sources and operator != detail:
                description += f" {operator['displayText']}"
                reference_ids.append(operator["sourceId"])
        required_sources = [source_id for source_id in company.get("requiredSourceIds", []) if source_id in sources]
        role_label = "직접 생산" if company.get("ownsProduction") else _ACTIVITY.get(
            company.get("serviceActivity") or company["role"], "관련 사업"
        )
        items.append({
            "company": display,
            "text": _display_text(description, company["name"], display),
            "sourceIds": list(dict.fromkeys([*required_sources, *reference_ids, *extra_detail_ids])),
            "roleLabel": role_label,
        })
        if company.get("domainTopic"):
            items[-1]["domainTopic"] = str(company["domainTopic"])
        if isinstance(company.get("verification"), dict):
            items[-1]["verification"] = company["verification"]
        if re.fullmatch(r"\d{6}", company.get("ticker") or ""):
            items[-1]["listing"] = {"name": company["name"], "ticker": company["ticker"],
                                    "activity": role_label}
        # A registry field is a quoted data point. A model cannot infer a
        # manufacturing role or financial outlook from that field alone.
        if pre_explained or company["role"] in {"listed_product", "listed_sector", "product_context"}:
            continue
        candidates.append({
            "id": str(position), "company": company["name"], "role": company["role"],
            "serviceActivity": company.get("serviceActivity") or request.get("serviceActivity"),
            "product": company.get("product") or "", "usage": company.get("usage") or "", "passages": passages,
            "primarySource": primary.get("sourceId"), "requiredSources": required_sources,
            "detailSources": extra_detail_ids,
            **({"exposureQuote": company.get("quote", "")} if company["role"] == "exposure" else {}),
        })

    # An empty search or partial role match has a repository-validated limitation.
    # Let the model adapt the business explanations, with scope and identity set here.
    presentation = {
        "overview": _overview(request, items, partial),
        "items": items,
        "limitation": _limitation(request, items, empty, partial),
    }
    result = {
        "industryAnswer": _plain_text(presentation), "industryGeneration": meta,
        "industryPresentation": presentation, "industrySuggestions": _suggestions(request, companies),
        "sources": list(sources.values()), "industryFocus": focus,
    }
    if axes := unsearched_axes(request):
        result["pendingAxisChoices"] = axes
    if (not request.get("acceptedAxis") and not meta.get("groundedAttempted") and candidates
            and all(candidate["passages"] and candidate["primarySource"] in sources for candidate in candidates)):
        result["industryNarrativeRequest"] = {
            "topic": topic, "role": request["role"], "serviceActivity": request.get("serviceActivity"),
            "candidates": candidates, "partialMatch": bool(partial),
        }
    return result


def _overview(request: dict, items: list[dict], partial: str) -> str:
    if not items:
        return ""
    names = ", ".join(re.sub(r" \(\d{6}\)$", "", item["company"]) for item in items)
    # The pre-search themeRationale is an unverified hypothesis; summarize verified facts only.
    if partial:
        return partial
    if request.get("action") == "filter":
        return f"앞서 소개한 곳 중 요청한 조건에 맞는 기업은 {names}입니다."
    if request.get("action") == "more":
        return f"추가로 확인한 곳은 {names}입니다."
    topic = request["topic"]
    if request.get("relation") == "event" or all(item.get("listing", {}).get("activity") == _ACTIVITY["exposure"] for item in items):
        return f"‘{topic}’ 변화가 사업에 미치는 영향을 다룬 보도에서 {names} 관련 내용을 확인했어요."
    if request.get("ownProduction"):
        return f"‘{topic}’의 직접 생산이 확인된 기업은 {names}입니다."
    verified_domains = list(dict.fromkeys(
        str(item.get("domainTopic") or "").strip() for item in items if str(item.get("domainTopic") or "").strip()
    ))
    if len(verified_domains) > 1:
        domains = ", ".join(verified_domains[:3])
        return (f"이번 조회에서는 {domains} 분야에서 {names}의 실제 사업을 확인했어요."
                if request["listedOnly"] else f"이번 조회에서는 {domains} 분야에서 {names}을 확인했어요.")
    topic = verified_domains[0] if verified_domains else topic
    return (
        f"{topic} 사업을 확인한 국내 상장사는 {names}입니다."
        if request["listedOnly"] else f"{topic} 분야에서 확인한 기업은 {names}입니다."
    )


def _limitation(request: dict, items: list[dict], empty: str, partial: str) -> str:
    if not items:
        return empty
    if partial:
        return ""
    limit = request.get("limit") or 0
    if limit > len(items):
        return f"요청하신 {limit}곳 가운데, 이번 조회에서는 조건에 맞는 기업 {len(items)}곳까지 확인했어요."
    return ""


def _fallback_detail(company: dict, topic: str, detail: dict | None) -> str:
    product = f" ‘{company['product']}’" if company.get("product") else ""
    role = company.get("serviceActivity") or company["role"]
    detail_text = detail["displayText"] if detail else ""
    # A limitation the evidence layer attached (for example an unconfirmed usage) stays visible.
    scope_note = str(company.get("scopeLimitation") or "").strip()
    if role == "exposure":
        return company["quote"]
    if company.get("ownsProduction") and detail and detail.get("productLabel"):
        return f"공시 생산실적표에 ‘{detail['productLabel']}’의 실제 생산량과 가동률을 함께 기재했습니다."
    if summary := company.get("businessSummary"):
        body = f"{summary} {detail_text}".strip()
        return f"{body} {scope_note}".strip() if scope_note and scope_note not in body else body
    if role == "app_provider":
        introduction = f"앱 등록정보에서{product}의 제공사로 확인돼요."
        return f"{introduction} 앱 소개에 따르면 {detail_text}" if detail_text else introduction
    if role == "release":
        return f"{topic} 제품{product}의 출시가 확인됐어요. {detail_text}".strip()
    if role == "contract":
        return f"{topic} 공급계약을 체결했다는 사실이 확인됐어요."
    if detail_text:
        return f"{detail_text} {scope_note}".strip()
    if quote := " ".join(str(company.get("quote") or "").split()).rstrip("."):
        # Without a product field, the verified source sentence is the most specific fact available.
        return f"자료에서 ‘{quote}’는 내용을 확인했어요. {scope_note}".strip()
    if product:
        return f"{topic} {_ACTIVITY[role]}에 해당하며, 근거에서 확인한 제품은{product}예요. {scope_note}".strip()
    activity = "관련" if role == "business" else _ACTIVITY[role]
    return f"{topic} {activity} 사업이 확인돼요. {scope_note}".strip()


def _suggestions(request: dict, companies: list[dict]) -> list[dict]:
    if request.get("action") == "reference":
        return []
    choices = [
        {"id": f"alt-axis-{index}", "text": axis["effectiveMessage"], "label": axis["label"], "intent": "general"}
        for index, axis in enumerate(unsearched_axes(request), 1)
        if axis.get("label") and axis.get("effectiveMessage")
    ]
    if companies:
        choices.append({"text": "다른 업체도 있어?", "label": "다른 기업 더 찾아보기"})
        if not request["listedOnly"] and not request.get("region"):
            choices.insert(0, {"text": "그중 국내 상장사만", "label": "이 중 국내 상장사 보기"})
    return choices


def _plain_text(presentation: dict) -> str:
    items = presentation["items"]
    lines = [presentation["overview"]]
    for item in items:
        name = item["company"]
        text = item["text"]
        value = text if text.startswith(name) else f"{name} — {text}"
        lines.append(f"• {value}" if len(items) > 1 else value)
    lines.append(presentation["limitation"])
    return "\n\n".join(filter(None, lines))


def _display_text(text: str, name: str, display: str) -> str:
    if name != display and text.casefold().startswith(name.casefold()) and not text.startswith(display):
        return display + text[len(name):]
    return text


async def write_industry_answer(question: str, evidence: dict) -> None:
    request = evidence.pop("industryNarrativeRequest", None)
    if not request:
        return
    t_start = time.monotonic()
    generated = await generate_response(
        question, "industry_narrative", False, {"industryNarrative": request},
    )
    narrative_ms = int((time.monotonic() - t_start) * 1000)
    generated = generated or {}
    meta = evidence["industryGeneration"]
    if isinstance(meta.get("diagnostics"), dict):
        meta["diagnostics"]["narrativeMs"] = narrative_ms
    meta["candidateMode"] = meta["mode"]
    explanations, findings = read_industry_narrative(generated["text"], request) if generated.get("text") else ({}, [])
    if not explanations:
        diagnostics = findings or generated.get("validationErrors") or []
        evidence["industryGeneration"] = {
            **meta, "mode": "rule_based", "reason": "industry_verified_evidence_fallback",
            "narrativeStatus": "validation_rejected" if diagnostics else generated.get("mode", "unavailable"),
            **({"narrativeProvider": generated["provider"]} if generated.get("provider") else {}),
            **({"narrativeValidationErrors": diagnostics} if diagnostics else {}),
        }
        return

    for candidate in request["candidates"]:
        item = evidence["industryPresentation"]["items"][int(candidate["id"]) - 1]
        explanation, source_id = explanations[candidate["id"]]
        item["text"] = _display_text(explanation, candidate["company"], item["company"])
        # Keep the role source and verified secondary detail sources visible even
        # when the narrative draws its phrasing from a single selected passage.
        item["sourceIds"] = list(dict.fromkeys([
            *candidate.get("requiredSources", []),
            source_id,
            candidate["primarySource"],
            *candidate.get("detailSources", []),
        ]))
    evidence["industryAnswer"] = _plain_text(evidence["industryPresentation"])
    evidence["industryGeneration"] = {
        **{key: value for key, value in meta.items() if key not in ("provider", "model", "fallbackFrom", "fallbackReason", "status")},
        **{key: generated[key] for key in ("provider", "model", "mode", "fallbackFrom", "fallbackReason") if key in generated},
        "reason": "industry_evidence_narrative",
    }
