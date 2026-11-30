"""Structured discovery pipeline diagnostics and actionable empty-result messaging."""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass
class DiscoveryDiagnostics:
    articles_fetched: int = 0
    queries_total: int = 0
    queries_failed: int = 0
    krx_status: str = "not_checked"
    krx_matched: int = 0
    filings_requested: int = 0
    filings_read: int = 0
    extracted_count: int = 0
    rejected_by_own_production: int = 0
    rejected_by_role: int = 0
    rejected_by_listing: int = 0
    collection_ms: int = 0
    verify_ms: int = 0
    narrative_ms: int = 0
    failure_category: str = ""
    routing_failed: bool = False

    def to_meta(self) -> dict[str, int | str | bool]:
        meta: dict[str, int | str | bool] = {
            "articlesFetched": self.articles_fetched,
            "queriesTotal": self.queries_total,
            "queriesFailed": self.queries_failed,
            "krxStatus": self.krx_status,
            "krxMatched": self.krx_matched,
            "filingsRequested": self.filings_requested,
            "filingsRead": self.filings_read,
            "extractedCount": self.extracted_count,
            "rejectedByOwnProduction": self.rejected_by_own_production,
            "rejectedByRole": self.rejected_by_role,
            "rejectedByListing": self.rejected_by_listing,
            "collectionMs": self.collection_ms,
            "verifyMs": self.verify_ms,
            "narrativeMs": self.narrative_ms,
        }
        if self.failure_category:
            meta["failureCategory"] = self.failure_category
        if self.routing_failed:
            meta["routingFailed"] = True
        return meta


def domain_key(topic: str) -> str:
    """Compare business domain names regardless of spacing and separators."""
    return re.sub(r"[\s·/-]+", "", topic or "").casefold()


def searched_domain_keys(request: dict) -> set[str]:
    """Domains already searched in this turn or the previous turns of the same discovery."""
    names = [str(request.get("topic") or "")]
    names += [str(domain.get("topic") or "") for domain in request.get("domains") or () if isinstance(domain, dict)]
    names += [str(name) for name in request.get("searchedDomains") or ()]
    return {key for name in names if (key := domain_key(name))}


def unsearched_axes(request: dict) -> list[dict]:
    """Follow-up axes the user has not already seen searched."""
    searched = searched_domain_keys(request)
    return [axis for axis in request.get("altAxes") or ()
            if isinstance(axis, dict) and axis.get("topic") and domain_key(str(axis["topic"])) not in searched]


def _scope_label(request: dict) -> str:
    names = list(dict.fromkeys(
        str(domain.get("topic") or "").strip() for domain in request.get("domains") or ()
        if isinstance(domain, dict) and str(domain.get("topic") or "").strip()
    ))
    return ", ".join(names) if len(names) > 1 else request["topic"]


