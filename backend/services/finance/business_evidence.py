"""Select attributable business evidence from a listed issuer's own filing."""
from __future__ import annotations

import asyncio
import re
import time
from hashlib import sha256
from collections.abc import Iterable

from backend.adapters.dart_business import BusinessDocument, fetch_business_document
from backend.core.execution_trace import record_trace_step
from backend.llm.turn_output import (
    industry_activity_supported,
    industry_compound_subject_pattern,
    industry_subject_pattern,
)


_SENTENCE_BOUNDARY = re.compile(r"(?<=[다음됨임])\.(?=\s|[가-힣A-Z]|$)|[!?。]")
_ISSUER_REFERENCE = re.compile(
    r"(?<![가-힣A-Za-z0-9])(?:(?:당사|동사|지배회사)"
    r"(?:\s*(?:및|와|과)\s*(?:그\s*)?(?:주요\s*|연결\s*)?종속(?:회사|기업)(?:들)?|\s*\((?:지배회사|연결기준)\))?"
    r"|연결\s*실체)"
    r"(?:는|은|가|이|의|에서|도|측은)\s*"
)
_CONSOLIDATED_OWNER = re.compile(r"종속(?:회사|기업)|연결\s*(?:실체|기준)")
_SEPARATE_ENTITY = re.compile(r"(?:종속|관계|계열|자회사)\s*(?:회사|기업|법인)?|연결\s*(?:실체|회사)")
_UNCONFIRMED = re.compile(
    r"예정|계획|전망|가능성|검토|추진|개발\s*중|상용화\s*이전|"
    r"(?:하|있)지\s*(?:않|못)|미영위|중단|보류|비공개|취소|해지"
)
_ACTIVITY = re.compile(
    r"제조|생산|판매|공급|납품|개발하였|개발했|출시하였|출시했|"
    r"제품화되었|(?:사업|서비스)(?:을|를)\s*(?:전개|영위|운영)"
)
_PRESENT_BUSINESS = re.compile(
    r"(?:사업(?:을|를)\s*(?:전개|영위)|(?:제조|판매|공급|운영)(?:하고|하며|되고)|"
    r"주요\s*사업으로\s*하|(?:제품|서비스)(?:으로|를)\s*(?:출시|개발)|제품화되었)"
)
_SUPPLY_CONTRACT = re.compile(r"(?:공급|납품)\s*계약(?:을(?:\s*이미)?)?\s*체결(?:했|하였|하고\s*있)")
_PRODUCT_ROW = re.compile(r"^(제품(?:\s*(?:및|·)\s*상품)?|상품)$")
_PORTFOLIO_WORD = re.compile(r"브랜드|주력\s*제품|대표\s*제품|주요\s*제품|출시했|출시하였|선보였")
_NAMED_PORTFOLIO = re.compile(r"주력\s*제품|대표\s*제품|장수\s*브랜드|주요\s*제품|브랜드[인의은]\s+[가-힣A-Za-z‘'\"]")
_QUOTED_PORTFOLIO_PRODUCT = re.compile(r"(주력|대표|주요)\s*제품(?:인|으로)\s*[‘'\"“]([^’'\"”]{2,40})[’'\"”]")


def _issuer_statements(document: BusinessDocument) -> Iterable[tuple[int, str, str, str, bool]]:
    name = document.company_name
    company = re.compile(rf"(?<![가-힣A-Za-z0-9]){re.escape(name)}(?:은|는|이|가|의|에서)\s*")
    for position, paragraph in enumerate(document.paragraphs):
        for cell in paragraph.split(" | "):
            for sentence in _SENTENCE_BOUNDARY.split(cell):
                sentence = sentence.strip()
                owner = _ISSUER_REFERENCE.search(sentence) or company.search(sentence)
                if not owner:
                    continue
                proof = sentence[owner.start():].strip()
                clause = sentence[owner.end():].strip()
                if not 12 <= len(proof) <= 420 or _SEPARATE_ENTITY.search(clause) or _UNCONFIRMED.search(clause):
                    continue
                is_consolidated = bool(_CONSOLIDATED_OWNER.search(owner[0]))
                # Keep the locatable issuer text, and resolve the issuer's own
                # first-person reference only in the role check and display.
                genitive = owner[0].strip().endswith("의")
                consonant = 0xAC00 <= ord(name[-1]) <= 0xD7A3 and bool((ord(name[-1]) - 0xAC00) % 28)
                particle = "의" if genitive else "은" if consonant else "는"
                display = f"{name}{particle} {clause}"
                yield position, proof, clause, display, is_consolidated


