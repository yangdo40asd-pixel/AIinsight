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
from backend.core.time import KST
from backend.core.execution_trace import record_trace_step
from backend.llm.generation import generate_response
from backend.llm.turn_output import allowed_discovery_roles, discovery_subject_pattern, industry_activity_supported, industry_subject_pattern, read_industry_companies_detailed
from backend.services.chat.article_actor_extractor import (
    extract_article_actors,
    extract_corroborated_launches,
    find_company_topic_news_evidence,
    rank_directory_by_article_mentions,
)
from backend.services.chat.discovery_diagnostics import DiscoveryDiagnostics, format_empty_discovery
from backend.services.chat.industry_answer import build_industry_reply as _reply
from backend.services.chat.question_scope import business_topic
from backend.services.chat.topic_expander import (
    clean_search_terms, compound_search_terms, decompose_hint_terms, expand_topic_terms,
)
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


def _compact_articles_for_llm(articles: list[dict], subject: re.Pattern[str]) -> list[dict]:
    """Send a bounded sample while keeping original sources for final validation."""
    ranked = sorted(articles, key=lambda row: not subject.search(f"{row['title']} {row['excerpt']}"))
    compacted = []
    for article in ranked[:10]:
        text = article["excerpt"]
        match = subject.search(text)
        start = max(0, match.start() - 85) if match and match.start() > 200 else 0
        compacted.append({"id": article["id"], "title": article["title"][:160], "excerpt": text[start:start + 220]})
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


async def _select_candidates(
    candidates: list[dict], request: dict, audit: dict[str, str] | None = None,
) -> list[dict]:
    region = request.get("region")
    if request["listedOnly"] or region in _DOMESTIC_REGIONS:
        matches = await asyncio.gather(*map(_listed_company, candidates))
        kept = []
        for company, match in zip(candidates, matches):
            if match or (not request["listedOnly"] and _region_confirmed(company, region)):
                kept.append(match or company)
            elif audit is not None:
                audit[_company_key(company["name"])] = "dropped_listing_unverified" if request["listedOnly"] else "dropped_region_unverified"
        candidates = kept
    elif region:
        kept = [company for company in candidates if _region_confirmed(company, region)]
        if audit is not None:
            for company in candidates:
                if company not in kept:
                    audit[_company_key(company["name"])] = "dropped_region_unverified"
        candidates = kept
    limit = min(request.get("limit") or 6, 6)
    if audit is not None:
        for company in candidates[limit:]:
            audit[_company_key(company["name"])] = "dropped_result_limit"
    return candidates[:limit]


def _expanded_product_pattern(term: str) -> re.Pattern[str]:
    # Directory fields contain compact product compounds. Only candidate recall
    # and cross-source product context use this wider compound match.
    subject = industry_subject_pattern(term)
    if not re.fullmatch(r"[가-힣]{2,}", term):
        return subject
    compound = rf"(?<![가-힣A-Za-z0-9])[가-힣]{{1,4}}{re.escape(term)}(?![가-힣A-Za-z0-9])"
    return re.compile(rf"{subject.pattern}|{compound}", re.I)


async def _directory_rows(
    topic: str,
    diagnostics: dict,
    exclude: set[str],
    *,
    expanded_terms: tuple[str, ...] = (),
    limit: int | None = 8,
) -> list[dict]:
    primary = industry_subject_pattern(topic)
    if expanded_terms:
        extra = tuple(_expanded_product_pattern(term) for term in expanded_terms)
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
    return [row for row in matches or [] if _company_key(row["name"]) not in exclude][:limit]


