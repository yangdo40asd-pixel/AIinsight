"""Structured discovery pipeline diagnostics and actionable empty-result messaging."""
from __future__ import annotations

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

    def to_meta(self) -> dict[str, int | str]:
        return {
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


def format_empty_discovery(
    request: dict,
    diag: DiscoveryDiagnostics,
    *,
    action: str | None = None,
    event: bool = False,
) -> tuple[str, list[dict[str, str]]]:
    """Distinguish provider failures, strict filter rejections, and zero-evidence results."""
    topic = request["topic"]
    role = request["role"]
    listed_only = bool(request.get("listedOnly"))
    suggestions: list[dict[str, str]] = []

    if listed_only and (
        diag.krx_status == "unavailable"
        or (diag.filings_requested > 0 and diag.filings_read == 0)
    ):
        missing = "거래소 상장법인 목록을" if diag.krx_status == "unavailable" else "사업 공시를"
        answer = (
            f"이번 조회에서 {missing} 확인하지 못했어요. "
            f"확보한 자료만으로는 ‘{topic}’ 조건에 맞는 상장사를 특정하기 어려워요."
        )
        return answer, suggestions

    if action == "more" and diag.queries_total > 0 and diag.queries_failed < diag.queries_total:
        answer = f"앞서 소개한 기업을 제외하고 이번 조회에서 ‘{topic}’의 조건에 맞는 기업을 추가로 확인하지 못했어요."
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
    parts = [f"이번에 조회한 자료에서 ‘{buyer}{topic}’ {operation} {entity} 찾지 못했어요."]
    rationale = str(request.get("themeRationale") or "").strip()
    hints = [str(h).strip() for h in (request.get("searchHints") or ()) if str(h).strip()]
    alt_axes = [
        str(axis.get("topic") or "").strip()
        for axis in (request.get("altAxes") or ())
        if isinstance(axis, dict) and str(axis.get("topic") or "").strip()
    ]
    if rationale:
        parts.append(rationale)
    if hints:
        parts.append(
            f"거래소 주요제품·공시·뉴스에서 {', '.join(hints[:5])} 중심으로 교차 확인했으나 "
            "요청 조건에 직접 부합하는 사업 근거가 충분한 상장사를 확정하지 못했습니다."
        )
    if alt_axes:
        parts.append(
            f"대신 관련성이 높은 {', '.join(alt_axes[:2])} 분야로 범위를 옮겨 바로 이어서 살펴보실 수 있어요."
        )
    answer = " ".join(parts)
    if role != "direct" and not request.get("ownProduction"):
        suggestions.append({
            "id": "broaden-topic-role",
            "label": "관련 사업 기업으로 넓혀 보기",
            "text": f"{topic} 관련 상장사 알려줘" if listed_only else f"{topic} 관련 기업 알려줘",
            "intent": "general",
        })
    elif listed_only and not request.get("ownProduction"):
        suggestions.append({
            "id": "broaden-topic-listing",
            "label": "상장 제한 없이 보기",
            "text": f"{topic} 관련 기업 알려줘",
            "intent": "general",
        })
    return answer, suggestions