def _source(document: BusinessDocument, position: int, proof: str) -> dict:
    return {
        "sourceId": f"dart-business-{document.receipt}-{position}-{sha256(proof.encode()).hexdigest()[:10]}",
        "type": "official",
        "companyName": document.company_name,
        "title": f"{document.company_name} {document.title}",
        "shortLabel": f"{document.company_name} · {document.title}",
        "date": document.published_on.isoformat(),
        "publisher": "OpenDART",
        "url": document.url,
        "snippet": proof,
    }


_OUTPUT_NUMBER = re.compile(r"[1-9]\d*(?:,\d{3})*(?:\.\d+)?")
_UTILIZATION_PERCENT = re.compile(r"[1-9]\d*(?:\.\d+)?%")


def _issuer_production_record(document: BusinessDocument, topic: str) -> dict | None:
    """Keep the row label with its own actual output and operating rate (vertical or horizontal table)."""
    rows = document.paragraphs
    topic_compact = topic.replace(" ", "")
    # 1. Standard 3-row vertical layout: [제품명 | 생산능력 | ...] / [생산실적 | ...] / [가동률 | ...]
    for pos, row in enumerate(rows[:-2]):
        cells = [cell.strip() for cell in row.split(" | ")]
        if (len(cells) < 3 or cells[1] != "생산능력" or _SEPARATE_ENTITY.search(row)
                or re.search(r"위탁|외주|협력사", row) or not cells[0].replace(" ", "").endswith(topic_compact)):
            continue
        actual = [cell.strip() for cell in rows[pos + 1].split(" | ")]
        utilization = rows[pos + 2].replace(" ", "").split("|")
        if (len(actual) < 2 or actual[0] != "생산실적" or not re.fullmatch(r"[1-9]\d*(?:,\d{3})*", actual[1])
                or len(utilization) < 2 or utilization[0] not in {"가동율", "가동률"}
                or not re.fullmatch(r"[1-9]\d*(?:\.\d+)?%", utilization[1])):
            continue
        return {**_source(document, pos, "\n".join(rows[pos:pos + 3])), "productLabel": cells[0],
                "displayText": f"같은 공시의 생산실적표에도 ‘{cells[0]}’의 생산 실적과 가동률이 기재돼 있어요."}

    # 2. Horizontal layout: header row with 생산능력/생산실적/가동률 followed by product data rows
    header_cols: dict[str, int] | None = None
    for pos, row in enumerate(rows):
        cells = [cell.strip() for cell in row.split(" | ")]
        compact_cells = [cell.replace(" ", "") for cell in cells]
        if ("생산능력" in compact_cells and "생산실적" in compact_cells
                and ("가동률" in compact_cells or "가동율" in compact_cells)):
            util_idx = compact_cells.index("가동률") if "가동률" in compact_cells else compact_cells.index("가동율")
            header_cols = {
                "capacity": compact_cells.index("생산능력"),
                "actual": compact_cells.index("생산실적"),
                "utilization": util_idx,
            }
            continue
        if not header_cols:
            continue
        if len(cells) <= max(header_cols.values()):
            if len(cells) <= 1:
                header_cols = None
            continue
        if _SEPARATE_ENTITY.search(row) or re.search(r"위탁|외주|협력사", row):
            continue
        label = cells[0]
        if not label.replace(" ", "").endswith(topic_compact):
            continue
        actual_val = cells[header_cols["actual"]].replace(" ", "")
        util_val = cells[header_cols["utilization"]].replace(" ", "")
        if _OUTPUT_NUMBER.fullmatch(actual_val) and _UTILIZATION_PERCENT.fullmatch(util_val):
            return {**_source(document, pos, row), "productLabel": label,
                    "displayText": f"같은 공시의 생산실적표에도 ‘{label}’의 생산 실적과 가동률이 기재돼 있어요."}
    return None


