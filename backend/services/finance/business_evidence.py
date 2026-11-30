"""Select attributable business evidence from a listed issuer's own filing."""
from __future__ import annotations

import asyncio
import re
import time
from hashlib import sha256
from collections.abc import Iterable

from backend.adapters.dart_basis import corp_codes_cached
from backend.adapters.dart_business import BusinessDocument, fetch_business_document
from backend.core.execution_trace import record_trace_step
from backend.llm.turn_output import industry_activity_supported, industry_compound_subject_pattern, industry_subject_pattern


_SENTENCE_BOUNDARY = re.compile(r"(?<=[다음됨임])\.(?=\s|[가-힣A-Z]|$)|[!?。]")
_CONSOLIDATED_SUBJECT = r"당사\s*(?:(?:및|와|과)\s*(?:주요\s*)?종속(?:회사|기업)(?:들)?|\((?:연결기준|연결\s*기준)\))"
_CONSOLIDATED_REFERENCE = re.compile(rf"^{_CONSOLIDATED_SUBJECT}")
_ISSUER_REFERENCE = re.compile(rf"(?<![가-힣A-Za-z0-9])(?:{_CONSOLIDATED_SUBJECT}|당사)(?:는|은|가|이|의|에서|도|측은)\s*")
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


def _issuer_statements(document: BusinessDocument) -> Iterable[tuple[int, str, str, str]]:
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
                if not 12 <= len(proof) <= 235 or _SEPARATE_ENTITY.search(clause) or _UNCONFIRMED.search(clause):
                    continue
                # Keep the locatable issuer text, and resolve the issuer's own
                # first-person reference only in the role check and display.
                genitive = owner[0].strip().endswith("의")
                consonant = 0xAC00 <= ord(name[-1]) <= 0xD7A3 and bool((ord(name[-1]) - 0xAC00) % 28)
                particle = "의" if genitive else "은" if consonant else "는"
                display = f"{name}{particle} {clause}"
                yield position, proof, clause, display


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
_NON_ISSUER_PRODUCTION = re.compile(rf"{_SEPARATE_ENTITY.pattern}|위탁|외주|협력사")


def _issuer_production_record(document: BusinessDocument, topic: str) -> dict | None:
    """Keep the row label with its own actual output and operating rate (vertical or horizontal table)."""
    rows = document.paragraphs
    topic_compact = topic.replace(" ", "")
    # 1. Standard 3-row vertical layout: [제품명 | 생산능력 | ...] / [생산실적 | ...] / [가동률 | ...]
    for pos, row in enumerate(rows[:-2]):
        cells = [cell.strip() for cell in row.split(" | ")]
        if (len(cells) < 3 or cells[1] != "생산능력" or not cells[0].replace(" ", "").endswith(topic_compact)):
            continue
        if any(_NON_ISSUER_PRODUCTION.search(text) for text in rows[max(0, pos - 1):pos + 3]):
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
            context = rows[max(0, pos - 1):pos + 1]
            if any(_NON_ISSUER_PRODUCTION.search(text) for text in context):
                header_cols = None
                continue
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
        if _NON_ISSUER_PRODUCTION.search(row):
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
    subject = industry_subject_pattern(topic)
    passages = list(_issuer_statements(document))
    production = _issuer_production_record(document, topic) if "manufacturing" in roles else None
    finished = re.compile(rf"{subject.pattern}\s*완제품(?:을|의)?\s*(?:직접\s*)?"
                          r"(?:제조|생산)(?:[을를]?\s*넘어|하고\s*있|해\s*왔|합니다)", re.I)
    attestation = next(((i, text) for i, text, body, _ in passages
                        if finished.match(body) and not re.search(r"위탁|외주|협력사", body)
                        and not _CONSOLIDATED_REFERENCE.match(text)), None) if production else None
    for role in roles:
        for position, proof, clause, display in passages:
            # A first-person declaration in a verified filing has a known
            # subject. Never substitute this subject into a news excerpt.
            consolidated = bool(_CONSOLIDATED_REFERENCE.match(proof))
            if consolidated and own_production:
                continue
            statement = display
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
                if consolidated:
                    fact["businessSummary"] = f"{document.company_name}의 연결 범위에 관한 공시 내용이에요. {proof.rstrip('. ')}."
                if role == "manufacturing":
                    # The issuer must describe acting as the producer AND operating
                    # production of the requested finished product. Sales, a plan
                    # or factories belonging to another company cannot establish this.
                    direct = not consolidated and industry_activity_supported(article, document.company_name, subject, role,
                                                         statement, own_production=True)
                    record = production
                    # A completed-product declaration and actual output corroborate
                    # an issuer's own activity. Neither an unrelated OEM product
                    # nor the word '직접' elsewhere in the passage is sufficient.
                    if re.search(r"위탁|외주", clause):
                        record = None
                    if own_production and not direct and not (record and attestation):
                        continue
                    fact["ownsProduction"] = not consolidated and bool(direct or (record and attestation))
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
        if role == "manufacturing" and production and not buyer and (not own_production or attestation):
            label = production["productLabel"]
            evidence = {**production, "displayText": f"공시 생산실적표에 ‘{label}’의 생산 실적과 가동률이 기재돼 있어요."}
            fact = {
                "name": document.company_name, "ticker": document.ticker, "role": role, "product": label,
                "ownsProduction": bool(attestation), "evidence": evidence,
            }
            if attestation:
                source = _source(document, *attestation)
                fact.update(detailEvidence=[source], requiredSourceIds=[evidence["sourceId"], source["sourceId"]])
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
    patterns = [industry_subject_pattern(term) for term in dict.fromkeys(terms) if len(term.strip()) >= 2]
    suitable = []
    for position, proof, clause, display in _issuer_statements(document):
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