def format_empty_discovery(
    request: dict,
    diag: DiscoveryDiagnostics,
    *,
    action: str | None = None,
    event: bool = False,
    queried_terms: tuple[str, ...] = (),
) -> tuple[str, list[dict[str, str]]]:
    """Distinguish routing, provider and partial-filing failures, strict filter rejections, and valid empty results.

    Sets ``diag.failure_category``. The pre-search ``themeRationale`` is a hypothesis and is never shown here.
    """
    topic = request["topic"]
    role = request["role"]
    listed_only = bool(request.get("listedOnly"))
    scope = _scope_label(request)
    suggestions: list[dict[str, str]] = []

    if diag.routing_failed:
        diag.failure_category = "routing_failed"
        answer = (
            "질문의 의도와 조회할 사업 분야를 해석하는 단계에서 모델 응답을 받지 못했어요. "
            "찾으려는 구체적인 제품·서비스나 업종을 짧게 적어 다시 물어봐 주세요."
        )
        return answer, suggestions

    if listed_only and (
        diag.krx_status == "unavailable"
        or (diag.filings_requested > 0 and diag.filings_read == 0)
    ):
        diag.failure_category = "krx_unavailable" if diag.krx_status == "unavailable" else "filing_unavailable"
        missing = "거래소 상장법인 목록을" if diag.krx_status == "unavailable" else "일부 기업의 사업 공시를"
        answer = (
            f"이번 조회에서 {missing} 확인하지 못했어요. "
            f"확보한 자료만으로는 ‘{scope}’ 조건에 맞는 상장사를 특정하기 어려워요."
        )
        return answer, suggestions

    if listed_only and diag.filings_requested > diag.filings_read > 0 and diag.extracted_count == 0:
        diag.failure_category = "partial_filing_missing"
        answer = (
            f"‘{scope}’ 후보 공시 {diag.filings_requested}곳 중 {diag.filings_read}곳만 확인했고 "
            f"나머지 {diag.filings_requested - diag.filings_read}곳의 사업보고서는 불러오지 못했어요. "
            "확보한 자료만으로는 조건에 맞는 상장사가 없다고 단정하기 어려워요."
        )
        return answer, _broaden_suggestions(request)

    if diag.failure_category == "generation_failed":
        answer = (
            f"‘{scope}’ 후보 자료를 조회했지만 답변 생성 단계에서 응답을 받지 못했어요. "
            "잠시 후 다시 시도하거나 구체적인 품목명으로 질문해 주세요."
        )
        return answer, suggestions

    diag.failure_category = "valid_empty"
    if action == "more" and diag.queries_total > 0 and diag.queries_failed < diag.queries_total:
        answer = f"앞서 소개한 기업을 제외하고 이번 조회에서 ‘{scope}’의 조건에 맞는 기업을 추가로 확인하지 못했어요."
        return answer, suggestions

    if request.get("ownProduction") and diag.rejected_by_own_production > 0:
        entity = "국내 상장사는" if listed_only else (
            f"{request['region']} 기업은" if request.get("region") else "기업은"
        )
        answer = (
            f"‘{topic}’ 관련 기업은 있었지만, 자체 생산이 확인된 {entity} 찾지 못했어요. "
            "부품 생산이나 판매만 확인된 기업은 목록에서 제외했어요."
        )
        return answer, suggestions

    if listed_only and diag.rejected_by_listing > 0 and not request.get("ownProduction"):
        answer = f"{topic} 사업이 확인된 기업은 있었지만, 이번 조회에서 국내 상장 종목으로 일치하는 기업은 확인하지 못했어요."
        suggestions.append({
            "id": "relax-listing-filter",
            "label": "상장 제한 없이 보기",
            "text": f"{topic} 관련 기업 알려줘",
            "intent": "general",
        })
        return answer, suggestions

    if diag.queries_total > 0 and diag.queries_failed == diag.queries_total:
        diag.failure_category = "news_unavailable"
        answer = f"{topic} 관련 기업을 확인할 자료를 지금 불러오지 못했어요."
        return answer, suggestions

    if event:
        answer = f"이번에 조회한 보도에서는 ‘{topic}’ 변화가 어느 상장사의 매출·비용·수요에 어떻게 이어졌는지 확인하기 어려워요."
        return answer, suggestions

    if diag.rejected_by_role > 0 and role != "direct" and not request.get("ownProduction"):
        role_label = {
            "manufacturing": "제조·생산",
            "development": "운영" if request.get("serviceActivity") == "operation" else "개발·운영",
            "supply": "공급·납품",
            "release": "제품 출시",
        }.get(role, "요청한 역할")
        answer = (
            f"이번 조회에서 ‘{topic}’ 관련 자료는 확인됐지만, "
            f"요청하신 ‘{role_label}’ 역할까지 명확히 검증된 기업은 찾지 못했어요."
        )
        suggestions.append({
            "id": "relax-role-filter",
            "label": "관련 사업 기업으로 넓혀 보기",
            "text": f"{topic} 관련 상장사 알려줘" if listed_only else f"{topic} 관련 기업 알려줘",
            "intent": "general",
        })
        return answer, suggestions

    operation = {
        "manufacturing": "자체 생산이 확인된" if request.get("ownProduction") else "제조 활동이 확인된",
        "development": "운영 주체가 확인된" if request.get("serviceActivity") == "operation" else "개발 활동이 확인된",
        "supply": "실제 공급이 확인된",
        "release": "제품 출시가 확인된",
    }.get(role, "관련 사업이 확인된")
    entity = "국내 상장사는" if listed_only else (
        f"{request['region']} 기업은" if request.get("region") else "기업은"
    )
    buyer = f"{request['buyer']}에 공급되는 " if request.get("buyer") else ""
    answer = f"이번에 조회한 자료에서 ‘{buyer}{scope}’ {operation} {entity} 찾지 못했어요."
    if queried_terms:
        search_labels = ", ".join(queried_terms[:3])
        answer += f" ‘{search_labels}’ 표현도 검색에 사용했어요."
    if axes := unsearched_axes(request):
        topics = ", ".join(axis["topic"] for axis in axes[:2])
        answer += f" 이어서 {topics} 분야도 확인할 수 있어요."
    return answer, _broaden_suggestions(request)


def _broaden_suggestions(request: dict) -> list[dict[str, str]]:
    """Offer a wider role or listing scope when the strict request found no confirmed company."""
    topic = request["topic"]
    listed_only = bool(request.get("listedOnly"))
    if request.get("ownProduction"):
        return []
    if request["role"] != "direct":
        return [{
            "id": "broaden-topic-role",
            "label": "관련 사업 기업으로 넓혀 보기",
            "text": f"{topic} 관련 상장사 알려줘" if listed_only else f"{topic} 관련 기업 알려줘",
            "intent": "general",
        }]
    if listed_only:
        return [{
            "id": "broaden-topic-listing",
            "label": "상장 제한 없이 보기",
            "text": f"{topic} 관련 기업 알려줘",
            "intent": "general",
        }]
    return []