def find_official_activity(
    document: BusinessDocument, topic: str, roles: tuple[str, ...], *, buyer: str = "", service_activity: str = "",
    own_production: bool = False,
) -> dict | None:
    """Read only acts on the requested product that are attributed to this issuer."""
    if not topic.strip():
        return None
    subject = industry_compound_subject_pattern(topic)
    passages = list(_issuer_statements(document))
    production = _issuer_production_record(document, topic) if "manufacturing" in roles else None
    finished = re.compile(rf"{subject.pattern}\s*완제품(?:을|의)?\s*(?:직접\s*)?"
                          r"(?:제조|생산)(?:[을를]?\s*넘어|하고\s*있|해\s*왔|합니다)", re.I)
    attestation = next(((i, text) for i, text, body, _, is_cons in passages
                        if not is_cons and finished.match(body) and not re.search(r"위탁|외주|협력사", body)), None) if production else None
    for role in roles:
        for position, proof, clause, display, is_consolidated in passages:
            # A first-person declaration in a verified filing has a known
            # subject. Never substitute this subject into a news excerpt.
            statement = f"{document.company_name}는 {clause}"
            if role == "contract":
                contract = _SUPPLY_CONTRACT.search(clause)
                product = subject.search(clause)
                supported = bool(contract and product and product.end() <= contract.start())
                if supported and buyer:
                    recipient = rf"{re.escape(buyer)}(?:와|과|에|에게)\s+"
                    product_reference = rf"{subject.pattern}(?:의|을|를)?\s*"
                    lead = clause[:contract.start()].rstrip()
                    supported = bool(re.search(
                        rf"(?:{recipient}(?:다년간\s+)?{product_reference}|{product_reference}{recipient})\s*$", lead,
                    ))
            else:
                article = {"title": "", "excerpt": statement}
                supported = industry_activity_supported(
                    article, document.company_name, subject, role, statement, buyer=buyer,
                    service_activity=service_activity,
                )
            if supported:
                fact = {"name": document.company_name, "ticker": document.ticker, "role": role, "product": "",
                        "businessSummary": display.rstrip(".") + ".", "evidence": _source(document, position, proof)}
                if is_consolidated:
                    fact["consolidatedScope"] = True
                if role == "manufacturing":
                    # The issuer must describe acting as the producer AND operating
                    # production of the requested finished product. Sales, a plan
                    # or factories belonging to another company cannot establish this.
                    direct = (
                        not is_consolidated
                        and industry_activity_supported(article, document.company_name, subject, role,
                                                        statement, own_production=True)
                    )
                    record = production
                    # A completed-product declaration and actual output corroborate
                    # an issuer's own activity. Neither an unrelated OEM product
                    # nor the word '직접' elsewhere in the passage is sufficient.
                    if re.search(r"위탁|외주", clause):
                        record = None
                    if own_production and not direct and not (record and attestation):
                        continue
                    fact["ownsProduction"] = bool(direct or (record and attestation))
                    if record and fact["ownsProduction"]:
                        details = [record]
                        if not direct:
                            details.append(_source(document, *attestation))
                        fact.update(detailEvidence=details, requiredSourceIds=[
                            fact["evidence"]["sourceId"], *(item["sourceId"] for item in details)])
                if role == "development":
                    activity = service_activity or next((activity for activity in ("operation", "development") if
                        industry_activity_supported(article, document.company_name, subject, role, statement,
                                                    service_activity=activity)), "")
                    if activity:
                        fact["serviceActivity"] = activity
                return fact
        if role == "manufacturing" and production and (not own_production or attestation):
            label = production["productLabel"]
            fact = {
                "name": document.company_name,
                "ticker": document.ticker,
                "role": "manufacturing",
                "product": label,
                "ownsProduction": bool(attestation),
                "businessSummary": f"{document.company_name}의 공시 생산실적표에 ‘{label}’의 생산 실적과 가동률이 기재돼 있습니다.",
                "evidence": production,
            }
            if attestation:
                att_source = _source(document, *attestation)
                fact.update(
                    detailEvidence=[att_source],
                    requiredSourceIds=[production["sourceId"], att_source["sourceId"]],
                )
            return fact
    return None


def company_product_details(document: BusinessDocument, topic: str) -> list[dict]:
    """Supplement a known issuer with its product disclosures, without asserting who made them."""
    subject = industry_subject_pattern(topic)
    topic_key = re.sub(r"\s+", "", topic).casefold()
    matches = []
    for position, paragraph in enumerate(document.paragraphs):
        if not subject.search(paragraph) and topic_key not in re.sub(r"\s+", "", paragraph).casefold():
            continue
        cells = paragraph.split(" | ")
        if 4 <= len(cells) <= 8 and any(_PRODUCT_ROW.fullmatch(cell) for cell in cells[:2]):
            labels = [cell for cell in cells if re.search(r"[가-힣A-Za-z]", cell)]
            proof = " | ".join(labels)
            if len(labels) >= 4 and len(proof) <= 200:
                source = _source(document, position, proof)
                if subject.search(proof) and 2 <= len(labels[-1]) <= 85 and not subject.fullmatch(labels[-1]):
                    source["displayText"] = f"공시의 주요 제품에는 ‘{labels[-1]}’가 기재돼 있어요."
                matches.append((6, position, source))
            continue
        if len(cells) != 1:
            continue
        for sentence in _SENTENCE_BOUNDARY.split(paragraph):
            proof = sentence.strip()
            if (26 <= len(proof) <= 225 and _PORTFOLIO_WORD.search(proof) and not _UNCONFIRMED.search(proof)
                    and not _SEPARATE_ENTITY.search(proof)
                    and (_ISSUER_REFERENCE.search(proof) or document.company_name in proof or
                         (_ISSUER_REFERENCE.search(paragraph) and subject.search(proof)))):
                named = _NAMED_PORTFOLIO.search(proof)
                if not subject.search(proof) and not named:
                    continue
                source = _source(document, position, proof)
                if product := _QUOTED_PORTFOLIO_PRODUCT.search(proof):
                    source["displayText"] = f"공시는 ‘{product[2]}’을 {product[1]} 제품으로 소개해요."
                score = 2 + 2 * bool(named) + bool(_ISSUER_REFERENCE.search(proof))
                matches.append((score, position, source))
    return [source for _, _, source in sorted(matches, key=lambda row: (-row[0], row[1]))[:2]]