_HOLDING_ONLY_BUSINESS = re.compile(
    r"지주\s*(?:사업|회사|업무)|자회사\s*(?:주식|지분)\s*(?:소유|보유|관리)|배당\s*수익|경영\s*자문|상표권\s*사용"
)
_TABLE_NOISE_ROW = re.compile(r"^(?:구분|합계|소계|계|단위|주\d*\)|비고|연결조정|내부거래)")
_PRODUCT_TABLE_HEADER = re.compile(
    r"^(?:사업\s*부문|부문|구분|주요\s*제품(?:\s*및\s*서비스)?|주요\s*서비스|제품명|서비스명|품목|용도|주요\s*용도|"
    r"매출액|매출\s*비중|비중|적용\s*분야|주요\s*고객)$"
)
_USAGE_HEADER_CELL = re.compile(r"용도|적용\s*분야|주요\s*고객|고객군|수요처")
# Clauses where the issuer is a buyer, a partner or a stock subject rather than the provider.
_NON_PROVIDER_PROFILE = re.compile(
    r"(?:도입|구매|매입|구입|발주|채택|임대|리스)(?:하|해|했|한|을|를|중)|"
    r"(?:공급|제공|납품|위탁|외주|지원)\s*받|"
    r"(?:협력|제휴|협약|MOU|파트너십)(?:을|를)?\s*(?:맺|체결)|"
    r"주가|급등|급락|상한가|하한가|목표가|투자의견"
)
_THIRD_PARTY_PROFILE_SUBJECT = re.compile(
    r"^(?:경쟁사|타사|고객사|협력사|거래처|시장|업계|국내\s*시장|글로벌\s*시장)(?:은|는|이|가|의|에서)\s+"
)
# Business-section sentences often omit "당사는"; accept them only with a present business verb.
_IMPLIED_ISSUER_BUSINESS = re.compile(
    r"(?:(?:제조|생산|판매|공급|납품|개발|운영|제공|구축|유통|취급)(?:하고\s*있|하며|합니다|한다|해\s*왔|중이|을\s*주)|"
    r"(?:사업|서비스|플랫폼|솔루션)(?:을|를)\s*(?:영위|전개|운영|제공)(?:하고|하며|합니|한다))"
)


def _product_table_header(cells: list[str]) -> tuple[bool, int | None]:
    """Return whether a row is a product-table header and which column, if any, lists uses or customers."""
    hits = 0
    usage_column = None
    for index, cell in enumerate(cells):
        compact = " ".join(cell.split())
        hits += bool(_PRODUCT_TABLE_HEADER.fullmatch(compact))
        if usage_column is None and _USAGE_HEADER_CELL.search(compact):
            usage_column = index
    return hits >= 2, usage_column


