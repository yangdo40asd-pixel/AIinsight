"""Find companies for a product or industry outside the registered theme catalog."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from hashlib import sha256
import re
import time
from urllib.parse import urlsplit

from backend.adapters.app_store import search_app_listings
from backend.adapters.catalog import COMPANIES_LIST
from backend.adapters.industry_web import BusinessPage, ManufacturingEvidence, search_business_pages
from backend.adapters.market_client import search_krx_stock_sync
from backend.adapters.listed_products import DIRECTORY_URL, last_directory_status, listed_product_candidates
from backend.adapters.product_declarations import find_product_declaration
from backend.adapters.world_market import fetch_market_news
from backend.config import dart_api_key
from backend.core.execution_trace import record_trace_step
from backend.core.time import KST
from backend.llm.generation import generate_response
from backend.llm.turn_output import (
    allowed_discovery_roles,
    discovery_subject_pattern,
    industry_activity_supported,
    industry_compound_subject_pattern,
    industry_subject_pattern,
    read_industry_companies,
    read_industry_companies_detailed,
)
from backend.services.chat.article_actor_extractor import (
    extract_article_actors,
    extract_corroborated_launches,
    extract_headline_companies,
    find_company_topic_news_evidence,
    rank_directory_by_article_mentions,
)
from backend.services.chat.discovery_diagnostics import DiscoveryDiagnostics, format_empty_discovery
from backend.services.chat.industry_answer import build_industry_reply as _reply
from backend.services.chat.question_scope import business_topic
from backend.services.chat.topic_expander import compound_head_fallbacks, decompose_hint_terms, expand_topic_terms
from backend.services.finance.business_evidence import company_product_details, find_official_activity, load_business_documents


_ROSTER_START = re.compile(r"(?:제조사|생산업체)(?:별)?\s*(?:순위표|순위|점유율)(?:는|은|를|이)?\s*")
_ROSTER_ENTRY = re.compile(
    r"(?:^|,)\s*(?:[^,.;]{0,30}?기준\s+)?(?P<name>[가-힣A-Za-z][가-힣A-Za-z0-9·& -]{1,34}?)"
    r"\s+\d+(?:\.\d+)?\s*%(?:을|를|은|는|이|가)?(?=\s|[,.]|$)"
)
_QUOTED_PRODUCT = re.compile(r"[‘'\"“]([^’'\"”]{2,28})[’'\"”](?=\s*(?:등)?(?:를|을)?\s*(?:출시|선보|내놓|내놨))")
_SEARCH_TERMS = {
    "direct": ("제조", "생산", "제조사", "개발", "출시"),
    "manufacturing": ("제조사", "생산", "제조", "출시", "신제품"),
    "development": ("개발", "운영", "서비스"),
    "supply": ("공급 업체", "납품", "공급"),
    "release": ("출시", "신제품", "제품 발표"),
}
_DOMESTIC_REGIONS = {"국내", "한국", "대한민국", "우리나라"}
_APP_PRODUCT = re.compile(r"(?:^|\s)(?:모바일\s*)?(?:앱|어플(?:리케이션)?|애플리케이션)$", re.I)
_PAGE_BREAK = re.compile(r"(?<=[.!?。])\s+|(?=\s+#\s)|\s{2,}")
_PRODUCT_CODE = re.compile(r"(?<![A-Za-z0-9])([0-9]{1,4}[A-Za-z]{1,4})(?![A-Za-z0-9])")
_USE_WORD = re.compile(r"활용|사용|쓰이|용도|설계|탑재|제공|기능|지원|출시|대표\s*제품|주력\s*제품|"
                       r"\b(?:used\s+for|designed\s+for|supports?|features?|equipped|excels?\s+in|developed)\b", re.I)
_FUTURE_RELEASE = re.compile(r"예정|계획|전망|검토|가능성|목표|제안|추진|앞둔|찾는다|취소|보류|하지\s*(?:않|못)|미지원|적합하지")
_OTHER_SUBJECT = re.compile(r"(?<![가-힣A-Za-z0-9])[가-힣A-Za-z0-9·&]{2,30}(?:는|은|이|가)\s+")
_APP_FEATURE = re.compile(r"검색|저장|찾을\s*수|확인할\s*수|공유|가져오|제공|관리|등록|정리|지원")
_APP_SENTENCE = re.compile(r"(?:습니다|있어요|돼요|해요|합니다|줍니다)[.!?。]?$|\b(?:lets you|allows you|can)\b", re.I)
_APP_POPULARITY = re.compile(r"^\d[\d,.]*\s*(?:만|천|백)?(?:여)?\s*(?:개|건|명|유저)(?:가|이|의|을|를)?\s+")
_APP_NEGATION = re.compile(r"없(?:습니다|어요)|않(?:습니다|아요)|불가능|지원되지|불가(?:합니다|능)")
_APP_INSTRUCTION = re.compile(r"시도하십시오|클릭하세요|눌러주세요|확인하세요|다운로드하세요")
_APP_SEARCH_TASKS = {"검색": r"검색|찾(?:을|기|아)", "찾기": r"검색|찾(?:을|기|아)", "저장": r"저장|보관",
                     "관리": r"관리|정리", "예약": r"예약|예매", "기록": r"기록|입력", "공유": r"공유|공개"}
_APP_FEATURE_HEADING = re.compile(r"^[가-힣A-Za-z0-9 -]{2,60}\s+(?:검색|관리|기록|저장|지원)(?:은|는)\s+")
_APP_LEGAL_OPERATOR = re.compile(
    r"(?P<company>(?:주식회사|\(주\)|㈜)\s*[가-힣A-Za-z0-9·&]{2,30})"
    r"\s*(?:\([^)]{2,60}\))?\s*(?:가|이|에서)\s*(?:[^,.!?;]{0,24}?\s*)?(?P<activity>운영|제공)하"
    r"|(?:운영\s*(?:사|주체|회사)|서비스\s*제공자)\s*[:：]\s*(?P<company_alt>(?:주식회사|\(주\)|㈜)?\s*[가-힣A-Za-z0-9·&]{2,30})"
)
_NAMED_PRODUCT_FEATURE = re.compile(r"결합한|적용한|장착한|탑재한|지원하는|구현한|설계한")
_PURPOSE_PRODUCT = re.compile(
    r"(?P<purpose>[가-힣A-Za-z0-9][가-힣A-Za-z0-9· -]{1,44}?)(?:\s*전용|용|을\s*위한|를\s*위한|에\s*(?:쓰는|쓰이는|사용하는))"
    r"\s+(?P<product>[가-힣A-Za-z0-9][가-힣A-Za-z0-9· -]{1,40})"
)
_PURPOSE_ACTIVITY = re.compile(r"설계|활용|사용|수행|쓰이|사용할\s*수|운용|지원|특화")


def _manufacturer_rosters(articles: list[dict], subject: re.Pattern[str]) -> list[dict]:
    """Recover names when the article explicitly publishes a manufacturer list."""
    companies = []
    for article in articles:
        for sentence in re.split(r"(?<=[.!?])\s+|[…]+", article["excerpt"]):
            roster = _ROSTER_START.search(sentence)
            if not roster or not (subject.search(sentence) or subject.search(article["title"])):
                continue
            names = [entry["name"] for entry in _ROSTER_ENTRY.finditer(sentence[roster.end():])]
            if len(names) >= 2:
                companies.extend({"name": name, "role": "manufacturing", "source": article["id"], "product": ""}
                                 for name in names)
    return companies


def _company_key(name: str) -> str:
    return re.sub(r"\s+", "", re.sub(r"\(주\)|㈜|주식회사", "", name)).casefold()


def _compact_articles_for_llm(
    articles: list[dict],
    known_companies: tuple[str, ...],
    *,
    max_articles: int = 10,
    max_excerpt: int = 220,
) -> list[dict]:
    """Select the highest-signal articles and trim excerpts to stay safely inside LLM TPM budgets."""
    if len(articles) <= max_articles and all(len(a.get("excerpt") or "") <= max_excerpt for a in articles):
        return articles
    scored: list[tuple[int, int, dict]] = []
    known = tuple(name for name in known_companies if name)
    for idx, article in enumerate(articles):
        text = f"{article.get('title') or ''} {article.get('excerpt') or ''}"
        mentions_known = any(name in text for name in known)
        has_headline_actor = bool(extract_headline_companies(article.get("title") or ""))
        score = (2 if mentions_known else 0) + (1 if has_headline_actor else 0)
        scored.append((-score, idx, article))
    scored.sort(key=lambda row: (row[0], row[1]))
    compacted: list[dict] = []
    for _, _, article in scored[:max_articles]:
        excerpt = article.get("excerpt") or ""
        if len(excerpt) > max_excerpt:
            excerpt = excerpt[:max_excerpt].rsplit(" ", 1)[0]
        compacted.append({**article, "excerpt": excerpt})
    return compacted


def _corroborated_launch(
    articles: list[dict],
    subject: re.Pattern[str],
    *,
    known_companies: tuple[str, ...] = (),
) -> list[dict]:
    """Recognize a named launch when the news excerpt clips the end of the action."""
    return extract_corroborated_launches(articles, subject, known_companies=known_companies)


def _purpose_pattern(purpose: str) -> re.Pattern[str]:
    words = [industry_subject_pattern(word).pattern.removeprefix(r"(?<![가-힣A-Za-z0-9])") for word in purpose.split()]
    # Korean usage can insert a bound noun or a possessive marker between the use and its object.
    return re.compile(r"(?<![가-힣A-Za-z0-9])" + r"(?:물)?(?:의)?\s*".join(words), re.I)


def _usage_supported_launches(articles: list[dict], product: str, purpose: re.Pattern[str]) -> list[dict]:
    products = industry_subject_pattern(product)
    title_product = re.compile(products.pattern + r"(?:\s+(?:제품|모델|시리즈))?\s*['‘\"“]", re.I)
    examples = []
    for article in articles:
        # The released item must itself be the requested product. A component
        # or a software inspection solution used with it is a different item.
        if not title_product.search(article["title"]):
            continue
        for company in _corroborated_launch([article], products):
            model = re.sub(r"\s+", "", company["product"]).casefold()
            passages = re.split(r"(?<=[.!?])\s+|[…]+", article["excerpt"])
            for index, passage in enumerate(passages):
                match = purpose.search(passage)
                if not match:
                    continue
                context = passage[max(0, match.start() - 20):match.end() + 65]
                if not _PURPOSE_ACTIVITY.search(context) or _FUTURE_RELEASE.search(passage):
                    continue
                current = re.sub(r"\s+", "", passage).casefold()
                prior = re.sub(r"\s+", "", passages[index - 1]).casefold() if index else ""
                lead = re.sub(r"^\s*(?:이|해당)\s*(?:제품|모델|기체)(?:은|는|이|가)\s+", "", passage[:match.start()])
                carries_model = model in current or (model in prior and not _OTHER_SUBJECT.search(lead))
                if carries_model:
                    examples.append({**company, "usage": match[0]})
                    break
    return examples


def _reported_activities(
    articles: list[dict], subject: re.Pattern[str], roles: tuple[str, ...], *, buyer: str = "", service_activity: str = "",
    known_companies: tuple[str, ...] = (),
) -> list[dict]:
    """Reuse article statements with an explicit actor when generation is unavailable."""
    companies = []
    seen_records: set[tuple[str, str, str]] = set()
    for article in articles:
        actors = extract_article_actors(article, known_companies=known_companies)
        if not actors:
            continue
        statements = [article["title"], *re.split(r"(?<=[.!?])\s+|[…]+", article["excerpt"])]
        for name in actors:
            name_key = _company_key(name)
            for role in roles:
                record_key = (article["id"], name_key, role)
                if record_key in seen_records:
                    continue
                for statement in statements:
                    if not industry_activity_supported(article, name, subject, role, statement, buyer=buyer,
                                                       service_activity=service_activity):
                        continue
                    product = _QUOTED_PRODUCT.search(statement)
                    company = {"name": name, "role": role, "source": article["id"],
                               "product": product[1] if product else "", "quote": statement}
                    if role == "development":
                        activity = service_activity or next((activity for activity in ("operation", "development") if
                            industry_activity_supported(article, name, subject, role, statement, service_activity=activity)), "")
                        if activity:
                            company["serviceActivity"] = activity
                    seen_records.add(record_key)
                    companies.append(company)
                    break
    return companies


async def _listed_company(company: dict) -> dict | None:
    if company.get("ticker"):
        return company
    stock = await asyncio.to_thread(search_krx_stock_sync, company["name"])
    if stock and _company_key(stock["name"]) == _company_key(company["name"]):
        return {**company, "ticker": stock["ticker"]}
    return None


def _region_confirmed(company: dict, region: str) -> bool:
    source = company.get("evidence") or {}
    text = f"{source.get('title', '')} {source.get('snippet', '')}"
    country = r"(?:국내|한국|대한민국)" if region in _DOMESTIC_REGIONS else re.escape(region)
    name = re.escape(company["name"])
    organization = r"(?:의\s*)?(?:[가-힣A-Za-z ]{0,18})?(?:기업|회사|제조사|업체|스타트업)\s*"
    return bool(re.search(rf"{country}\s*{organization}{name}|{name}(?:는|은)\s*{country}\s*{organization}", text))


async def _select_candidates(candidates: list[dict], request: dict) -> list[dict]:
    region = request.get("region")
    if request["listedOnly"] or region in _DOMESTIC_REGIONS:
        matches = await asyncio.gather(*map(_listed_company, candidates))
        if request["listedOnly"]:
            candidates = [match for match in matches if match]
        else:
            candidates = [match or company for company, match in zip(candidates, matches)
                          if match or _region_confirmed(company, region)]
    elif region:
        candidates = [company for company in candidates if _region_confirmed(company, region)]
    return candidates[:min(request.get("limit") or 6, 6)]


async def _directory_rows(
    topic: str,
    diagnostics: dict,
    exclude: set[str],
    *,
    expanded_terms: tuple[str, ...] = (),
    limit: int | None = 8,
) -> list[dict]:
    primary = industry_compound_subject_pattern(topic)
    if expanded_terms:
        extra = tuple(industry_compound_subject_pattern(term) for term in expanded_terms)
        try:
            matches = await listed_product_candidates(primary, expanded_patterns=extra)
        except TypeError:
            matches = await listed_product_candidates(primary)
    else:
        matches = await listed_product_candidates(primary)
    status = "unavailable" if matches is None else (
        last_directory_status() if last_directory_status() in {"available", "stale_cache"} else "available"
    )
    diagnostics["productDirectory"] = status
    filtered = [row for row in matches or [] if _company_key(row["name"]) not in exclude]
    return filtered if limit is None else filtered[:limit]


def _registry_fact(row: dict) -> dict:
    name, ticker, products = row["name"], row["ticker"], row["products"]
    sector = row.get("sector", "")
    sector_match = row.get("field") == "sector"
    label = "상장법인 업종" if sector_match else "상장법인 주요제품"
    summary = (f"거래소 업종 분류는 ‘{sector}’이며, 주요제품에는 ‘{products}’가 기재돼 있습니다."
               if sector_match else f"한국거래소 상장법인 목록에 기재된 주요제품은 ‘{products}’입니다.")
    source = {"sourceId": f"kind-product-{ticker}", "type": "official", "publisher": "한국거래소",
              "companyName": name, "title": f"{name} · {label}", "url": DIRECTORY_URL,
              "snippet": " · ".join(filter(None, [f"{name} ({ticker})", f"업종: {sector}" if sector else "", f"주요제품: {products}"]))}
    return {"name": name, "ticker": ticker, "role": "listed_sector" if sector_match else "listed_product",
            "product": products, "evidence": source, "businessSummary": summary}


async def _official_candidates(
    articles: list[dict], identified: list[dict], request: dict,
    diagnostics: dict, exclude: set[str], directory: list[dict] | None = None,
    *, expanded_terms: tuple[str, ...] = (),
) -> tuple[list[dict], list[dict], dict[str, list[dict]]]:
    subject = industry_compound_subject_pattern(request["topic"])
    if directory is None:
        directory = await _directory_rows(request["topic"], diagnostics, exclude) if request["listedOnly"] else []
    product_facts = [_registry_fact(row) for row in directory] if request["role"] == "direct" and not request.get("explicitRole") else []
    product_fact_keys = {_company_key(item["name"]) for item in product_facts}
    directory_by_key = {_company_key(item["name"]): item for item in directory}
    if not dart_api_key():
        diagnostics["filings"] = "not_configured"
        diagnostics["officialAudit"] = [
            {
                "name": row["name"],
                "ticker": row.get("ticker", ""),
                "krxField": row.get("matchedField", ""),
                "krxProducts": str(row.get("products") or "")[:80],
                "dartStatus": "dart_not_configured",
                "matchedTerm": "",
                "verifiedRole": "",
                "keptAsRegistryFact": _company_key(row["name"]) in product_fact_keys,
            }
            for row in directory
        ]
        return product_facts, [], {}
    names: dict[str, dict] = {}
    for item in identified:
        key = _company_key(item["name"])
        if key in directory_by_key:
            row = directory_by_key[key]
            names.setdefault(row["name"], {"name": row["name"], "ticker": row["ticker"]})
        else:
            names.setdefault(item["name"], {"name": item["name"]})
    for article in articles:
        if subject.search(f"{article['title']} {article['excerpt']}"):
            for name in extract_headline_companies(article["title"]):
                key = _company_key(name)
                if key in directory_by_key:
                    row = directory_by_key[key]
                    names.setdefault(row["name"], {"name": row["name"], "ticker": row["ticker"]})
                else:
                    names.setdefault(name, {"name": name})
    for item in directory:
        names.setdefault(item["name"], {"name": item["name"], "ticker": item["ticker"]})
    for company in COMPANIES_LIST:
        if not company.get("isVirtual") and company.get("ticker") and any(
            subject.search(str(company.get(field) or "")) for field in ("description", "roleTag", "whatBusiness")
        ):
            existing = names.get(company["name"])
            if existing is None:
                names[company["name"]] = {"name": company["name"], "ticker": company["ticker"]}
            elif not existing.get("ticker"):
                existing["ticker"] = company["ticker"]
    if not names:
        diagnostics["officialAudit"] = []
        return [], [], {}
    unseen = [candidate for candidate in names.values() if _company_key(candidate["name"]) not in exclude]
    checked_candidates = unseen[:8]
    matched = await asyncio.gather(*map(_listed_company, checked_candidates))
    documents = await load_business_documents(match["ticker"] for match in matched if match)
    diagnostics["filingsRequested"] = len({match["ticker"] for match in matched if match})
    diagnostics["filingsRead"] = len(documents)
    role = request["role"]
    roles = ("manufacturing", "development", "supply", "business", "release") if role == "direct" else (role,)
    verified, related, details = [], [], {}
    official_audit: list[dict] = []
    for candidate, match in zip(checked_candidates, matched):
        if not match:
            official_audit.append({
                "name": candidate["name"],
                "ticker": candidate.get("ticker", ""),
                "krxField": "",
                "krxProducts": "",
                "dartStatus": "not_listed_in_krx",
                "matchedTerm": "",
                "verifiedRole": "",
                "keptAsRegistryFact": False,
            })
            continue
        key = _company_key(match["name"])
        row = directory_by_key.get(key)
        base_audit = {
            "name": match["name"],
            "ticker": match["ticker"],
            "krxField": (row or {}).get("matchedField", ""),
            "krxProducts": str((row or {}).get("products") or "")[:80],
            "matchedTerm": "",
            "verifiedRole": "",
            "keptAsRegistryFact": key in product_fact_keys,
        }
        if not (document := documents.get(match["ticker"])):
            official_audit.append({**base_audit, "dartStatus": "filing_missing"})
            continue
        if _company_key(document.company_name) != key:
            official_audit.append({
                **base_audit,
                "dartStatus": "company_name_mismatch",
                "filingCompanyName": document.company_name,
            })
            continue
        details[key] = company_product_details(document, request["topic"])
        matched_term = ""
        dart_status = ""
        proof = find_official_activity(
            document, request["topic"], roles, buyer=request.get("buyer", ""),
            service_activity=request.get("serviceActivity", ""),
            own_production=bool(request.get("ownProduction")),
        )
        if proof:
            matched_term = request["topic"]
            dart_status = "verified_topic"
        if not proof and role == "direct" and not request.get("explicitRole") and expanded_terms:
            for term in expanded_terms:
                if proof := find_official_activity(
                    document, term, roles, buyer=request.get("buyer", ""),
                    service_activity=request.get("serviceActivity", ""),
                    own_production=False,
                ):
                    matched_term = term
                    dart_status = "verified_expanded"
                    break
        if proof:
            verified.append(proof)
            official_audit.append({
                **base_audit,
                "dartStatus": dart_status,
                "matchedTerm": matched_term,
                "verifiedRole": str(proof.get("role") or ""),
            })
        elif role == "supply" and (contract := find_official_activity(
            document, request["topic"], ("contract",), buyer=request.get("buyer", ""),
        )):
            related.append(contract)
            official_audit.append({
                **base_audit,
                "dartStatus": "supply_contract_only",
                "matchedTerm": request["topic"],
                "verifiedRole": "contract",
            })
        else:
            official_audit.append({**base_audit, "dartStatus": "no_matching_clause"})
    diagnostics["officialAudit"] = official_audit
    return [*verified, *product_facts], related, details


async def _parent_category_corroborated_candidates(
    directory: list[dict],
    articles: list[dict],
    article_refs: dict[str, dict],
    topic: str,
    subject: re.Pattern[str],
    expanded_terms: tuple[str, ...],
    exclude: set[str],
) -> tuple[list[dict], str]:
    """Corroborate listed parent-category manufacturers via news or dual-official (KRX direct product + DART)."""
    if not directory:
        return [], ""
    t_corr = time.monotonic()
    eligible = [
        row for row in (
            *(item for item in directory if item.get("field") == "product"),
            *(item for item in directory if item.get("field") != "product"),
        )
        if _company_key(row["name"]) not in exclude
    ]
    if not eligible:
        return [], ""
    compound_subject = industry_compound_subject_pattern(topic)
    corroboration_subject = (
        re.compile(
            "(?:" + "|".join(industry_compound_subject_pattern(term).pattern for term in (topic, *expanded_terms)) + ")",
            re.I,
        )
        if expanded_terms
        else compound_subject
    )
    news_matched: list[tuple[dict, tuple[dict, str, str]]] = []
    if articles:
        for row in eligible[:16]:
            if news_hit := find_company_topic_news_evidence(articles, row["name"], corroboration_subject):
                news_matched.append((row, news_hit))
    direct_krx_rows = [
        row for row in eligible[:8]
        if row.get("field") == "product"
    ]
    if not news_matched and not direct_krx_rows:
        record_trace_step(
            stage="corroboration",
            module="backend.services.chat.industry_discovery._parent_category_corroborated_candidates",
            title="상위 품목·보도 교차 검증",
            status="warning",
            summary=f"KRX 후보 {len(eligible[:16])}곳 중 ‘{topic}’ 기사 동시 언급·직매칭 기업 0곳",
            duration_ms=int((time.monotonic() - t_corr) * 1000),
            detail={"checkedKrx": [r["name"] for r in eligible[:8]], "articleCount": len(articles)},
        )
        return [], ""
    tickers_to_load = list(dict.fromkeys([
        *(row["ticker"] for row, _ in news_matched[:8]),
        *(row["ticker"] for row in direct_krx_rows[:6]),
    ]))
    documents = (
        await load_business_documents(tickers_to_load)
        if dart_api_key() and tickers_to_load
        else {}
    )
    dart_matches: list[dict] = []
    krx_matches: list[dict] = []
    seen_keys: set[str] = set()
    for row, (article, _sentence, product) in news_matched[:8]:
        base_news = article_refs.get(article["id"])
        if not base_news:
            continue
        seen_keys.add(_company_key(row["name"]))
        news_source = {
            **base_news,
            "displayText": (
                f"보도에서 {row['name']}의 {topic} 제품 ‘{product}’가 확인됐어요."
                if product
                else f"보도에서 {row['name']}의 {topic} 관련 제품 내용이 확인됐어요."
            ),
        }
        doc = documents.get(row["ticker"])
        parent_proof = None
        if doc and _company_key(doc.company_name) == _company_key(row["name"]):
            for term in (topic, *expanded_terms):
                if proof := find_official_activity(doc, term, ("manufacturing",)):
                    parent_proof = proof
                    break
        if parent_proof:
            dart_matches.append({
                **parent_proof,
                "role": "product_corroborated",
                "product": product or parent_proof.get("product", ""),
                "detailEvidence": [news_source],
                "requiredSourceIds": [parent_proof["evidence"]["sourceId"], news_source["sourceId"]],
            })
        else:
            fact = _registry_fact(row)
            krx_matches.append({
                **fact,
                "role": "product_corroborated",
                "product": product or fact["product"],
                "detailEvidence": [news_source],
                "requiredSourceIds": [fact["evidence"]["sourceId"], news_source["sourceId"]],
            })
    # Dual-official fallback: KRX main-product directly matches topic AND DART confirms manufacturing of topic/parent term
    dual_official_matches: list[dict] = []
    if not dart_matches and not krx_matches and direct_krx_rows:
        for row in direct_krx_rows[:6]:
            key = _company_key(row["name"])
            if key in seen_keys:
                continue
            doc = documents.get(row["ticker"])
            if not doc or _company_key(doc.company_name) != key:
                continue
            parent_proof = None
            for term in (topic, *expanded_terms):
                if proof := find_official_activity(doc, term, ("manufacturing",)):
                    parent_proof = proof
                    break
            if parent_proof:
                fact = _registry_fact(row)
                dual_official_matches.append({
                    **parent_proof,
                    "role": "product_corroborated",
                    "product": parent_proof.get("product") or fact["product"],
                    "detailEvidence": [fact["evidence"]],
                    "requiredSourceIds": [parent_proof["evidence"]["sourceId"], fact["evidence"]["sourceId"]],
                })
    record_trace_step(
        stage="corroboration",
        module="backend.services.chat.industry_discovery._parent_category_corroborated_candidates",
        title="상위 품목·보도 교차 검증",
        status="ok" if (dart_matches or krx_matches or dual_official_matches) else "warning",
        summary=(
            f"보도 언급 {len(news_matched)}곳 · KRX 직매칭 {len(direct_krx_rows)}곳 → "
            f"DART 교차 {len(dart_matches)}곳, KRX 교차 {len(krx_matches)}곳, 공시·거래소 교차 {len(dual_official_matches)}곳"
        ),
        duration_ms=int((time.monotonic() - t_corr) * 1000),
        detail={
            "newsMatched": [r["name"] for r, _ in news_matched[:8]],
            "directKrx": [r["name"] for r in direct_krx_rows[:6]],
            "dartMatches": [m["name"] for m in dart_matches],
            "krxMatches": [m["name"] for m in krx_matches],
            "dualOfficialMatches": [m["name"] for m in dual_official_matches],
            "expandedTerms": list(expanded_terms),
        },
    )
    if dart_matches:
        return (
            [*dart_matches, *krx_matches],
            f"공시에서 ‘{topic}’의 개별 제조 문구는 확인하지 못했어요. 상위 품목 제조 공시와 ‘{topic}’ 관련 보도가 함께 확인된 상장사입니다.",
        )
    if krx_matches:
        return (
            krx_matches,
            f"‘{topic}’의 직접 제조 문구는 확인하지 못했어요. 거래소 주요제품과 ‘{topic}’ 관련 보도가 함께 확인된 상장사입니다.",
        )
    if dual_official_matches:
        return (
            dual_official_matches,
            f"공시에서 ‘{topic}’의 개별 제조 문구는 확인하지 못했어요. 거래소 주요제품과 상위 품목 제조 공시가 함께 확인된 상장사입니다.",
        )
    return [], ""


def _web_source(page: BusinessPage, position: int, excerpt: str) -> dict:
    digest = sha256(excerpt.encode()).hexdigest()[:10]
    return {"sourceId": f"industry-web-{position}-{digest}", "type": "web", "title": page.title,
            "publisher": page.domain, "url": page.url, "snippet": excerpt}


async def _declared_manufacturers(releases: list[dict], article_refs: dict[str, dict]) -> list[dict]:
    seeds = {(company["name"], company["product"]): company for company in releases if company.get("product")}
    chosen = list(seeds.values())[:2]
    declarations = await asyncio.gather(*(find_product_declaration(c["name"], c["product"]) for c in chosen))
    confirmed = []
    for company, declaration in zip(chosen, declarations):
        if not declaration:
            continue
        article = article_refs[company["source"]]
        detail = {**article}
        if usage := company.get("usage"):
            detail["displayText"] = f"이 모델은 {usage}에 쓰인다고 보도됐어요."
        digest = sha256(declaration.url.encode()).hexdigest()[:12]
        source = {"sourceId": f"industry-declaration-{digest}", "type": "web",
                  "title": f"{declaration.product} 제품 적합성 선언서", "publisher": company["name"],
                  "url": declaration.url, "snippet": declaration.excerpt}
        confirmed.append({
            "name": company["name"], "product": declaration.product, "role": "manufacturing",
            "usage": usage or "", "evidence": source, "detailEvidence": [detail],
            "requiredSourceIds": [source["sourceId"], detail["sourceId"]],
            "businessSummary": (
                f"제조사는 {company['name']}입니다. 제품 적합성 선언서에서 ‘{declaration.product}’의 "
                f"제조 법인명 ‘{declaration.name}’을 확인했어요."
            ),
            "releaseEvidence": article, "releaseProduct": company["product"],
        })
    return confirmed


def _web_manufacturers(matches: list[ManufacturingEvidence], usage: str) -> list[dict]:
    candidates = []
    for pos, match in enumerate(matches, 1):
        role_source = _web_source(match.role_page, pos, match.role_quote)
        use_source = _web_source(match.use_page, pos, match.use_quote)
        if usage:
            use_source["displayText"] = f"공식 제품 자료는 이 모델을 {usage}에 쓰이는 제품으로 소개해요."
        if role_source["url"] == use_source["url"]:
            role_source = {**use_source, "snippet": f"{match.role_quote}\n{match.use_quote}"}
            use_sources = []
        else:
            use_sources = [use_source]
        candidates.append({
            "name": match.name, "product": match.product, "role": "manufacturing",
            "usage": usage, "evidence": role_source, "detailEvidence": use_sources,
            "requiredSourceIds": [role_source["sourceId"], *(source["sourceId"] for source in use_sources)],
            "businessSummary": f"추가로 확인한 제조사는 {match.name}입니다. 공식 자료에서 ‘{match.product}’의 제조를 확인했어요.",
        })
    return candidates


def _company_page(company: dict, page: BusinessPage) -> bool:
    name = company["name"]
    page_title_parts = re.split(r"\s+[-–—]\s+|[|:｜]", page.title)
    company_key = _company_key(name)
    if any(company_key == _company_key(part.strip()) for part in page_title_parts):
        return True
    roman_name = re.sub(r"[^a-z0-9]", "", company_key)
    return bool(len(roman_name) >= 3 and roman_name in page.domain.split(".")[:-1])


def _web_company_detail(company: dict, topic: str, pages: list[BusinessPage]) -> dict | None:
    product = company.get("product", "")
    subject = industry_subject_pattern(topic)
    product_label = industry_subject_pattern(product) if product else None
    code = _PRODUCT_CODE.search(product)
    code_pattern = re.compile(rf"\b{re.escape(code[1])}\b", re.I) if code else None
    findings = []
    for position, page in enumerate(pages, 1):
        if not _company_page(company, page):
            continue
        for paragraph in page.paragraphs:
            for sentence in _PAGE_BREAK.split(paragraph):
                if not 28 <= len(sentence) <= 370 or not _USE_WORD.search(sentence):
                    continue
                product_match = ((product_label and product_label.search(sentence))
                                 or (code_pattern and code_pattern.search(sentence)))
                if not product_match and not subject.search(sentence):
                    continue
                # For a specifically identified model, a generic company claim is weaker.
                findings.append((int(bool(product_match)), _web_source(page, position, sentence)))
    return max(findings, key=lambda item: item[0])[1] if findings else None


def _app_site_operator(company: dict, pages: list[BusinessPage]) -> dict | None:
    site = company.get("appSite")
    if not site:
        return None
    site_domain = (urlsplit(site).hostname or "").removeprefix("www.")
    titles = {re.sub(r"[^a-z가-힣0-9]", "", part.casefold())
              for part in re.split(r"\s+[-–—]\s+|[:｜|]", company["product"])}
    for position, page in enumerate(pages, 1):
        if page.domain != site_domain:
            continue
        for paragraph in page.paragraphs:
            for clause in _PAGE_BREAK.split(paragraph):
                if not 22 <= len(clause) <= 380 or _FUTURE_RELEASE.search(clause):
                    continue
                owner = _APP_LEGAL_OPERATOR.search(clause)
                if not owner:
                    continue
                company_name = (owner["company"] or owner["company_alt"] or "").strip()
                activity = owner["activity"] or "운영"
                if not company_name:
                    continue
                service = re.sub(r"[^a-z가-힣0-9]", "", clause.casefold())
                if not any(len(title) >= 5 and title in service for title in titles):
                    continue
                source = _web_source(page, position, clause)
                source["companyName"] = company_name
                source["appActivity"] = activity
                source["coversApp"] = bool(re.search(r"앱|어플|애플리케이션|모바일\s*서비스", clause))
                scope = "이 앱을" if source["coversApp"] else "사이트에 소개된 서비스를"
                source["displayText"] = (f"앱에 연결된 사이트는 ‘{company_name}’가 "
                                         f"{scope} {activity}한다고 안내해요.")
                return source
    return None


def _web_articles(pages: list[BusinessPage], subject: re.Pattern[str]) -> tuple[list[dict], dict[str, dict]]:
    articles, sources = [], {}
    for position, page in enumerate(pages, 1):
        paragraphs = [p for p in page.paragraphs if subject.search(p) and len(p) <= 760]
        if not paragraphs:
            continue
        proof = "\n".join(paragraphs[:2])
        source = _web_source(page, position, proof)
        articles.append({"id": source["sourceId"], "title": page.title, "excerpt": proof})
        sources[source["sourceId"]] = source
    return articles, sources


def _launch_description(company: dict, topic: str) -> str:
    if company["role"] != "release" or not company.get("product"):
        return ""
    actor = re.compile(rf"^{re.escape(company['name'])}(?:은|는|이|가)\s+")
    snippet = company["evidence"].get("snippet", "").strip()
    owner = actor.match(snippet)
    if not owner:
        return ""
    statement = snippet[owner.end():]
    target = industry_subject_pattern(topic).search(statement)
    if not target:
        return ""
    feature = statement[:target.start()].strip()
    if (not 12 <= len(feature) <= 125 or not _NAMED_PRODUCT_FEATURE.search(feature)
            or _OTHER_SUBJECT.search(feature) or _FUTURE_RELEASE.search(feature)):
        return ""
    return f"보도에서는 {feature} 제품으로 소개해요."


async def _product_news_details(companies: list[dict], topic: str, now: datetime) -> dict[str, dict]:
    """Look up missing product examples for already attributed companies."""
    if not companies:
        return {}
    search_topic = " ".join(part for part in topic.split() if part not in {"관련", "관련된"})
    queries = tuple(f"{search_topic} {company['name']} 대표 제품" for company in companies[:3])
    batch = await fetch_market_news(now, queries, not_before=now - timedelta(days=365), per_query_limit=5)
    topic_key = re.sub(r"\s+", "", search_topic).casefold()
    result = {}
    for company in companies[:3]:
        name = company["name"]
        owned_product = re.compile(rf"(?<![가-힣A-Za-z0-9]){re.escape(name)}(?:\([A-Z0-9]+\))?"
                                   r"(?:이|가|의|은|는)?\s+(?:(?:주요|대표|주력)\s+(?:제품|브랜드)\s*)?"
                                   r"[‘'\"“]([^’'\"”]{2,45})[’'\"”]")
        for article in batch.articles:
            match = owned_product.search(article.excerpt)
            if not match or topic_key not in re.sub(r"\s+", "", match[1]).casefold():
                continue
            digest = sha256(article.url.encode()).hexdigest()[:10]
            result[_company_key(name)] = {
                "sourceId": f"industry-product-{digest}", "type": "news", "title": article.title,
                "publisher": article.publisher, "date": article.published.date().isoformat(),
                "url": article.url, "snippet": article.excerpt,
                "displayText": f"보도에서 {name}의 {search_topic} 제품으로 ‘{match[1]}’이 소개됐어요.",
            }
            break
    return result


def _focus(request: dict, companies: list[dict], prior: dict) -> dict:
    saved = {key: value for key, value in request.items() if key != "action"}
    recent = [_company_key(company["name"]) for company in companies]
    seen = list(dict.fromkeys([*prior.get("seen", []), *recent]))[-60:]
    return {"request": saved, "companies": companies, "seen": seen}


async def _listed_app_providers(term: str, now: datetime) -> list[dict]:
    base, _, last = term.rpartition(" ")
    task = re.compile(_APP_SEARCH_TASKS[last]) if base and last in _APP_SEARCH_TASKS else None
    core = base if task else term
    subject = industry_subject_pattern(core)
    topical_stem = industry_subject_pattern(core[:-1]) if task and len(core) >= 3 and core.endswith("법") else subject
    if task and core != term:
        exact, broad = await asyncio.gather(search_app_listings(term), search_app_listings(core))
        listings = [*exact, *broad]
    else:
        listings = await search_app_listings(term)
    candidates = {}
    for listing in listings:
        description = " ".join(listing.description.split())
        name_parts = re.split(r"\s+[-–—]\s+|:\s+", listing.name, maxsplit=1)
        first_subtitle = re.split(r"[,;.!]", name_parts[1], maxsplit=1)[0] if len(name_parts) > 1 else ""
        if not any(topical_stem.search(field) for field in (name_parts[0], first_subtitle, description[:320])):
            continue
        product = listing.name[:90]
        clauses = [" ".join(part.split()).strip(" •-–")
                   for part in re.split(r"[\r\n]+|[■●▪]|(?<=[.!?。])\s+", listing.description)]
        usable = [clause for clause in clauses if (18 <= len(clause) <= 190 and _APP_SENTENCE.search(clause)
                  and not _APP_NEGATION.search(clause) and not _APP_INSTRUCTION.search(clause))]
        features = [clause for clause in usable if subject.search(clause) and _APP_FEATURE.search(clause)
                    and (not task or task.search(clause))]
        if task and not features:
            # A catalog hit for the subject alone still needs positive evidence of the requested feature.
            features = [clause for clause in usable if 25 <= len(clause) <= 175 and task.search(clause)
                        and topical_stem.search(clause)]
            if not features:
                continue
        detail = " ".join(features[:2])[:350]
        source = {
            "type": "app_catalog", "sourceId": f"app-store-{listing.url.rsplit('/id', 1)[-1]}",
            "title": product, "publisher": "App Store", "date": now.date().isoformat(), "url": listing.url,
            "snippet": f"등록 앱 · {product}\n제공사 · {listing.provider}" + (f"\n앱 소개 · {detail}" if detail else ""),
        }
        if features:
            display = _APP_POPULARITY.sub("", features[0])
            if task and "수 있" in display:
                display = _APP_FEATURE_HEADING.sub("", display)
            source["displayText"] = display
        candidates.setdefault(_company_key(listing.provider), {
            "name": listing.provider, "role": "app_provider", "product": product,
            "evidence": source, "appSite": listing.site_url,
        })
    return list(candidates.values())


async def discover_industry_companies(question: str, request: dict, *, prior: dict | None = None) -> dict:
    if request["role"] == "direct" and request.get("relation") != "event":
        request = {**request, "topic": business_topic(request["topic"])}
    topic, role = request["topic"], request["role"]
    prior = prior or {}
    action = request.get("action")
    meta = {"mode": "rule_based", "reason": "industry_business_evidence"}
    if request["listedOnly"] and request.get("region") and request["region"] not in _DOMESTIC_REGIONS:
        return _reply(request, meta, [], prior if action == "filter" else _focus(request, [], {}), empty=(
            f"상장 여부는 국내 종목만 대조할 수 있어요. ‘{topic}’의 {request['region']} 상장 종목은 확인할 수 없어요."
        ))
    if issue := request.get("unsupported"):
        limitation = {
            "ranking": "전체 업계의 회사별 생산·판매량을 비교할 자료가 있어야 순위를 확인할 수 있어요.",
            "selection": "요청한 제외·선정 조건까지 검증할 자료가 부족해요. 제조·개발·공급 중 어떤 관계를 확인할까요?",
            "distribution": "판매·유통망은 이 검색에서 확인하기 어려워요. 제조 또는 제품 출시 기업을 살펴볼 수 있어요.",
            "beneficiary": "실제 수혜를 판단하려면 관련 사업의 매출 비중과 수주 자료가 필요해요. 관련 사업을 하는 기업부터 살펴볼 수 있어요.",
            "private_listing": "국내 종목 검색에 나오지 않았다는 이유만으로 비상장 기업이라고 확정할 수 없어요.",
            "buyer": f"{request.get('buyer')}에 공급하는 어떤 제품이나 서비스가 궁금한가요?",
        }
        focus = prior if action == "filter" else _focus(request, [], {})
        return _reply(request, meta, [], focus, empty=limitation.get(issue, "요청 조건을 확인할 자료가 부족해요."))
    if action == "reference":
        companies = prior.get("companies") or []
        names = ", ".join(company["name"] for company in companies)
        answer = f"직전 ‘{topic}’ 답변에서 조회할 기업을 확인하지 못했어요. 기업명이나 종목코드를 알려 주세요."
        if len(companies) == 1:
            answer = f"앞서 나온 기업은 {names}입니다. 이 이름과 일치하는 국내 종목을 확인해야 주가나 공시를 조회할 수 있어요."
        elif names:
            answer = f"직전 ‘{topic}’ 답변에 나온 기업은 {names}입니다. 어느 기업을 확인할까요?"
        return _reply(request, meta, [], prior, empty=answer)
    if request.get("background") and not request.get("relation"):
        return _reply(request, {**meta, "reason": "unresolved_event_scope"}, [], _focus(request, [], prior), empty=(
            f"‘{topic}’ 중 어떤 변화와 기업의 사업을 연결할지 확인하기 어려워요. 궁금한 변화를 짧게 적고 ‘관련 상장사 알려줘’라고 물어봐 주세요."
        ))
    if action in {"filter", "search"}:
        activity = request.get("serviceActivity")
        candidates = [company for company in prior.get("companies", [])
                      if (role == "direct" or company["role"] == role)
                      and (not activity or company.get("serviceActivity") == activity)
                      and (not request.get("ownProduction") or company.get("ownsProduction"))]
        if action == "filter" and role in {"manufacturing", "development", "supply", "release"}:
            unverified = [c for c in prior.get("companies", []) if c["role"] in {"listed_product", "listed_sector"}]
            if unverified:
                documents = await load_business_documents(c["ticker"] for c in unverified)
                for company in unverified:
                    doc = documents.get(company["ticker"])
                    if doc and _company_key(doc.company_name) == _company_key(company["name"]):
                        proof = find_official_activity(doc, topic, (role,), buyer=request.get("buyer", ""),
                                                       service_activity=activity or "", own_production=bool(request.get("ownProduction")))
                        if proof:
                            candidates.append(proof)
        if role == "release":
            candidates.extend({
                "name": company["name"], "role": "release", "product": company["releaseProduct"],
                "usage": company.get("usage", ""), "evidence": company["releaseEvidence"],
            } for company in prior.get("companies", []) if company.get("releaseEvidence"))
        selected = await _select_candidates(candidates, request)
        message = (f"앞서 확인한 ‘{topic}’ 기업 중 국내 상장이 확인된 곳은 없어요." if request["listedOnly"]
                   else f"앞서 확인한 ‘{topic}’ 기업 중 요청한 사업 역할이 확인된 곳은 없어요.")
        if action == "filter" or selected:
            return _reply(request, meta, selected, _focus(request, selected, prior), empty=message)
    exclude = set(prior.get("seen", [])) if action == "more" else set()
    expected_count = min(request.get("limit") or 2, 6)
    diag = DiscoveryDiagnostics()
    t_collect_start = time.monotonic()
    all_directory: list[dict] = []
    directory = None
    expanded_terms: tuple[str, ...] = ()
    can_expand_directory = (
        request["listedOnly"]
        and request.get("relation") != "event"
        and (
            (role == "direct" and not request.get("explicitRole"))
            or (role == "manufacturing" and not request.get("ownProduction"))
        )
    )
    if can_expand_directory:
        t_krx = time.monotonic()
        all_directory = await _directory_rows(topic, meta, exclude, limit=None)
        direct_krx_count = len(all_directory)
        directory = all_directory[:8]
        diag.krx_status = str(meta.get("productDirectory") or "not_checked")
        diag.krx_matched = len(all_directory)
        if role == "direct" and not request.get("explicitRole") and len(directory) >= expected_count:
            selected = [_registry_fact(row) for row in directory[:min(request.get("limit") or 6, 6)]]
            diag.collection_ms = int((time.monotonic() - t_collect_start) * 1000)
            meta["diagnostics"] = diag.to_meta()
            meta["reason"] = "verified_registry_matches"
            record_trace_step(
                stage="krx",
                module="backend.adapters.listed_products.listed_product_candidates",
                title="거래소(KRX) 주요제품 조회 (즉시 확정)",
                status="ok",
                summary=f"‘{topic}’ 1차 직매칭 {direct_krx_count}건 → 상위 {len(selected)}건 즉시 반환",
                detail={
                    "status": diag.krx_status,
                    "directMatched": direct_krx_count,
                    "selected": [f"{item['name']}({item['ticker']})" for item in selected],
                },
                duration_ms=int((time.monotonic() - t_krx) * 1000),
            )
            return _reply(request, meta, selected, _focus(request, selected, prior if action == "more" else {}))
        # Direct KRX lookup had sparse results -> apply bridge/router searchHints first before spending an LLM call
        if len(all_directory) < expected_count:
            raw_hints = tuple(str(h).strip() for h in (request.get("searchHints") or ()) if str(h).strip())
            if raw_hints:
                expanded_terms = raw_hints[:5]
                expanded_dir = await _directory_rows(topic, meta, exclude, expanded_terms=expanded_terms, limit=None)
                seen_keys = {_company_key(row["name"]) for row in all_directory}
                all_directory = [*all_directory, *(row for row in expanded_dir if _company_key(row["name"]) not in seen_keys)]
            # Zero-LLM token decomposition for multi-word hints (e.g. '결제 단말기' -> '결제', '단말기')
            if len(all_directory) < expected_count and raw_hints:
                split_hints = decompose_hint_terms(raw_hints)
                if split_hints:
                    expanded_terms = tuple(dict.fromkeys((*expanded_terms, *split_hints)))[:6]
                    expanded_dir = await _directory_rows(topic, meta, exclude, expanded_terms=split_hints, limit=None)
                    seen_keys = {_company_key(row["name"]) for row in all_directory}
                    all_directory = [*all_directory, *(row for row in expanded_dir if _company_key(row["name"]) not in seen_keys)]
            # Single-Call Budget (Plan 15): skip redundant topic_expander LLM call only when
            # AI intent_router's searchHints already secured at least expected_count KRX candidates.
            skip_redundant_expand = bool(
                request.get("inferredByLlm") and len(raw_hints) >= 2 and len(all_directory) >= expected_count
            )
            if len(all_directory) < expected_count and not skip_redundant_expand:
                dynamic_terms = await expand_topic_terms(topic)
                merged_terms = tuple(dict.fromkeys((*expanded_terms, *dynamic_terms)))[:6]
                if merged_terms != expanded_terms:
                    expanded_terms = merged_terms
                    if dynamic_terms:
                        expanded_dir = await _directory_rows(topic, meta, exclude, expanded_terms=dynamic_terms, limit=None)
                        seen_keys = {_company_key(row["name"]) for row in all_directory}
                        all_directory = [*all_directory, *(row for row in expanded_dir if _company_key(row["name"]) not in seen_keys)]
                    if len(all_directory) < expected_count and dynamic_terms:
                        split_dynamic = decompose_hint_terms(dynamic_terms)
                        if split_dynamic:
                            expanded_terms = tuple(dict.fromkeys((*expanded_terms, *split_dynamic)))[:6]
                            expanded_dir = await _directory_rows(topic, meta, exclude, expanded_terms=split_dynamic, limit=None)
                            seen_keys = {_company_key(row["name"]) for row in all_directory}
                            all_directory = [*all_directory, *(row for row in expanded_dir if _company_key(row["name"]) not in seen_keys)]
            if len(all_directory) < expected_count:
                head_terms = tuple(
                    term for term in compound_head_fallbacks(topic)
                    if term not in expanded_terms
                )
                if head_terms:
                    expanded_terms = tuple(dict.fromkeys((*expanded_terms, *head_terms)))[:6]
                    expanded_dir = await _directory_rows(topic, meta, exclude, expanded_terms=head_terms, limit=None)
                    seen_keys = {_company_key(row["name"]) for row in all_directory}
                    all_directory = [*all_directory, *(row for row in expanded_dir if _company_key(row["name"]) not in seen_keys)]
            directory = all_directory[:8]
            diag.krx_status = str(meta.get("productDirectory") or diag.krx_status)
            diag.krx_matched = len(all_directory)
        krx_status = "error" if diag.krx_status == "unavailable" else ("ok" if all_directory else "warning")
        record_trace_step(
            stage="krx",
            module="backend.adapters.listed_products.listed_product_candidates",
            title="거래소(KRX) 주요제품 조회",
            status=krx_status,
            summary=(
                f"상태={diag.krx_status}, 1차 직매칭 {direct_krx_count}건 → 확장 후 총 {len(all_directory)}건"
                + (f" (확장어: {', '.join(expanded_terms)})" if expanded_terms else "")
            ),
            detail={
                "status": diag.krx_status,
                "topic": topic,
                "directMatched": direct_krx_count,
                "expandedTerms": list(expanded_terms),
                "totalMatched": len(all_directory),
                "sampleCompanies": [f"{r['name']}({r['ticker']})" for r in all_directory[:8]],
            },
            error="krx_directory_unavailable" if diag.krx_status == "unavailable" else ("" if all_directory else "krx_zero_matches"),
            duration_ms=int((time.monotonic() - t_krx) * 1000),
        )
    known_companies = tuple(row["name"] for row in (directory or ()))
    search_topic = " ".join(term for term in topic.split() if term not in {"관련", "관련된"}) or topic
    region = request.get("region")
    qualifiers = " ".join(value for value in (region, request.get("buyer")) if value)
    now = datetime.now(KST)
    query_subject = " ".join(filter(None, (search_topic, qualifiers)))
    event = role == "direct" and request.get("relation") == "event"
    terms = ("기업 수요", "상장사 매출") if event else _SEARCH_TERMS[role]
    queries = tuple(f"{query_subject} {term}" for term in terms)
    allow_expanded_matching = bool(
        expanded_terms
        and not event
        and (role == "direct" or (role == "manufacturing" and not request.get("ownProduction")))
    )
    if role == "direct":
        queries += (f"{query_subject} 관련주 사업",)
    if allow_expanded_matching:
        hint_suffix = (
            "제조 상장사" if (role == "manufacturing" and request["listedOnly"])
            else ("상장사 사업" if request["listedOnly"] else "제조 사업")
        )
        queries += tuple(f"{term} {hint_suffix}" for term in expanded_terms[:4])
    if event:
        queries += tuple(f"{query_subject} {synonym} 기업 수요" for synonym in request.get("searchTerms", []))
    if not event and (request.get("ownProduction") or request["listedOnly"]):
        constraint = "자체 생산" if request.get("ownProduction") else _SEARCH_TERMS[role][0]
        listing = "상장사" if request["listedOnly"] else ""
        queries = (f"{query_subject} {constraint} {listing}".strip(), *queries)
    purpose_request = _PURPOSE_PRODUCT.fullmatch(search_topic) if role in {"manufacturing", "release"} else None
    if purpose_request:
        purpose = _purpose_pattern(purpose_request["purpose"].strip())
        whole_product = industry_subject_pattern(purpose_request["product"])
        wider = f"{qualifiers} {purpose_request['purpose'].strip()} {purpose_request['product']}".strip()
        queries = (*queries, f"{wider} 출시", f"{wider} 제조사")
        if action == "more":
            queries = (*queries, f"{wider} 설계 제작", f"{purpose_request['product']} {purpose_request['purpose']} 생산")
    elif action == "more" and not event:
        queries = (*queries, f"{query_subject} 대표 기업", f"{query_subject} 사업부")
    app_term = _APP_PRODUCT.sub("", search_topic).strip()
    collect_news = fetch_market_news(now, queries, not_before=now - timedelta(days=365), per_query_limit=8)
    if role in {"direct", "development"} and app_term and app_term != search_topic:
        batch, app_candidates = await asyncio.gather(collect_news, _listed_app_providers(app_term, now))
    else:
        batch, app_candidates = await collect_news, []
    diag.collection_ms = int((time.monotonic() - t_collect_start) * 1000)
    diag.queries_total = len(queries)
    diag.queries_failed = len(batch.failed_queries)
    diag.articles_fetched = len(batch.articles)
    t_verify_start = time.monotonic()
    subject = discovery_subject_pattern(request)
    expanded_subject = (
        re.compile("(?:" + "|".join(industry_compound_subject_pattern(term).pattern for term in (topic, *expanded_terms)) + ")", re.I)
        if allow_expanded_matching else subject
    )
    article_refs = {}
    articles = []
    seen = set()
    for article in batch.articles:
        if (article.url, article.excerpt) in seen:
            continue
        if not expanded_subject.search(f"{article.title} {article.excerpt}") and not any(
            term in article.title or term in article.excerpt for term in _SEARCH_TERMS[role][:2]
        ) and not (purpose_request and whole_product.search(article.title) and purpose.search(article.excerpt)):
            continue
        seen.add((article.url, article.excerpt))
        source_id = f"industry-{len(articles) + 1}"
        articles.append({"id": source_id, "title": article.title, "excerpt": article.excerpt})
        article_refs[source_id] = {
            "sourceId": source_id, "type": "news", "title": article.title, "publisher": article.publisher,
            "date": article.published.date().isoformat(), "url": article.url, "snippet": article.excerpt,
        }
        if len(articles) == 30:
            break

    corroboration_directory: list[dict] = list(directory or ())
    mentioned_names: list[str] = []
    if all_directory:
        mentioned_dir, unmentioned_dir = rank_directory_by_article_mentions(all_directory, articles)
        mentioned_names = [f"{r['name']}({r['ticker']})" for r in mentioned_dir[:10]]
        directory = [*mentioned_dir, *unmentioned_dir][:8]
        corroboration_directory = [*mentioned_dir[:16], *unmentioned_dir[:4]]
        known_companies = tuple(row["name"] for row in [*mentioned_dir[:20], *unmentioned_dir[:8]])
    news_status = (
        "error" if (diag.queries_total > 0 and diag.queries_failed == diag.queries_total)
        else ("warning" if (diag.queries_failed > 0 or not articles) else "ok")
    )
    record_trace_step(
        stage="news",
        module="backend.adapters.world_market.fetch_market_news",
        title="네이버 증권 뉴스 수집 및 KRX 교차 정렬",
        status=news_status,
        summary=(
            f"쿼리 {diag.queries_total}건(실패 {diag.queries_failed}건) → 원기사 {diag.articles_fetched}건 → "
            f"필터 통과 {len(articles)}건 · 기사 언급 KRX 상장사 {len(mentioned_names)}곳"
        ),
        detail={
            "queries": list(queries),
            "failedQueries": list(batch.failed_queries),
            "articlesFetched": diag.articles_fetched,
            "articlesKept": len(articles),
            "sampleTitles": [a["title"][:60] for a in articles[:5]],
            "mentionedKrxCompanies": mentioned_names,
        },
        error=(
            f"실패 쿼리 {diag.queries_failed}/{diag.queries_total}건" if diag.queries_failed
            else ("관련 기사 0건" if not articles else "")
        ),
        duration_ms=diag.collection_ms,
    )

    activity_subject = (
        expanded_subject
        if (
            allow_expanded_matching
            and (
                (role == "direct" and not request.get("explicitRole"))
                or (role == "manufacturing" and not request.get("ownProduction"))
            )
        )
        else subject
    )
    roster = _manufacturer_rosters(articles, activity_subject) if not event and role in {"direct", "manufacturing"} else []
    roles = allowed_discovery_roles(request)
    service_activity = request.get("serviceActivity", "")
    verified_activities = _reported_activities(articles, activity_subject, roles, buyer=request.get("buyer", ""),
                                               service_activity=service_activity, known_companies=known_companies)
    usage_releases = _usage_supported_launches(articles, purpose_request["product"], purpose) if purpose_request else []
    if role == "release":
        verified_activities.extend([*_corroborated_launch(articles, subject, known_companies=known_companies), *usage_releases])
    # Check DART and the public business pages concurrently. A name in a
    # manufacturer's roster is a search seed, not proof of its own production.
    releases = [*_corroborated_launch(articles, subject, known_companies=known_companies), *usage_releases] if role == "manufacturing" else []
    identified = [*roster, *verified_activities, *releases]
    attributed = {_company_key(company["name"]) for company in verified_activities} - exclude
    web_seeds = [f"{company['name']} ({company['product']}, {company['appSite']})" for company in app_candidates
                 if company.get("appSite")]
    seed_names = tuple(dict.fromkeys([
        *web_seeds,
        *(f"{company['name']} ({company['product']})" if company["product"] else company["name"]
          for company in identified if _company_key(company["name"]) not in exclude),
    ]))
    roster_names = {_company_key(company["name"]) for company in roster} - exclude
    covered_stock_lookup = request["listedOnly"] and role == "direct" and len(roster_names) >= expected_count
    check_web = not event and not covered_stock_lookup and (
        len(attributed) < expected_count or any(not company["product"] for company in identified)
    )
    declarations = []
    additional_manufacturers = []
    if check_web:
        # Outside domestic listings, check the exact model independently of the language model.
        release_seeds = [company for company in releases if _company_key(company["name"]) not in attributed | exclude]
        if request["listedOnly"] or region or request.get("ownProduction"):
            release_seeds = []
        verify_manufacturers = (
            action == "more" and role == "manufacturing"
            and not (request["listedOnly"] or region or request.get("ownProduction"))
        )
        skipped_names = tuple(dict.fromkeys([
            *(company["name"] for company in prior.get("companies", []) if _company_key(company["name"]) in exclude),
            *reversed(prior.get("seen", []) if action == "more" else []),
        ]))
        (official, contracts, document_details), lookup, declarations = await asyncio.gather(
            _official_candidates(articles, identified, request, meta, exclude, directory, expanded_terms=expanded_terms),
            search_business_pages(search_topic, role, seed_names, exclude=skipped_names,
                                  verify_manufacturers=verify_manufacturers),
            _declared_manufacturers(release_seeds, article_refs),
        )
        pages, additional_manufacturers = lookup.pages, lookup.manufacturers
    elif event:
        official, contracts, document_details, pages = [], [], {}, []
    else:
        official, contracts, document_details = await _official_candidates(
            articles, identified, request, meta, exclude, directory, expanded_terms=expanded_terms,
        )
        pages = []
    secondary_articles, secondary_refs = _web_articles(pages, activity_subject)
    articles.extend(secondary_articles)
    article_refs.update(secondary_refs)
    verified_activities.extend(_reported_activities(secondary_articles, activity_subject, roles, buyer=request.get("buyer", ""),
                                                      service_activity=service_activity, known_companies=known_companies))
    allow_roster = not request.get("ownProduction") and role in {"direct", "manufacturing"}
    llm_articles = _compact_articles_for_llm(articles, known_companies)
    expanded_for_llm = list(expanded_terms) if allow_expanded_matching else []
    llm_generation_request = {
        **request,
        "articles": llm_articles,
        "manufacturerNames": list(dict.fromkeys(
            company["name"] for company in roster if allow_roster
        )),
        **({"expandedTerms": expanded_for_llm} if expanded_for_llm else {}),
    }
    generation_request = {
        **request,
        "articles": articles,
        "manufacturerNames": llm_generation_request["manufacturerNames"],
        **({"expandedTerms": expanded_for_llm} if expanded_for_llm else {}),
    }
    generated = None
    open_list_has_evidence = bool(directory and role == "direct" and not request.get("limit") and action != "more")
    directory_keys = {_company_key(row["name"]) for row in all_directory}
    deterministic_verified = [
        *(c for c in official if c["role"] not in {"listed_product", "listed_sector"}),
        *declarations,
        *(roster if allow_roster else []),
        *verified_activities,
    ]
    deterministic_keys = {
        _company_key(company["name"])
        for company in deterministic_verified
        if _company_key(company["name"]) not in exclude
        and (not request.get("ownProduction") or company.get("ownsProduction"))
        and (not request["listedOnly"] or company.get("ticker") or _company_key(company["name"]) in directory_keys)
    }
    deterministic_sufficient = not event and len(deterministic_keys) >= expected_count
    if articles and not covered_stock_lookup and not open_list_has_evidence and not deterministic_sufficient:
        try:
            generated = await asyncio.wait_for(generate_response(
                question, "industry_discovery", False, {"industryDiscovery": llm_generation_request},
            ), timeout=12)
        except TimeoutError:
            generated = {"text": "", "mode": "provider_timeout"}
            record_trace_step(
                stage="llm",
                module="backend.services.chat.industry_discovery.discover_industry_companies",
                title="LLM · 기사 기반 기업 추출 (타임아웃)",
                status="error",
                summary="12초 타임아웃으로 LLM 기업 추출 중단",
                error="provider_timeout(12s)",
                duration_ms=12000,
            )
    model_candidates, findings, llm_rejected = read_industry_companies_detailed(
        (generated or {}).get("text") or "", generation_request
    ) if generated and generated.get("text") else ([], [], [])
    app_operators = {
        _company_key(company["name"]): operator
        for company in app_candidates if (operator := _app_site_operator(company, pages))
    }
    operation_candidates = [{
        "name": operator["companyName"], "role": "development", "serviceActivity": "operation",
        "product": company["product"], "evidence": operator, "detailEvidence": [company["evidence"]],
    } for company in app_candidates
        if service_activity == "operation"
        and (operator := app_operators.get(_company_key(company["name"])))
        and operator["appActivity"] == "운영" and operator["coversApp"]]
    candidates = {}
    manufacturing_matches = _web_manufacturers(
        additional_manufacturers, purpose_request["purpose"].strip() if purpose_request else "",
    )
    registry_roles = {"listed_product", "listed_sector"}
    registry_rows = [company for company in official if company["role"] in registry_roles]
    for company in [*(c for c in official if c["role"] not in registry_roles), *declarations, *manufacturing_matches,
                    *operation_candidates, *(roster if allow_roster else []), *model_candidates, *verified_activities]:
        if company["role"] == "manufacturing" and not company.get("ownsProduction"):
            quote = company.get("quote") or company.get("businessSummary") or ""
            article = next((item for item in articles if item["id"] == company.get("source")), None)
            company["ownsProduction"] = bool(quote and article and industry_activity_supported(
                article, company["name"], subject, "manufacturing", quote, own_production=True))
        key = _company_key(company["name"])
        saved = candidates.get(key)
        if saved and request.get("ownProduction") and bool(saved.get("ownsProduction")) != bool(company.get("ownsProduction")):
            if company.get("ownsProduction"):
                candidates[key] = company
            continue
        if not saved or (not saved.get("businessSummary") and saved["role"] == company["role"]
                         and company["product"] and not saved["product"]):
            candidates[key] = company
    for row in registry_rows:
        key = _company_key(row["name"])
        if key in candidates:
            candidates[key] = {**candidates[key], "ticker": row["ticker"]}
        else:
            candidates[key] = row
    pool = [{**company, "evidence": company.get("evidence") or article_refs[company["source"]]}
            for key, company in candidates.items() if key not in exclude]
    scoped_pool = [company for company in pool if company.get("ownsProduction")] if request.get("ownProduction") else pool
    shortlist = scoped_pool[:12]
    if request["listedOnly"]:
        shortlist.extend(company for company in scoped_pool[12:] if company.get("ticker"))
    selected = await _select_candidates(shortlist, request)
    partial = ""
    accept_partial = not request.get("onlyMatching")
    if not selected and accept_partial and request.get("ownProduction"):
        selected = await _select_candidates([company for company in pool[:12] if company["role"] == "manufacturing"], request)
        if selected:
            partial = f"‘{topic}’ 생산 사업이 확인된 사례입니다. 자체 생산 여부는 이번 자료에서 확인되지 않았어요."
    if not selected and accept_partial and contracts:
        selected = await _select_candidates(
            [company for company in contracts if _company_key(company["name"]) not in exclude], request,
        )
        if selected:
            partial = f"‘{topic}’ 공급계약이 공시된 사례입니다. 실제 납품 여부는 확인되지 않았어요."
    if not selected and accept_partial and app_candidates:
        selected = await _select_candidates(
            [company for company in app_candidates if _company_key(company["name"]) not in exclude], request,
        )
        if selected:
            uncertainty = "운영 법인은" if service_activity == "operation" else "직접 개발 여부는"
            partial = f"공개 앱 등록에서 확인한 제공사예요. {uncertainty} 등록정보만으로 확정하기 어려워요."
    if not selected and accept_partial and role == "manufacturing":
        releases = [
            *_reported_activities(articles, subject, ("release",), known_companies=known_companies),
            *_corroborated_launch(articles, subject, known_companies=known_companies),
            *usage_releases,
        ]
        related = [{**company, "evidence": article_refs[company["source"]]} for company in releases
                   if _company_key(company["name"]) not in exclude]
        deduped = {_company_key(company["name"]): company for company in related}
        selected = await _select_candidates(list(deduped.values())[:12], request)
        if selected:
            partial = f"‘{topic}’의 직접 제조는 확인하지 못했어요. 제품 출시가 확인된 사례입니다."
    if (
        not selected
        and accept_partial
        and role == "manufacturing"
        and not request.get("ownProduction")
        and request["listedOnly"]
        and corroboration_directory
    ):
        corroborated, corroborated_note = await _parent_category_corroborated_candidates(
            corroboration_directory, articles, article_refs, topic, subject, expanded_terms, exclude,
        )
        selected = await _select_candidates(corroborated[:12], request)
        if selected:
            partial = corroborated_note
    if selected and role == "direct" and request.get("explicitRole") and all(company["role"] == "release" for company in selected):
        partial = f"‘{topic}’의 직접 제조·개발은 확인하지 못했어요. 제품 출시가 확인된 사례입니다."
    by_provider = {_company_key(company["name"]): company["evidence"] for company in app_candidates}
    for company in selected:
        key = _company_key(company["name"])
        supplements = [*company.get("detailEvidence", []), *document_details.get(key, [])]
        if key in by_provider and company["role"] != "app_provider":
            supplements.append(by_provider[key])
        if detail := _web_company_detail(company, topic, pages):
            supplements.append(detail)
        if operator := app_operators.get(key):
            supplements.append(operator)
        detail_text = (f"이 모델은 {company['usage']}에 쓰인다고 보도됐어요."
                       if company["role"] == "release" and company.get("usage") else _launch_description(company, topic))
        if detail_text:
            company["evidence"] = {**company["evidence"], "displayText": detail_text}
        company["detailEvidence"] = [source for source in supplements if source["snippet"] != company["evidence"]["snippet"]]
    needing_products = [company for company in selected if request["listedOnly"] and company.get("ticker")
                        and company["role"] == "manufacturing" and not company["product"] and not company.get("businessSummary")
                        and not any(source.get("displayText") for source in company["detailEvidence"])]
    by_company = await _product_news_details(needing_products, topic, now)
    for company in needing_products:
        if detail := by_company.get(_company_key(company["name"])):
            company["detailEvidence"].append(detail)
    used_model = any(company.get("source") == candidate["source"] and company["name"] == candidate["name"]
                     for company in selected for candidate in model_candidates)
    if generated:
        meta.update({key: generated[key] for key in ("provider", "model", "fallbackFrom", "fallbackReason", "status")
                     if key in generated})
        if used_model:
            meta["mode"] = generated["mode"]
        elif not generated.get("text"):
            meta["providerMode"] = generated["mode"]
        if findings or generated.get("validationErrors"):
            meta["validationErrors"] = findings or generated["validationErrors"]

    diag.krx_status = str(meta.get("productDirectory") or diag.krx_status)
    diag.filings_requested = int(meta.get("filingsRequested") or 0)
    diag.filings_read = int(meta.get("filingsRead") or 0)
    diag.extracted_count = len(pool)
    if request.get("ownProduction") and pool and not scoped_pool:
        diag.rejected_by_own_production = len(pool)
    if request["listedOnly"] and scoped_pool and not selected:
        diag.rejected_by_listing = len(scoped_pool)
    if not pool and (articles or findings):
        diag.rejected_by_role = len(findings) or len(articles)
    diag.verify_ms = int((time.monotonic() - t_verify_start) * 1000)
    meta["diagnostics"] = diag.to_meta()

    filter_status = "ok" if selected else "warning"
    selected_by_key = {_company_key(c["name"]): c for c in selected}
    pool_by_key = {_company_key(c["name"]): c for c in pool}
    scoped_keys = {_company_key(c["name"]) for c in scoped_pool}
    official_audit = list(meta.get("officialAudit") or [])
    candidate_audit: list[dict] = []
    audited_keys: set[str] = set()
    for item in official_audit:
        key = _company_key(item["name"])
        audited_keys.add(key)
        if key in selected_by_key:
            outcome = "selected"
            final_role = str(selected_by_key[key].get("role") or "")
        elif key in exclude:
            outcome = "dropped_already_seen"
            final_role = ""
        elif key in pool_by_key and request.get("ownProduction") and not pool_by_key[key].get("ownsProduction"):
            outcome = "dropped_own_production"
            final_role = str(pool_by_key[key].get("role") or "")
        elif key in scoped_keys and request["listedOnly"]:
            outcome = "dropped_not_listed_or_limit"
            final_role = str(pool_by_key[key].get("role") or "")
        elif item.get("dartStatus"):
            outcome = f"dropped_{item['dartStatus']}"
            final_role = str(item.get("verifiedRole") or "")
        else:
            outcome = "dropped_no_verified_evidence"
            final_role = ""
        candidate_audit.append({**item, "finalOutcome": outcome, "finalRole": final_role})
    for company in pool:
        key = _company_key(company["name"])
        if key in audited_keys:
            continue
        audited_keys.add(key)
        if key in selected_by_key:
            outcome = "selected"
        elif request.get("ownProduction") and not company.get("ownsProduction"):
            outcome = "dropped_own_production"
        elif key in scoped_keys and request["listedOnly"]:
            outcome = "dropped_not_listed_or_limit"
        else:
            outcome = "dropped_shortlist_or_filter"
        candidate_audit.append({
            "name": company["name"],
            "ticker": str(company.get("ticker") or ""),
            "krxField": "",
            "krxProducts": str(company.get("product") or "")[:80],
            "dartStatus": "not_checked",
            "matchedTerm": "",
            "verifiedRole": str(company.get("role") or ""),
            "keptAsRegistryFact": company.get("role") in registry_roles,
            "finalOutcome": outcome,
            "finalRole": str(selected_by_key[key].get("role") or "") if key in selected_by_key else str(company.get("role") or ""),
        })

    drop_reasons = []
    if diag.filings_requested > diag.filings_read:
        drop_reasons.append(f"공시 미확보({diag.filings_read}/{diag.filings_requested})")
    no_clause_count = sum(1 for item in official_audit if item.get("dartStatus") == "no_matching_clause")
    if no_clause_count and not selected:
        drop_reasons.append(f"공시 문장 역할·품목 미일치 {no_clause_count}건")
    if diag.rejected_by_own_production:
        drop_reasons.append(f"자체생산 미확인 {diag.rejected_by_own_production}건")
    if diag.rejected_by_listing:
        drop_reasons.append(f"국내상장 미일치 {diag.rejected_by_listing}건")
    if llm_rejected and not selected:
        drop_reasons.append(f"LLM 추출 검증 탈락 {len(llm_rejected)}건")
    if diag.rejected_by_role:
        drop_reasons.append(f"요청역할({role}) 근거 미달 {diag.rejected_by_role}건")
    record_trace_step(
        stage="filter",
        module="backend.services.chat.industry_discovery.discover_industry_companies",
        title="근거 검증 및 최종 후보 필터링",
        status=filter_status,
        summary=(
            f"공시 직접 {len([c for c in official if c['role'] not in registry_roles])}건 · "
            f"기사 추출 {len(verified_activities)}건 · LLM 추출 {len(model_candidates)}건 → "
            f"최종 선정 {len(selected)}곳"
            + (f" ({', '.join(c['name'] for c in selected)})" if selected else "")
        ),
        detail={
            "request": {
                "topic": topic,
                "role": role,
                "listedOnly": bool(request.get("listedOnly")),
                "ownProduction": bool(request.get("ownProduction")),
                "explicitRole": bool(request.get("explicitRole")),
                "searchHints": list(request.get("searchHints") or ()),
                "expandedTerms": list(expanded_terms),
            },
            "officialDirectCount": len([c for c in official if c["role"] not in registry_roles]),
            "registryFactsCount": len(registry_rows),
            "reportedActivitiesCount": len(verified_activities),
            "llmExtractedCount": len(model_candidates),
            "llmValidationFindings": list(findings),
            "llmRejectedCandidates": llm_rejected[:10],
            "candidateAudit": candidate_audit[:12],
            "poolCount": len(pool),
            "selected": [f"{c['name']}({c.get('ticker') or '비상장'}, {c['role']})" for c in selected],
            "partialNote": partial,
            "diagnostics": diag.to_meta(),
        },
        error=" / ".join(drop_reasons) if not selected else "",
        duration_ms=diag.verify_ms,
    )

    alt_axes = [axis for axis in (request.get("altAxes") or ()) if isinstance(axis, dict) and axis.get("topic")]
    if not selected:
        answer, empty_suggestions = format_empty_discovery(request, diag, action=action, event=event)
        focus = prior if action == "more" else _focus(request, [], {})
        reply = _reply(request, meta, [], focus, empty=answer)
        combined_suggestions = list(empty_suggestions or [])
        for idx, axis in enumerate(alt_axes, 1):
            if axis.get("label") and axis.get("effectiveMessage"):
                combined_suggestions.append({
                    "id": f"alt-axis-{idx}",
                    "label": str(axis["label"]),
                    "text": str(axis["effectiveMessage"]),
                    "intent": "general",
                })
        if combined_suggestions and not reply.get("industrySuggestions"):
            reply["industrySuggestions"] = combined_suggestions
        if alt_axes:
            reply["pendingAxisChoices"] = alt_axes
        return reply

    reply = _reply(request, meta, selected, _focus(request, selected, prior if action == "more" else {}), partial=partial)
    if alt_axes:
        reply["pendingAxisChoices"] = alt_axes
    return reply