def summarize_company_business(document: BusinessDocument, terms: Iterable[str]) -> dict | None:
    """Select a short own-business statement for an already selected company."""
    patterns = [industry_compound_subject_pattern(term) for term in dict.fromkeys(terms) if len(term.strip()) >= 2]
    suitable = []
    for position, proof, clause, display, _is_consolidated in _issuer_statements(document):
        matches = sum(bool(pattern.search(clause)) for pattern in patterns)
        if matches and _ACTIVITY.search(clause):
            suitable.append(((bool(_PRESENT_BUSINESS.search(clause)), matches, -len(proof)),
                             display.rstrip(".") + ".", _source(document, position, proof)))
    if suitable:
        _, summary, source = max(suitable, key=lambda item: item[0])
        return {"businessSummary": summary, "evidence": source}

    for position, paragraph in enumerate(document.paragraphs):
        cells = paragraph.split(" | ")
        if (3 <= len(cells) <= 8 and len(cells[0]) <= 70 and not _UNCONFIRMED.search(paragraph)
                and _PRODUCT_ROW.fullmatch(cells[1]) and any(pattern.search(cells[0]) for pattern in patterns)):
            return {"businessSummary": f"{document.company_name} 공시의 {cells[1]} 항목에 {cells[0]}가 기재돼 있습니다.",
                    "evidence": _source(document, position, paragraph)}
    return None


_DOC_CACHE_TTL_SECONDS = 4 * 3600
_DOC_CACHE: dict[str, tuple[float, BusinessDocument | None]] = {}


def clear_business_document_cache() -> None:
    _DOC_CACHE.clear()


async def load_business_documents(tickers: Iterable[str]) -> dict[str, BusinessDocument]:
    unique = tuple(dict.fromkeys(tickers))[:8]
    if not unique:
        return {}
    t_start = time.monotonic()
    now = time.monotonic()
    documents: dict[str, BusinessDocument] = {}
    cached_hits: list[str] = []
    cached_misses: list[str] = []
    to_fetch: list[str] = []
    for ticker in unique:
        cached = _DOC_CACHE.get(ticker)
        if cached and cached[0] > now:
            if cached[1] is not None:
                documents[ticker] = cached[1]
                cached_hits.append(ticker)
            else:
                cached_misses.append(ticker)
        else:
            to_fetch.append(ticker)
    timed_out: list[str] = []
    failed: list[str] = []
    if to_fetch:
        futures = {asyncio.create_task(fetch_business_document(ticker)): ticker for ticker in to_fetch}
        done, pending = await asyncio.wait(futures, timeout=9.0)
        for task in pending:
            timed_out.append(futures[task])
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        for task in done:
            ticker = futures[task]
            try:
                document = task.result()
            except Exception:
                document = None
            if document:
                documents[ticker] = document
                _DOC_CACHE[ticker] = (now + _DOC_CACHE_TTL_SECONDS, document)
            else:
                failed.append(ticker)
                _DOC_CACHE[ticker] = (now + 120.0, None)
    elapsed_ms = int((time.monotonic() - t_start) * 1000)
    status = "ok" if len(documents) == len(unique) else ("warning" if documents else "error")
    err_parts = []
    if timed_out:
        err_parts.append(f"타임아웃(9s): {', '.join(timed_out)}")
    if failed:
        err_parts.append(f"미조회/파싱실패: {', '.join(failed)}")
    if cached_misses:
        err_parts.append(f"최근 미조회 캐시: {', '.join(cached_misses)}")
    record_trace_step(
        stage="dart",
        module="backend.services.finance.business_evidence.load_business_documents",
        title="OpenDART 사업보고서 일괄 조회",
        status=status,
        summary=f"요청 {len(unique)}건 중 {len(documents)}건 확보 (캐시 {len(cached_hits)}건, 타임아웃 {len(timed_out)}건, 실패 {len(failed)}건)",
        detail={
            "requestedTickers": list(unique),
            "loaded": [f"{doc.company_name}({ticker})" for ticker, doc in documents.items()],
            "cachedHits": cached_hits,
            "timedOut": timed_out,
            "failed": failed,
            "cachedMisses": cached_misses,
        },
        error=" / ".join(err_parts),
        duration_ms=elapsed_ms,
    )
    return documents