def extract_official_business_profile(
    document: BusinessDocument,
    terms: Iterable[str] = (),
    *,
    usage_terms: Iterable[str] = (),
) -> dict | None:
    """Extract top 2-3 high-signal official DART passages (product/revenue rows + issuer business overview).

    Excludes unconfirmed/future plans, buyer/partner-only clauses and separate third-party statements.
    Prioritizes passages overlapping with `terms`, while still returning the issuer's genuine core business
    profile so downstream Blind verification can confirm relevance OR reject off-topic candidates.

    ``activityVerified`` means the filing states the issuer's own product or service activity.
    ``usageVerified`` additionally requires one of ``usage_terms`` (a user group or use case) in that
    evidence or in the usage/customer column of the product table.
    """
    clean_terms = tuple(dict.fromkeys(t.strip() for t in terms if isinstance(t, str) and len(t.strip()) >= 2))
    patterns = [(term, industry_compound_subject_pattern(term)) for term in clean_terms]
    clean_usage = tuple(dict.fromkeys(t.strip() for t in usage_terms if isinstance(t, str) and len(t.strip()) >= 2))
    usage_patterns = [(term, industry_compound_subject_pattern(term)) for term in clean_usage]

    scored: list[tuple[tuple[int, int, int], int, str, list[str]]] = []
    # 1. Issuer's own business overview statements
    for position, proof, clause, _display in _issuer_statements(document):
        if len(proof) < 20 or len(proof) > 340 or _NON_PROVIDER_PROFILE.search(clause):
            continue
        matched = [term for term, pat in patterns if pat.search(clause)]
        has_present = bool(_PRESENT_BUSINESS.search(clause))
        has_activity = bool(_ACTIVITY.search(clause))
        if not (has_present or has_activity):
            continue
        score = (
            2 if matched else 0,
            len(matched) * 2 + int(has_present) * 2 + int(has_activity),
            -abs(len(proof) - 140),
        )
        scored.append((score, position, proof, matched))

    # 1B. Overview sentences in the business section that omit the literal "당사는"
    seen_statements = {re.sub(r"\s+", "", proof) for _score, _position, proof, _matched in scored}
    for position, paragraph in enumerate(document.paragraphs):
        if " | " in paragraph:
            continue
        for sentence in _SENTENCE_BOUNDARY.split(paragraph):
            proof = sentence.strip()
            if (not 22 <= len(proof) <= 340 or re.sub(r"\s+", "", proof) in seen_statements
                    or _UNCONFIRMED.search(proof) or _SEPARATE_ENTITY.search(proof)
                    or _NON_PROVIDER_PROFILE.search(proof) or _THIRD_PARTY_PROFILE_SUBJECT.search(proof)
                    or not _IMPLIED_ISSUER_BUSINESS.search(proof)):
                continue
            matched = [term for term, pat in patterns if pat.search(proof)]
            has_present = bool(_PRESENT_BUSINESS.search(proof))
            if not (matched or has_present):
                continue
            score = (2 if matched else 0, len(matched) * 2 + int(has_present), -abs(len(proof) - 140))
            scored.append((score, position, proof, matched))

    # 2. Structured product / business-segment / revenue table rows, tracking the header row
    in_product_table = False
    usage_column: int | None = None
    product_lines: list[str] = []
    usage_cells: list[str] = []
    for position, paragraph in enumerate(document.paragraphs):
        cells = [cell.strip() for cell in paragraph.split(" | ") if cell.strip()] if " | " in paragraph else []
        if not 2 <= len(cells) <= 9:
            in_product_table, usage_column = False, None
            continue
        is_header, header_usage_column = _product_table_header(cells)
        if is_header:
            in_product_table, usage_column = True, header_usage_column
            continue
        if (_TABLE_NOISE_ROW.search(cells[0]) or _UNCONFIRMED.search(paragraph) or _SEPARATE_ENTITY.search(paragraph)
                or _NON_PROVIDER_PROFILE.search(paragraph)):
            continue
        text_cells = [cell for cell in cells if re.search(r"[가-힣A-Za-z]{2,}", cell)]
        if len(text_cells) < 2:
            continue
        proof = " | ".join(cells)[:300]
        if len(proof) < 16:
            continue
        matched = [term for term, pat in patterns if pat.search(proof)]
        is_product_table = in_product_table or any(_PRODUCT_ROW.fullmatch(cell) for cell in cells[:3]) or bool(
            re.search(r"주요\s*제품|사업\s*부문|품목|용도", proof)
        )
        if not is_product_table:
            continue
        if len(product_lines) < 5:
            product_lines.append(" | ".join(text_cells[:3])[:140])
        if usage_column is not None and usage_column < len(cells) and len(cells[usage_column]) >= 2:
            usage_cells.append(cells[usage_column])
        score = (
            3 if matched else 1,
            len(matched) * 2 + 2,
            -abs(len(proof) - 120),
        )
        scored.append((score, position, proof, matched))

    if not scored:
        # Holding companies often describe '자회사 지분 관리 / 지주사업', which _issuer_statements skips via _SEPARATE_ENTITY.
        for position, paragraph in enumerate(document.paragraphs):
            for sentence in _SENTENCE_BOUNDARY.split(paragraph):
                proof = sentence.strip()
                if (
                    20 <= len(proof) <= 340
                    and (_ISSUER_REFERENCE.search(proof) or document.company_name in proof)
                    and _HOLDING_ONLY_BUSINESS.search(proof)
                    and not _UNCONFIRMED.search(proof)
                ):
                    src = _source(document, position, proof)
                    return {
                        "name": document.company_name,
                        "ticker": document.ticker,
                        "evidence": src,
                        "detailEvidence": [],
                        "businessSummary": proof.rstrip(".") + ".",
                        "matchedTerms": [],
                        "matchedUsageTerms": [],
                        "productLines": [],
                        "activityVerified": False,
                        "usageVerified": False,
                        "isHoldingOnly": True,
                    }
        return None

    scored.sort(key=lambda item: (item[0], -item[1]), reverse=True)
    picked_sources: list[dict] = []
    seen_snippets: set[str] = set()
    matched_terms: list[str] = []
    for _score, position, proof, matched in scored:
        norm = re.sub(r"\s+", "", proof).casefold()
        if norm in seen_snippets:
            continue
        seen_snippets.add(norm)
        picked_sources.append(_source(document, position, proof))
        for term in matched:
            if term not in matched_terms:
                matched_terms.append(term)
        if len(picked_sources) >= 3:
            break

    if not picked_sources:
        return None

    combined_text = " ".join(src["snippet"] for src in picked_sources)
    is_holding_only = bool(_HOLDING_ONLY_BUSINESS.search(combined_text)) and not matched_terms
    # Every scored passage is an issuer statement, an implied overview or a product-table row.
    activity_verified = not is_holding_only
    usage_text = " ".join([combined_text, *usage_cells])
    matched_usage = [term for term, pat in usage_patterns if pat.search(usage_text)]
    primary = picked_sources[0]
    # Prefer a prose sentence for the summary; a table row reads poorly as a description.
    prose = next((src["snippet"] for src in picked_sources if " | " not in str(src.get("snippet") or "")),
                 primary["snippet"])
    return {
        "name": document.company_name,
        "ticker": document.ticker,
        "evidence": primary,
        "detailEvidence": picked_sources[1:],
        "businessSummary": prose.rstrip(".") + ".",
        "matchedTerms": matched_terms,
        "matchedUsageTerms": matched_usage,
        "productLines": product_lines,
        "activityVerified": activity_verified,
        "usageVerified": bool(activity_verified and matched_usage),
        "isHoldingOnly": is_holding_only,
    }