def _merge_directory_matches(existing: list[dict], additional: list[dict]) -> list[dict]:
    matches = {}
    for row in sorted((*existing, *additional), key=lambda item: item.get("matchPriority", 99)):
        matches.setdefault(_company_key(row["name"]), row)
    return list(matches.values())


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
    subject = industry_subject_pattern(request["topic"])
    if directory is None:
        directory = await _directory_rows(request["topic"], diagnostics, exclude) if request["listedOnly"] else []
    product_facts = (
        [_registry_fact(row) for row in directory if not row.get("searchOnly")]
        if request["role"] == "direct" and not request.get("explicitRole") else []
    )
    audit = {
        _company_key(row["name"]): {
            "name": row["name"], "ticker": row["ticker"], "krxField": row.get("field"),
            "krxProducts": row.get("products"), "dartStatus": "not_checked",
        }
        for row in directory
    }
    diagnostics["officialAudit"] = audit
    if not dart_api_key():
        for item in audit.values():
            item["dartStatus"] = "dart_not_configured"
        diagnostics["filings"] = "not_configured"
        record_trace_step(stage="dart", module=__name__ + "._official_candidates", title="OpenDART 사업보고서 조회",
                          status="skipped", summary="OpenDART 사용 설정 없음")
        return product_facts, [], {}
    names = {item["name"]: {"name": item["name"], "ticker": item["ticker"]} for item in directory}
    for item in identified:
        names.setdefault(item["name"], {"name": item["name"]})
    for company in COMPANIES_LIST:
        if not company.get("isVirtual") and company.get("ticker") and any(
            subject.search(str(company.get(field) or "")) for field in ("description", "roleTag", "whatBusiness")
        ):
            names[company["name"]] = {"name": company["name"], "ticker": company["ticker"]}
    for article in articles:
        if subject.search(f"{article['title']} {article['excerpt']}"):
            relevant_excerpt = " ".join(part for part in re.split(r"(?<=[.!?])\s+|[…]+", article["excerpt"])
                                        if subject.search(part))
            for name in extract_article_actors({**article, "excerpt": relevant_excerpt}):
                names.setdefault(name, {"name": name})
    if not names:
        return [], [], {}
    unseen = [candidate for candidate in names.values() if _company_key(candidate["name"]) not in exclude]
    matched = await asyncio.gather(*map(_listed_company, unseen[:8]))
    documents = await load_business_documents(match["ticker"] for match in matched if match)
    diagnostics["filingsRequested"] = len({match["ticker"] for match in matched if match})
    diagnostics["filingsRead"] = len(documents)
    role = request["role"]
    roles = tuple(value for value in allowed_discovery_roles(request) if value != "exposure")
    verified, related, details = [], [], {}
    allow_related = (role == "direct" and request.get("inferredByLlm")
                     and not any(request.get(key) for key in ("explicitRole", "buyer", "ownProduction", "onlyMatching")))
    for seed in unseen:
        audit.setdefault(_company_key(seed["name"]), {"name": seed["name"], "dartStatus": "not_checked"})
    for seed, match in zip(unseen, matched):
        key = _company_key(seed["name"])
        item = audit[key]
        if not match:
            item["dartStatus"] = "listing_unverified"
            continue
        item["ticker"] = match["ticker"]
        document = documents.get(match["ticker"])
        if not document:
            item["dartStatus"] = "filing_missing"
            continue
        if _company_key(document.company_name) != key:
            item["dartStatus"] = "company_name_mismatch"
            continue
        details[key] = company_product_details(document, request["topic"])
        proof = find_official_activity(
            document, request["topic"], roles, buyer=request.get("buyer", ""),
            service_activity=request.get("serviceActivity", ""), own_production=bool(request.get("ownProduction")),
        )
        matched_term = request["topic"]
        if not proof and allow_related:
            for term in expanded_terms:
                if proof := find_official_activity(document, term, roles):
                    matched_term = term
                    proof["matchedTerm"] = term
                    break
        if proof:
            item.update(dartStatus="matched_topic" if matched_term == request["topic"] else "matched_expanded_term",
                        matchedTerm=matched_term, verifiedRole=proof["role"])
            verified.append(proof)
        elif role == "supply" and (contract := find_official_activity(
            document, request["topic"], ("contract",), buyer=request.get("buyer", ""),
        )):
            item.update(dartStatus="supply_contract_only", matchedTerm=request["topic"])
            related.append(contract)
        else:
            item["dartStatus"] = "no_matching_clause"
    return [*verified, *product_facts], related, details


