"""Turn explicitly reported HBM milestones into issues with company evidence."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import re

from backend.adapters.catalog import COMPANIES
from backend.adapters.semiconductor_business_sources import BusinessSource, HBM_BUSINESS_SOURCES, HBM_CANDIDATES
from backend.adapters.world_market import MarketArticle
from backend.core.time import KST


_HEADLINE = re.compile(
    r"^(?:\[[^\]]{1,20}\]\s*)?(?P<company>삼성전자|SK\s*하이닉스)(?:가|는|은|이)?[\s,:·…]+"
    r"(?:(?:세계\s*최초|업계\s*최고\s*성능의|차세대|\d+\s*단)\s+)*[‘“'\"]?"
    r"(?P<product>HBM\s*4E?)(?![a-z0-9])[’”'\"]?(?:를|을|의)?\s*"
    r"(?:세계\s*최초\s+)?(?P<action>(?:본격\s*)?양산(?:에|을)?\s*(?:시작|개시|돌입|착수|출하)|"
    r"(?:첫\s*)?샘플(?:을)?\s*(?:첫\s*)?(?:출하|공급))"
    r"(?:했다|했다고|한다고|한다)?(?=$|[\s,.;:…!‘’“”'\"])",
    re.IGNORECASE,
)
_UNCONFIRMED = re.compile(
    r"예정|전망|가능성|기대|계획|검토|준비|목표|추진|임박|루머|소문|부인|연기|취소|중단|"
    r"하려|전해질|할\s*듯|[?？]|앞두|이르면|부정|실패|여부|차질|미정|보류|부족|하나(?:\s|$)"
)
COMPANY_RELATION_LABELS = {"direct": "직접 관련", "indirect": "간접 관련", "hold": "보류"}
_STATUS_ORDER = tuple(COMPANY_RELATION_LABELS)


@dataclass(frozen=True)
class SemiconductorEvent:
    issuer_id: str
    product: str
    kind: str
    reported_on: date


def _event_from_article(article: MarketArticle) -> SemiconductorEvent | None:
    headline = article.title.strip()
    match = _HEADLINE.match(headline)
    if not match or _UNCONFIRMED.search(headline):
        return None
    # Explicit subject and product in the headline. A conflicting forecast in
    # the adjoining news excerpt must not turn into a confirmed milestone.
    context = re.split(r"[.!?。](?:\s|$)", article.excerpt, maxsplit=1)[0]
    if _UNCONFIRMED.search(context) and re.search(r"HBM\s*4E?|양산|샘플", context, re.I):
        return None
    issuer = "samsung-elec" if match["company"] == "삼성전자" else "sk-hynix"
    product = re.sub(r"\s+", "", match["product"]).upper()
    kind = "mass_production" if "양산" in match["action"] else "sample_shipment"
    return SemiconductorEvent(issuer, product, kind, article.published.astimezone(KST).date())


def collect_semiconductor_events(
    articles: list[MarketArticle], now: datetime,
) -> dict[SemiconductorEvent, list[MarketArticle]]:
    events = defaultdict(list)
    used_urls = set()
    oldest = now - timedelta(hours=36)
    eligible = (a for a in articles if a.published.utcoffset() is not None and oldest <= a.published <= now)
    for article in sorted(eligible, key=lambda a: (a.published, a.url), reverse=True):
        if article.url in used_urls or not article.url.startswith(("https://", "http://")) or not article.publisher.strip():
            continue
        event = _event_from_article(article)
        if event is not None:
            events[event].append(article)
            used_urls.add(article.url)
    return dict(events)


def assess_semiconductor_companies(
    event: SemiconductorEvent,
    business_sources: Mapping[str, tuple[BusinessSource, ...]] = HBM_BUSINESS_SOURCES,
) -> list[dict]:
    assessments = []
    for company_id in HBM_CANDIDATES:
        company = COMPANIES[company_id]
        status, reason = "hold", "이 사건과 이어지는 사업 또는 지분 근거를 확인하지 못했습니다."
        sources = []
        for source in business_sources.get(company_id, ()):
            if source.published_on > event.reported_on:
                continue
            if source.relationship == "ownership" and source.linked_company_id == event.issuer_id:
                status, reason = "indirect", source.fact
            elif event.product in source.products and source.relationship == "equipment":
                status, reason = "indirect", source.fact
            elif event.product in source.products and source.relationship == "product":
                status = "direct" if company_id == event.issuer_id else "hold"
                reason = (f"보도에서 사건 당사자로 밝혀졌습니다. {source.fact}" if status == "direct" else
                          f"{source.fact} 해당 사건에 이 기업이 참여했다는 근거는 확인되지 않았습니다.")
            else:
                continue
            sources.append({"label": source.title, "url": source.url, "date": source.published_on.isoformat()})
            break
        assessments.append({
            "companyId": company_id, "name": company["name"], "ticker": company["ticker"],
            "status": status, "reason": reason, "sources": sources,
        })
    return sorted(assessments, key=lambda item: _STATUS_ORDER.index(item["status"]))


def select_semiconductor_issue(articles: list[MarketArticle], now: datetime) -> dict | None:
    first = next(iter(collect_semiconductor_events(articles, now).items()), None)
    return build_semiconductor_issue(*first) if first else None


def build_semiconductor_issue(event: SemiconductorEvent, reports: list[MarketArticle]) -> dict:
    issuer = COMPANIES[event.issuer_id]["name"]
    action = "양산 시작" if event.kind == "mass_production" else "샘플 출하"
    return {
        "region": "업종",
        "title": f"{issuer} {event.product} {action}",
        "analysis": "샘플 출하는 고객에게 평가용 제품을 제공하는 단계입니다." if event.kind == "sample_shipment" else "",
        "metrics": "",
        "event": {
            "id": f"{event.issuer_id}-{event.product.lower()}-{event.kind}-{event.reported_on.isoformat()}",
            "kind": event.kind, "product": event.product, "issuerId": event.issuer_id,
            "firstPublishedAt": reports[-1].published.astimezone(KST).isoformat(),
        },
        "sources": [{"label": article.publisher, "url": article.url, "date": article.published.astimezone(KST).date().isoformat()}
                    for article in reports],
        "companyAssessments": assess_semiconductor_companies(event),
    }