# A cold start also downloads the corp-code directory before the first filing, so it waits longer.
_FILING_BATCH_TIMEOUT_SECONDS = 14.0
_COLD_FILING_BATCH_TIMEOUT_SECONDS = 20.0
_DOC_CACHE_TTL_SECONDS = 4 * 3600
_DOC_CACHE: dict[str, tuple[float, BusinessDocument | None]] = {}


def clear_business_document_cache() -> None:
    _DOC_CACHE.clear()


async def load_business_documents(tickers: Iterable[str]) -> dict[str, BusinessDocument]:
    unique = tuple(dict.fromkeys(tickers))[:8]
    if not unique:
        return {}
    now = time.monotonic()
    documents: dict[str, BusinessDocument] = {}
    to_fetch: list[str] = []
    for ticker in unique:
        cached = _DOC_CACHE.get(ticker)
        if cached and cached[0] > now:
            if cached[1] is not None:
                documents[ticker] = cached[1]
        else:
            to_fetch.append(ticker)
    timed_out = []
    if to_fetch:
        futures = {asyncio.create_task(fetch_business_document(ticker)): ticker for ticker in to_fetch}
        pending = set(futures)
        try:
            timeout = _FILING_BATCH_TIMEOUT_SECONDS if corp_codes_cached() else _COLD_FILING_BATCH_TIMEOUT_SECONDS
            done, pending = await asyncio.wait(futures, timeout=timeout)
        finally:
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
        timed_out = sorted(futures[task] for task in pending)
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
                _DOC_CACHE[ticker] = (now + 120.0, None)
    record_trace_step(
        stage="dart", module=__name__ + ".load_business_documents", title="OpenDART 사업보고서 조회",
        status="ok" if len(documents) == len(unique) else ("warning" if documents else "error"),
        summary=f"요청 {len(unique)}건 중 {len(documents)}건 확보",
        detail={"requestedTickers": list(unique), "loadedTickers": sorted(documents), "timeoutTickers": timed_out,
                "unavailableTickers": [ticker for ticker in unique if ticker not in documents and ticker not in timed_out]},
        error="filing_batch_timeout" if timed_out else "",
        duration_ms=int((time.monotonic() - now) * 1000),
    )
    return documents