async def _parent_category_corroborated_candidates(
    directory: list[dict],
    articles: list[dict],
    article_refs: dict[str, dict],
    topic: str,
    subject: re.Pattern[str],
    expanded_terms: tuple[str, ...],
    exclude: set[str],
) -> list[dict]:
    """Return limited product associations when product and company agree across sources."""
    paired = []
    alias_manufacturers: dict[str, dict] = {}
    article_by_id = {article["id"]: article for article in articles}
    known_companies = tuple(row["name"] for row in directory)
    for row in directory:
        company_key = _company_key(row["name"])
        if row.get("field") != "product" or company_key in exclude:
            continue
        news_hit = find_company_topic_news_evidence(articles, row["name"], subject)
        matched_term = topic
        if not news_hit:
            for term in expanded_terms:
                if not _expanded_product_pattern(term).search(row["products"]):
                    continue
                alias_subject = industry_subject_pattern(term)
                news_hit = find_company_topic_news_evidence(articles, row["name"], alias_subject)
                if not news_hit:
                    if term not in alias_manufacturers:
                        makers = _reported_activities(
                            articles, alias_subject, ("manufacturing",), known_companies=known_companies,
                        )
                        alias_manufacturers[term] = {_company_key(maker["name"]): maker for maker in makers}
                    if maker := alias_manufacturers[term].get(company_key):
                        news_hit = article_by_id[maker["source"]], maker["quote"], maker["product"]
                if news_hit:
                    matched_term = term
                    break
        if news_hit:
            paired.append((row, news_hit, matched_term))
    documents = await load_business_documents(row["ticker"] for row, _, _ in paired) if paired and dart_api_key() else {}
    candidates = []
    for row, (article, sentence, product), matched_term in paired:
        base_news = article_refs.get(article["id"])
        if not base_news:
            continue
        digest = sha256(sentence.encode()).hexdigest()[:10]
        news_source = {
            **base_news,
            "sourceId": f"{base_news['sourceId']}-{digest}",
            "snippet": sentence,
            "displayText": (
                f"보도에서 {row['name']}와 ‘{matched_term}’ 제품 ‘{product}’의 관계를 확인했어요."
                if product
                else f"보도에서 {row['name']}의 ‘{matched_term}’ 관련 제품 내용이 확인됐어요."
            ),
        }
        doc = documents.get(row["ticker"])
        parent_proof = None
        if doc and _company_key(doc.company_name) == _company_key(row["name"]):
            proof_terms = expanded_terms if matched_term == topic else (matched_term,)
            for term in proof_terms:
                if _expanded_product_pattern(term).search(row["products"]) and (
                    proof := find_official_activity(doc, term, ("manufacturing",))
                ):
                    parent_proof = proof["evidence"], f"공시에서 ‘{term}’의 제조를 확인했어요."
                    break
        fact = _registry_fact(row)
        primary, summary = parent_proof or (fact["evidence"], fact["businessSummary"])
        candidates.append({
            "name": row["name"], "ticker": row["ticker"], "role": "product_context", "product": product,
            "evidence": primary, "businessSummary": summary, "detailEvidence": [news_source],
            "requiredSourceIds": [primary["sourceId"], news_source["sourceId"]],
        })
    return candidates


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
    saved = {key: value for key, value in request.items() if key not in {"action", "altAxes", "acceptedAxis"}}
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
    accepted_axis = bool(request.get("acceptedAxis"))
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
    directory = None
    all_directory = []
    event = role == "direct" and request.get("relation") == "event"
    broad_listing = request["listedOnly"] and role == "direct" and not request.get("explicitRole") and not event
    listed_manufacturing = request["listedOnly"] and role == "manufacturing" and not request.get("ownProduction")
    hints = () if request.get("ownProduction") else clean_search_terms(request.get("searchHints"), topic)
    evidence_terms = hints
    expanded_terms = tuple(dict.fromkeys((*hints, *(compound_search_terms(topic) if listed_manufacturing else ()))))
    if broad_listing or listed_manufacturing:
        t_krx_start = time.monotonic()
        all_directory = await _directory_rows(topic, meta, exclude, limit=None)
        directory = all_directory[:8]
        diag.krx_status = str(meta.get("productDirectory") or "not_checked")
        diag.krx_matched = len(all_directory)
        record_trace_step(stage="krx", module="backend.adapters.listed_products.listed_product_candidates",
                          title="거래소 주요제품과 업종 조회",
                          status="error" if diag.krx_status == "unavailable" else "ok",
                          summary=f"원래 검색어와 일치한 후보 {len(all_directory)}곳",
                          detail={"registryStatus": diag.krx_status},
                          duration_ms=int((time.monotonic() - t_krx_start) * 1000))
        if broad_listing and len(directory) >= expected_count:
            selected = [_registry_fact(row) for row in directory[:min(request.get("limit") or 6, 6)]]
            diag.collection_ms = int((time.monotonic() - t_collect_start) * 1000)
            meta["diagnostics"] = diag.to_meta()
            meta["reason"] = "verified_registry_matches"
            selected_keys = {_company_key(company["name"]) for company in selected}
            record_trace_step(stage="filter", module=__name__ + ".discover_industry_companies",
                              title="최종 기업 근거 검증", summary=f"선정 기업 {len(selected)}곳",
                              detail={"candidateAudit": [
                                  {"name": row["name"], "ticker": row["ticker"], "krxField": row.get("field"),
                                   "dartStatus": "not_checked", "matchedTerm": topic,
                                   "finalOutcome": ("selected" if _company_key(row["name"]) in selected_keys else "dropped_result_limit")}
                                  for row in directory
                              ], "llmRejectedCandidates": []})
            return _reply(request, meta, selected, _focus(request, selected, prior if action == "more" else {}))
        direct_by_key = {_company_key(row["name"]): row for row in all_directory}
        if len(all_directory) < expected_count:
            if expanded_terms:
                all_directory = await _directory_rows(topic, meta, exclude, expanded_terms=expanded_terms, limit=None)
            split_hints = decompose_hint_terms(hints, topic) if len(all_directory) < expected_count else ()
            if split_hints:
                expanded_terms = tuple(dict.fromkeys((*expanded_terms, *split_hints)))
                extra_rows = await _directory_rows(topic, meta, exclude, expanded_terms=expanded_terms, limit=None)
                all_directory = _merge_directory_matches(all_directory, extra_rows)
            if len(all_directory) < expected_count:
                if accepted_axis:
                    record_trace_step(stage="topic", module=__name__ + ".discover_industry_companies",
                                      title="검색어 확장", status="skipped", summary="저장된 후속 검색어 재사용",
                                      detail={"hintCount": len(hints), "acceptedAxis": accepted_axis})
                else:
                    dynamic_terms = await expand_topic_terms(topic)
                    evidence_terms = tuple(dict.fromkeys((*hints, *dynamic_terms)))[:6]
                    new_terms = (*dynamic_terms, *decompose_hint_terms(dynamic_terms, topic))
                    merged_terms = tuple(dict.fromkeys((*evidence_terms, *expanded_terms, *new_terms)))[:10]
                    if merged_terms != expanded_terms:
                        expanded_terms = merged_terms
                        revised = await _directory_rows(topic, meta, exclude, expanded_terms=expanded_terms, limit=None)
                        all_directory = _merge_directory_matches(all_directory, revised)
            elif request.get("inferredByLlm") and len(hints) >= 2:
                record_trace_step(stage="topic", module=__name__ + ".discover_industry_companies",
                                  title="검색어 확장", status="skipped", summary="저장된 검색어 재사용",
                                  detail={"hintCount": len(hints), "krxCandidateCount": len(all_directory)})
            # Expanded terms nominate companies for review and cannot establish the original activity.
            all_directory = [direct_by_key.get(_company_key(row["name"]), {**row, "searchOnly": True})
                             for row in all_directory]
            directory = all_directory[:8]
            diag.krx_status = str(meta.get("productDirectory") or diag.krx_status)
            diag.krx_matched = len(all_directory)
            if expanded_terms:
                record_trace_step(stage="krx_expanded", module=__name__ + "._directory_rows", title="확장어로 후보 확인",
                                  status="warning" if not directory else "ok", summary=f"전체 후보 {len(all_directory)}곳",
                                  detail={"expandedTermCount": len(expanded_terms), "registryStatus": diag.krx_status})
    search_topic = " ".join(term for term in topic.split() if term not in {"관련", "관련된"}) or topic
    region = request.get("region")
    qualifiers = " ".join(value for value in (region, request.get("buyer")) if value)
    now = datetime.now(KST)
    query_subject = " ".join(filter(None, (search_topic, qualifiers)))
    terms = ("기업 수요", "상장사 매출") if event else _SEARCH_TERMS[role]
    queries = tuple(f"{query_subject} {term}" for term in terms)
    if role == "direct":
        queries += (f"{query_subject} 관련주 사업",)
    article_terms: tuple[str, ...] = ()
    if not event and expanded_terms:
        listing_filter = "상장사" if request["listedOnly"] else "기업"
        article_terms = tuple(dict.fromkeys((*evidence_terms, *expanded_terms)))[:2]
        queries += tuple(f"{term} {listing_filter} {terms[0]}" for term in article_terms)
        if role == "manufacturing":
            queries = (f"{search_topic} 제조원", *queries)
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
    t_news_start = time.monotonic()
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
        re.compile("(?:" + "|".join(industry_subject_pattern(term).pattern for term in (topic, *expanded_terms)) + ")", re.I)
        if expanded_terms and not event and (role == "direct" or listed_manufacturing) else subject
    )
    article_refs = {}
    articles = []
    seen = set()
    ranked_articles = batch.articles
    if role == "manufacturing":
        ranked_articles = sorted(ranked_articles, key=lambda article: not subject.search(f"{article.title} {article.excerpt}"))
    for article in ranked_articles:
        if (article.url, article.excerpt) in seen:
            continue
        if not expanded_subject.search(f"{article.title} {article.excerpt}") and not any(
            term in article.title or term in article.excerpt for term in _SEARCH_TERMS[role][:2]
        ) and not (purpose_request and whole_product.search(article.title) and purpose.search(article.excerpt)):
            continue
        seen.add((article.url, article.excerpt))
        source_id = f"industry-{len(articles) + 1}"
        articles.append({"id": source_id, "title": article.title, "excerpt": article.excerpt, "url": article.url})
        article_refs[source_id] = {
            "sourceId": source_id, "type": "news", "title": article.title, "publisher": article.publisher,
            "date": article.published.date().isoformat(), "url": article.url, "snippet": article.excerpt,
        }
        if len(articles) == 30:
            break

    if all_directory:
        all_directory = rank_directory_by_article_mentions(all_directory, articles, subject)
        directory = all_directory[:8]
    record_trace_step(stage="news", module="backend.adapters.world_market.fetch_market_news", title="뉴스 수집과 후보 정렬",
                      status="error" if diag.queries_failed == diag.queries_total else
                      ("warning" if diag.queries_failed or not articles else "ok"),
                      summary=f"뉴스 {diag.articles_fetched}건 중 {len(articles)}건 검토",
                      detail={"requestedQueries": diag.queries_total, "failedQueries": diag.queries_failed,
                              "rankedTickers": [row["ticker"] for row in directory or []]},
                      duration_ms=int((time.monotonic() - t_news_start) * 1000))
    known_companies = tuple(row["name"] for row in (all_directory[:20] or directory or ()))
    roster = _manufacturer_rosters(articles, subject) if not event and role in {"direct", "manufacturing"} else []
    roles = allowed_discovery_roles(request)
    service_activity = request.get("serviceActivity", "")
    verified_activities = _reported_activities(articles, subject, roles, buyer=request.get("buyer", ""),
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
        *(known_companies if listed_manufacturing or hints else ()),
    ]))
    roster_names = {_company_key(company["name"]) for company in roster} - exclude
    covered_stock_lookup = request["listedOnly"] and role == "direct" and len(roster_names) >= expected_count
    check_web = not accepted_axis and not event and not covered_stock_lookup and (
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
            _official_candidates(articles, identified, request, meta, exclude, directory, expanded_terms=evidence_terms),
            search_business_pages(search_topic, role, seed_names, exclude=skipped_names,
                                  verify_manufacturers=verify_manufacturers),
            _declared_manufacturers(release_seeds, article_refs),
        )
        pages, additional_manufacturers = lookup.pages, lookup.manufacturers
    elif event:
        official, contracts, document_details, pages = [], [], {}, []
    else:
        official, contracts, document_details = await _official_candidates(articles, identified, request, meta, exclude, directory, expanded_terms=evidence_terms)
        pages = []
    secondary_articles, secondary_refs = _web_articles(pages, subject)
    articles.extend(secondary_articles)
    article_refs.update(secondary_refs)
    verified_activities.extend(_reported_activities(secondary_articles, subject, roles, buyer=request.get("buyer", ""),
                                                      service_activity=service_activity, known_companies=known_companies))
    allow_roster = not request.get("ownProduction") and role in {"direct", "manufacturing"}
    generation_request = {**request, "articles": articles, "expandedTerms": list(evidence_terms),
                          "manufacturerNames": list(dict.fromkeys(
        company["name"] for company in roster if allow_roster
    ))}
    generated = None
    open_list_has_evidence = (
        role == "direct" and not request.get("limit") and action != "more"
        and any(not row.get("searchOnly") for row in directory or [])
    )
    listed_keys = {_company_key(row["name"]) for row in all_directory}
    verified_keys = {
        _company_key(company["name"])
        for company in (*official, *verified_activities, *declarations)
        if company["role"] == "manufacturing" and _company_key(company["name"]) not in exclude
        and (company.get("ticker") or _company_key(company["name"]) in listed_keys)
    }
    enough_verified_manufacturers = listed_manufacturing and len(verified_keys) >= expected_count
    if articles and not (accepted_axis or covered_stock_lookup or open_list_has_evidence or enough_verified_manufacturers):
        compacted = _compact_articles_for_llm(articles, subject)
        record_trace_step(stage="llm_input", module=__name__ + "._compact_articles_for_llm", title="기업 추출용 뉴스 입력",
                          summary=f"뉴스 {len(articles)}건 중 {len(compacted)}건 전달",
                          detail={"originalExcerptCharacters": sum(len(row["excerpt"]) for row in articles),
                                  "excerptCharactersSent": sum(len(row["excerpt"]) for row in compacted)})
        generated = await generate_response(
            question, "industry_discovery", False, {"industryDiscovery": {**generation_request, "articles": compacted}},
        )
    elif articles:
        record_trace_step(stage="llm", module=__name__ + ".discover_industry_companies", title="기사 기반 기업 추출",
                          status="skipped", summary="확보한 근거로 처리")
    model_candidates, findings, rejected = read_industry_companies_detailed(
        (generated or {}).get("text") or "", generation_request
    ) if generated and generated.get("text") else ([], [], [])
    llm_rejected = [*(generated or {}).get("industryRejections", ()), *rejected]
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
    expanded_business = [company for company in (*official, *model_candidates) if company.get("matchedTerm")]
    for company in [*(c for c in official if c["role"] not in registry_roles and not c.get("matchedTerm")),
                    *declarations, *manufacturing_matches, *operation_candidates, *(roster if allow_roster else []),
                    *(c for c in model_candidates if not c.get("matchedTerm")), *verified_activities]:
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
    selection_audit: dict[str, str] = {}
    selected = await _select_candidates(shortlist, request, selection_audit)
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
        and all_directory
    ):
        t_corroborate = time.monotonic()
        corroborated = await _parent_category_corroborated_candidates(
            all_directory[:20], articles, article_refs, topic, subject, evidence_terms, exclude,
        )
        selected = await _select_candidates(corroborated[:12], request)
        record_trace_step(stage="corroboration", module=__name__ + "._parent_category_corroborated_candidates",
                          title="공식 품목과 제품 보도 대조", status="ok" if selected else "warning",
                          summary=f"제품 연관 확인 {len(selected)}곳", detail={"checkedCandidates": min(len(all_directory), 20)},
                          duration_ms=int((time.monotonic() - t_corroborate) * 1000))
        if selected:
            partial = (f"‘{topic}’의 제조 여부는 확인하지 못했어요. "
                       "공식 자료의 품목 정보와 제품 관련 보도를 함께 확인한 기업입니다.")
    if (not selected and accept_partial and expanded_business and (
        (role == "direct" and request.get("inferredByLlm"))
        or (role == "manufacturing" and not request.get("ownProduction"))
    )):
        shortlist_by_name = {}
        for company in expanded_business:
            if _company_key(company["name"]) in exclude:
                continue
            term = company["matchedTerm"]
            source = company.get("evidence") or article_refs[company["source"]]
            proof_text = source.get("displayText") or company.get("businessSummary") or company.get("quote") or ""
            candidate = {**company, "role": "product_context", "product": company.get("product") or term,
                         "businessSummary": proof_text,
                         "evidence": {**source, "displayText": f"‘{term}’ 사업을 확인한 자료입니다."}}
            shortlist_by_name.setdefault(_company_key(company["name"]), candidate)
        selected = await _select_candidates(list(shortlist_by_name.values()), request, selection_audit)
        if selected:
            if role == "manufacturing":
                partial = f"‘{topic}’의 제조 여부는 확인하지 못했어요. 자료에서 확인한 유사 품목의 사업 사례를 함께 정리했어요."
            else:
                partial = ("검색 범위를 넓혀 확인한 관련 제품·서비스 사례예요. "
                           "각 기업의 설명에는 자료로 확인한 사업 범위를 적었어요.")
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
    audit = meta.pop("officialAudit", {})
    for row in all_directory:
        audit.setdefault(_company_key(row["name"]), {"name": row["name"], "ticker": row["ticker"],
                         "krxField": row.get("field"), "krxProducts": row.get("products"), "dartStatus": "not_checked"})
    for company in (*pool, *expanded_business, *selected):
        item = audit.setdefault(_company_key(company["name"]), {"name": company["name"], "dartStatus": "not_checked"})
        if company.get("ticker"):
            item["ticker"] = company["ticker"]
        if company.get("matchedTerm"):
            item.setdefault("matchedTerm", company["matchedTerm"])
        item.setdefault("verifiedRole", company["role"])
    chosen = {_company_key(company["name"]): company for company in selected}
    scoped_keys = {_company_key(company["name"]) for company in scoped_pool}
    pool_keys = {_company_key(company["name"]) for company in pool}
    for key, item in audit.items():
        item.setdefault("matchedTerm", "")
        if company := chosen.get(key):
            item.update(finalOutcome="selected", finalRole=company["role"])
        elif key in selection_audit:
            item["finalOutcome"] = selection_audit[key]
        elif key in pool_keys and key not in scoped_keys:
            item["finalOutcome"] = "dropped_own_production"
        elif key in pool_keys:
            item["finalOutcome"] = "dropped_shortlist_or_filter"
        elif item.get("verifiedRole"):
            item["finalOutcome"] = "dropped_related_evidence"
        elif item["dartStatus"] != "not_checked":
            item["finalOutcome"] = f"dropped_{item['dartStatus']}"
        else:
            item["finalOutcome"] = "dropped_no_verified_evidence"
    candidate_audit = sorted(audit.values(), key=lambda item: item["finalOutcome"] != "selected")[:12]
    diag.verify_ms = int((time.monotonic() - t_verify_start) * 1000)
    meta["diagnostics"] = diag.to_meta()
    record_trace_step(stage="filter", module=__name__ + ".discover_industry_companies", title="최종 기업 근거 검증",
                      status="ok" if selected and not partial else "warning", summary=f"선정 기업 {len(selected)}곳",
                      detail={"requestedRole": role, "candidateCount": len(pool), "selectedRoles": [company["role"] for company in selected],
                              "partialMatch": bool(partial), "llmValidationErrorCount": len(findings),
                              "candidateAudit": candidate_audit, "llmRejectedCandidates": llm_rejected[:10]},
                      duration_ms=diag.verify_ms)

    if not selected:
        answer, empty_suggestions = format_empty_discovery(
            request, diag, action=action, event=event, queried_terms=article_terms if articles else (),
        )
        focus = prior if action == "more" else _focus(request, [], {})
        reply = _reply(request, meta, [], focus, empty=answer)
        if empty_suggestions and not reply.get("industrySuggestions"):
            reply["industrySuggestions"] = empty_suggestions
        return reply

    return _reply(request, meta, selected, _focus(request, selected, prior if action == "more" else {}), partial=partial)
