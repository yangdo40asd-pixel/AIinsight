"""Bounded checks for generated financial quantities and operating-cause claims.

This is not a general semantic entailment engine. It checks financial quantities,
explicit annual growth intervals, and specific unsupported operating causes before
the caller falls back to its evidence-based renderer. It makes no model/API calls.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import re
from typing import Any, Iterable
from backend.llm.causal_evidence import review_operating_causes
from backend.llm.industry_narrative import read_grounded_discovery_selection, read_industry_narrative
from backend.llm.valuation_evidence import review_valuation_claims
from backend.llm.ratio_evidence import comparison_ratio_value
from backend.services.chat.concept_response import approved_valuation_examples
from backend.services.market.market_generation import inspect_market_generation
from backend.llm.turn_output import read_industry_companies, validate_intent_route, validate_topic_plan, validate_turn_plan

NUMBER = r"[-+−]?\d[\d,]*(?:\.\d+)?"
QUANTITY = re.compile(
    rf"(?P<number>{NUMBER})\s*(?:(?P<money>조|억|만)\s*원?|(?P<won>원)|(?P<ratio>%p|%|배))"
)
COMPOUND = re.compile(rf"(?P<large>{NUMBER})\s*조\s*(?P<small>{NUMBER})\s*억\s*원?")
METRIC = re.compile(r"영업이익률|영업손익|영업손실|영업이익|지배주주순이익|지배주주순손실|당기순이익|당기순손실|매출액|매출|시가총액|현재가|주가|PER|PBR|EPS|BPS|ROE", re.I)
YEARS = re.compile(r"20\d{2}")
NUMERIC_EVIDENCE_FIELDS = (
    "financials", "annualFinancials", "quarterlyFinancials", "peerFinancials",
    "financialSummary", "peerFinancialSummary", "liveQuotes", "news", "sources", "causalEvidence",
)


@dataclass(frozen=True)
class Quantity:
    dimension: str
    value: Decimal
    precision: Decimal
    start: int = 0
    end: int = 0


def _decimal(value: Any) -> Decimal:
    return Decimal(str(value).replace(",", "").replace("−", "-"))


def _precision(number: str, scale: Decimal = Decimal(1)) -> Decimal:
    decimals = len(number.partition(".")[2])
    return Decimal(1).scaleb(-decimals) * scale


def quantities(text: str) -> list[Quantity]:
    result: list[Quantity] = []
    occupied = []
    for m in COMPOUND.finditer(text):
        large, small = m["large"], m["small"]
        result.append(Quantity("money", _decimal(large) * 10**12 + _decimal(small) * 10**8,
                               _precision(small, Decimal(10**8)), m.start(), m.end()))
        occupied.append((m.start(), m.end()))
    for m in QUANTITY.finditer(text):
        if any(left <= m.start() < right for left, right in occupied):
            continue
        scale = Decimal({"조": 10**12, "억": 10**8, "만": 10**4}.get(m["money"], 1))
        dimension = m["ratio"] or "money"
        result.append(Quantity(dimension, _decimal(m["number"]) * scale,
                               _precision(m["number"], scale), m.start(), m.end()))
    return sorted(result, key=lambda q: q.start)


def _strings(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for nested in value.values():
            yield from _strings(nested)
    elif isinstance(value, (list, tuple)):
        for nested in value:
            yield from _strings(nested)


def _selected_comparison_summaries(evidence: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Only an approved selection can extend the original numerical evidence.

    Comparison prose/metrics are generated descriptions, not additional facts.
    Keep each calculated summary bound to its company and selected interval.
    """
    comparison = evidence.get('comparison') or {}
    if not isinstance(comparison, dict):
        return {}
    selection = comparison.get('selection') or {}
    summaries = comparison.get('financialSummaries') or {}
    if (comparison.get('comparable') is not True or not isinstance(selection, dict)
            or not isinstance(summaries, dict) or not selection.get('toPeriod')
            or selection.get('basis') not in {'CFS', 'OFS'}
            or selection.get('periodType') not in {'annual', 'quarter'}
            or not re.fullmatch(r'[A-Z]{3}', str(selection.get('currency', '')))):
        return {}
    result = {}
    before, after = selection.get('fromPeriod'), selection['toPeriod']
    for company in evidence.get('companies') or []:
        summary = summaries.get(company['id'])
        if not isinstance(summary, dict) or summary.get('latestPeriod') != after:
            continue
        transitions = [t for t in summary.get('periodTransitions') or []
                       if isinstance(t, dict) and before is not None
                       and t.get('fromPeriod') == before and t.get('toPeriod') == after]
        if before is not None and (summary.get('prevPeriod') != before or not transitions):
            continue
        if before is None and summary.get('prevPeriod') not in (None, '-'):
            continue
        scoped = dict(summary, periodTransitions=transitions, multiYearTransition=None)
        result[company['id']] = scoped
    return result


def _computed_summary_quantities(summary: dict[str, Any]) -> list[Quantity]:
    """Read explicit calculation fields, never arbitrary summary text."""
    result = []
    for field in ('latestRevenue', 'latestOperatingProfit'):
        raw, value = summary.get(field + '100M'), summary.get(field)
        if raw is not None or value is not None:
            scale = 10**12 if summary.get('unit', '조 원') == '조 원' else 10**8
            result.append(Quantity('money', _decimal(raw) * 10**8 if raw is not None else _decimal(value) * scale, Decimal(0)))
    ratio_fields = ['latestOperatingMargin']
    if summary.get('prevPeriod') not in (None, '-'):
        ratio_fields.extend(('revenueGrowthRate', 'opProfitGrowthRate'))
    for field in ratio_fields:
        if summary.get(field) is not None:
            result.append(Quantity('%', _decimal(summary[field]), Decimal(0)))
    for transition in summary.get('periodTransitions') or []:
        for field in ('revenueGrowthRate', 'opProfitGrowthRate', 'marginFrom', 'marginTo'):
            if transition.get(field) is not None:
                result.append(Quantity('%', _decimal(transition[field]), Decimal(0)))
        if transition.get('marginChangePpt') is not None:
            result.append(Quantity('%p', _decimal(transition['marginChangePpt']), Decimal(0)))
    return result


def _evidence_quantities(evidence: dict[str, Any]) -> list[Quantity]:
    # Company catalogue descriptions and a previous generated answer are not
    # fresh numerical evidence. Only collected records and computed summaries
    # may authorise a generated quantity.
    trusted = {key: evidence[key] for key in NUMERIC_EVIDENCE_FIELDS if key in evidence}
    expected = [q for text in _strings(trusted) for q in quantities(text)]
    for key in ("financials", "annualFinancials", "quarterlyFinancials", "peerFinancials"):
        for row in evidence.get(key) or []:
            scale = Decimal(10**12 if row.get("unit", "조 원") == "조 원" else 10**8)
            for metric in ("revenue", "operatingProfit", "netIncome", "controllingNetIncome"):
                raw = row.get(metric + "100M")
                value = row.get(metric)
                if raw is not None or value is not None:
                    money = _decimal(raw) * 10**8 if raw is not None else _decimal(value) * scale
                    expected.append(Quantity("money", money, Decimal(0)))
            if row.get("operatingMargin") is not None:
                expected.append(Quantity("%", _decimal(row["operatingMargin"]), Decimal(0)))
    for quote in (evidence.get("liveQuotes") or {}).values():
        for key in ("currentPrice", "changePrice", "eps", "bps"):
            try:
                value = _decimal(quote.get(key))
            except InvalidOperation:
                continue
            expected.append(Quantity("money", value, Decimal(0)))
    for key in ("financialSummary", "peerFinancialSummary"):
        summary = evidence.get(key) or {}
        for metric in ("revenueGrowthRate", "opProfitGrowthRate", "latestOperatingMargin"):
            if summary.get(metric) is not None:
                expected.append(Quantity("%", _decimal(summary[metric]), Decimal(0)))
    for summary in _selected_comparison_summaries(evidence).values():
        expected.extend(_computed_summary_quantities(summary))
    # Document quotes may cite numbers that appear in the attachment. Those numbers
    # are not official company evidence: a company-analysis turn (any companies list)
    # must not accept them, and neither must a theme or term answer.
    if (
        evidence.get("_documentSummaryOnly")
        and not (evidence.get("companies") or [])
        and evidence.get("_turnAttachmentTexts")
    ):
        for att_text in evidence.get("_turnAttachmentTexts") or []:
            expected.extend(quantities(str(att_text)))
    return expected


def _same_quantity(claim: Quantity, fact: Quantity) -> bool:
    # The answer may round a verified value to fewer displayed decimals.
    return claim.dimension == fact.dimension and abs(claim.value - fact.value) <= claim.precision / 2


def _owner_at(text: str, end: int, companies: list[dict[str, Any]]) -> str | None:
    mentioned = [(text.rfind(c.get("name", ""), 0, end), c.get("id")) for c in companies if c.get("name")]
    mentioned = [m for m in mentioned if m[0] >= 0]
    return max(mentioned)[1] if mentioned else None


def _annual_transitions(evidence: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    companies = evidence.get("companies") or []
    result = {}
    for i, key in enumerate(("financialSummary", "peerFinancialSummary")):
        if len(companies) <= i:
            continue
        summary = evidence.get(key) or {}
        rows = evidence.get("financials" if i == 0 else "peerFinancials") or []
        # Quarter-to-quarter checks need full fiscal-period ownership; do not
        # flatten quarter intervals into annual intervals with the same years.
        if any(row.get("periodType") == "quarter" or "Q" in str(row.get("period", "")).upper() for row in rows):
            continue
        ts = list(summary.get("periodTransitions") or [])
        if summary.get("multiYearTransition"):
            ts.append(summary["multiYearTransition"])
        result[companies[i]["id"]] = ts
    comparison = evidence.get('comparison') or {}
    selection = comparison.get('selection') if isinstance(comparison, dict) else None
    if isinstance(selection, dict) and selection.get('periodType') == 'annual':
        for company_id, summary in _selected_comparison_summaries(evidence).items():
            result.setdefault(company_id, []).extend(summary['periodTransitions'])
    return result


def _owner_evidence(evidence: dict[str, Any], index: int) -> dict[str, Any]:
    company = evidence["companies"][index]
    result = {
        "companies": [company],
        "financials": (evidence.get("financials" if index == 0 else "peerFinancials") or []) if index < 2 else [],
        "financialSummary": (evidence.get("financialSummary" if index == 0 else "peerFinancialSummary") or {}) if index < 2 else {},
        "liveQuotes": {k: v for k, v in (evidence.get("liveQuotes") or {}).items()
                       if k == company["id"] or v.get("companyName") == company["name"]},
        "news": [n for n in evidence.get("news") or [] if n.get("companyName") == company["name"]],
    }
    if index == 0:
        result["annualFinancials"] = evidence.get("annualFinancials") or []
        result["quarterlyFinancials"] = evidence.get("quarterlyFinancials") or []
    selected = _selected_comparison_summaries(evidence).get(company['id'])
    if selected is not None:
        result['comparison'] = {'comparable': True,
                                'selection': evidence['comparison']['selection'],
                                'financialSummaries': {company['id']: selected}}
    return result


@dataclass(frozen=True)
class _QuantityBinding:
    quantity: Quantity
    owner: str | None
    metric: str | None
    year: str | None
    interval: tuple[str, str] | None
    displayed: str
    sentence: str


_LIST_JOIN = re.compile(r"\s*(?:와|과|및|,|·|/|그리고)\s*")
_BASE_YEAR_SUFFIX = re.compile(r"(?:년(?:\s*\d{1,2}월)?|\.\d{1,2})?\s*(?:대비|보다|에\s*비해)")
_AMOUNT_FROM_TO = re.compile(r"\s*(?:에서|부터|→|->|~|∼)\s*(?:약\s*)?")


def _period_binding(prefix: str) -> tuple[str | None, tuple[str, str] | None]:
    years = list(YEARS.finditer(prefix))
    if not years:
        return None, None
    if len(years) == 1:
        return years[-1].group(), None
    first, second = years[-2:]
    # In "2025년 매출은 2024년 대비 ...", the second year is the base.
    # Do not sort years: an explicit 2025 -> 2024 interval has a direction too.
    if _BASE_YEAR_SUFFIX.match(prefix[second.end():]):
        return first.group(), (second.group(), first.group())
    return second.group(), (first.group(), second.group())


def _quantity_bindings(text: str, companies: list[dict[str, Any]]) -> Iterable[_QuantityBinding]:
    """Bind only local metric lists and explicit annual comparison syntax.

    Sentence boundaries reset years/metrics. Company context can continue across
    sentences on the same line, as in "A의 실적입니다. 2025년 매출은 ...".
    """
    for line in text.splitlines():
        starts = [0]
        ends = []
        for boundary in re.finditer(r"[。!?！？]|(?<!\d)\.(?=\s|$)", line):
            ends.append(boundary.start())
            starts.append(boundary.end())
        ends.append(len(line))
        for start, end in zip(starts, ends):
            sentence = line[start:end]
            claims = quantities(sentence)
            company_mentions = sorted(
                (m.start(), m.end(), c["id"])
                for c in companies if c.get("name")
                for m in re.finditer(re.escape(c["name"]), sentence)
            )
            index = 0
            while index < len(claims):
                stop = index + 1
                while stop < len(claims):
                    previous, current = claims[stop - 1], claims[stop]
                    gap = sentence[previous.end:current.start]
                    if (current.dimension != previous.dimension or METRIC.search(gap) or YEARS.search(gap)
                            or any(previous.end <= left < current.start for left, _, _ in company_mentions)):
                        break
                    stop += 1
                run = claims[index:stop]
                prefix = sentence[:run[0].start]
                metrics = list(METRIC.finditer(prefix))
                metric_list = metrics[-1:]
                for metric in reversed(metrics[:-1]):
                    if not _LIST_JOIN.fullmatch(sentence[metric.end():metric_list[0].start()]):
                        break
                    metric_list.insert(0, metric)
                # "매출과 영업이익은 (각각) A, B" has ordered metric owners.
                parallel_metrics = len(metric_list) > 1 and len(metric_list) == len(run)
                mentions = [m for m in company_mentions if m[0] < run[0].start]
                owner_list = mentions[-1:]
                for mention in reversed(mentions[:-1]):
                    if not _LIST_JOIN.fullmatch(sentence[mention[1]:owner_list[0][0]]):
                        break
                    owner_list.insert(0, mention)
                # A shared "A와 B의 매출은 각각 X, Y" is unambiguous by order.
                parallel_owners = (len(owner_list) > 1 and len(owner_list) == len(run)
                                   and "각각" in sentence[owner_list[-1][1]:run[0].start])
                _, amount_interval = _period_binding(prefix)
                # A comparison header may name both years before both amounts:
                # "2024년 대비 2025년 매출은 X에서 Y로 ...".
                amount_transition = (len(run) == 2 and run[0].dimension == "money"
                                     and amount_interval is not None and not parallel_metrics and not parallel_owners
                                     and _AMOUNT_FROM_TO.fullmatch(sentence[run[0].end:run[1].start]))
                for position, claim in enumerate(run):
                    claim_prefix = sentence[:claim.start]
                    owner = (owner_list[position][2] if parallel_owners else
                             _owner_at(line, start + claim.start, companies))
                    metric = (metric_list[position].group() if parallel_metrics else
                              metrics[-1].group() if metrics else None)
                    year, interval = _period_binding(claim_prefix)
                    if amount_transition:
                        year = amount_interval[position]
                    yield _QuantityBinding(claim, owner, metric, year, interval,
                                           sentence[claim.start:claim.end], sentence)
                index = stop


def _bound_quantity_findings(text: str, evidence: dict[str, Any]) -> list[str]:
    companies = evidence.get("companies") or []
    owners = {c["id"]: _owner_evidence(evidence, i) for i, c in enumerate(companies)}
    findings = []
    for binding in _quantity_bindings(text, companies):
        claim, owner = binding.quantity, binding.owner
        if claim.dimension == '배':
            applies, value = comparison_ratio_value(binding.sentence, claim.start, claim.end, evidence)
            if applies and value is not None and _same_quantity(claim, Quantity('배', value, Decimal(0))):
                continue
        if owner is None and len(owners) == 1:
            owner = next(iter(owners))
        if owner not in owners:
            continue  # Do not assign an unnamed multi-company claim to an owner.
        scoped = owners[owner]
        if not any(_same_quantity(claim, fact) for fact in _evidence_quantities(scoped)):
            findings.append(f"company_quantity_mismatch:{owner}:" + binding.displayed)
            continue
        if claim.dimension != "money" or not binding.year:
            continue
        field = {"매출액": "revenue", "매출": "revenue", "영업이익": "operatingProfit",
                 "영업손익": "operatingProfit", "당기순이익": "netIncome", "당기순손실": "netIncome",
                 "지배주주순이익": "controllingNetIncome", "지배주주순손실": "controllingNetIncome"}.get(binding.metric)
        if field is None:
            continue
        rows = []
        for key in ("financials", "annualFinancials", "quarterlyFinancials"):
            rows.extend(scoped.get(key) or [])
        same_year = [r for r in rows if str(r.get("period", "")).startswith(binding.year)]
        if same_year:
            amounts = []
            for row in same_year:
                fields_to_check = (field, "netIncome") if field == "controllingNetIncome" else ((field, "controllingNetIncome") if field == "netIncome" else (field,))
                for f_name in fields_to_check:
                    raw, value = row.get(f_name + "100M"), row.get(f_name)
                    if raw is not None or value is not None:
                        scale = 10**12 if row.get("unit", "조 원") == "조 원" else 10**8
                        val_dec = _decimal(raw) * 10**8 if raw is not None else _decimal(value) * scale
                        amounts.append(Quantity("money", val_dec, Decimal(0)))
                        amounts.append(Quantity("money", abs(val_dec), Decimal(0)))
            if amounts and not any(_same_quantity(claim, v) for v in amounts):
                findings.append(f"period_metric_mismatch:{owner}:{binding.year}:{field}")
    return findings


def _growth_findings(text: str, evidence: dict[str, Any]) -> list[str]:
    findings = []
    transitions = _annual_transitions(evidence)
    companies = evidence.get("companies") or []
    for binding in _quantity_bindings(text, companies):
        q, metric, pair, owner = binding.quantity, binding.metric, binding.interval, binding.owner
        if q.dimension not in ("%", "%p") or pair is None:
            continue
        if metric not in ("영업이익률", "영업손익", "영업손실", "영업이익", "매출액", "매출"):
            continue
        if metric == "영업이익률" and q.dimension == "%":
            continue  # A margin level is not a growth rate.
        groups = [transitions[owner]] if owner in transitions else list(transitions.values())
        if len(groups) != 1:
            continue  # Do not bind an ambiguous comparison to one company.
        matched = [t for t in groups[0] if (str(t.get("fromPeriod", ""))[:4], str(t.get("toPeriod", ""))[:4]) == pair]
        if not matched:
            continue
        field = ("marginChangePpt" if q.dimension == "%p" else
                 "revenueGrowthRate" if metric.startswith("매출") else "opProfitGrowthRate")
        expected = [t.get(field) for t in matched]
        if not any(v is not None and _same_quantity(q, Quantity(q.dimension, _decimal(v), Decimal(0))) for v in expected):
            findings.append(f"period_growth_mismatch:{owner or 'target'}:{pair[0]}->{pair[1]}:{field}")
    return findings


def _cause_findings(text: str, evidence: dict[str, Any]) -> list[str]:
    return review_operating_causes(text, evidence)


def _valuation_findings(text: str, evidence: dict[str, Any]) -> list[str]:
    return review_valuation_claims(text, evidence)


_EXTRA_KNOWN_COMPANY_NAMES: tuple[str, ...] = (
    "삼성전기", "현대모비스", "한화에어로스페이스", "현대로템", "현대차", "현대자동차", "기아",
    "포스코홀딩스", "LG화학", "코스모신소재", "금양", "엔켐", "피엔티", "나노신소재", "대주전자재료",
    "천보", "솔브레인", "동진쎄미켐", "원익IPS", "주성엔지니어링", "파크시스템스", "고영", "클로봇",
    "뉴로메카", "휴림로봇", "LS마린솔루션", "가온전선", "보성파워텍", "세명전기", "셀트리온", "NAVER", "카카오",
    "한화에너지", "한화솔루션", "SK온", "SK엔무브", "자이글", "성일하이텍", "새빗켐", "더블유씨피", "WCP",
)


def _explore_company_findings(text: str, evidence: dict[str, Any]) -> list[str]:
    intent = evidence.get("_intent") or evidence.get("intent")
    if intent != "explore":
        return []
    companies = evidence.get("companies") or []
    previous_companies = evidence.get("previousCompanies") or []
    findings: list[str] = []

    # 1. Every newly presented company in `companies` must be mentioned in the answer
    for comp in companies[:4]:
        cname = str(comp.get("name") or "").strip()
        if cname and cname.lower() not in text.lower():
            findings.append(f"missing_explore_company:{cname}")

    # 2. Block unverified company names outside `companies` + `previousCompanies` + their background descriptions
    allowed_names = {
        str(c.get("name") or "").strip().lower()
        for c in (list(companies) + list(previous_companies))
        if c.get("name")
    }
    allowed_background = " ".join(
        f"{c.get('name', '')} {c.get('description', '')} {c.get('summary', '')} {c.get('businessSummary', '')} {c.get('SelectReason', '')}"
        for c in (list(companies) + list(previous_companies))
    ).lower()

    from backend.adapters.catalog import COMPANIES_LIST
    from backend.adapters.market_client import COMPANY_NAME_MAP

    candidate_names: list[str] = []
    for c in COMPANIES_LIST:
        if c.get("name"):
            candidate_names.append(str(c["name"]))
    for cname in COMPANY_NAME_MAP.values():
        if cname:
            candidate_names.append(str(cname))
    candidate_names.extend(_EXTRA_KNOWN_COMPANY_NAMES)

    text_lower = text.lower()
    # Sort longest first so '에코프로비엠' is checked before '에코프로'
    seen_checked: set[str] = set()
    for raw_name in sorted(candidate_names, key=len, reverse=True):
        norm = raw_name.strip().lower()
        if not norm or norm in seen_checked or norm in allowed_names:
            continue
        seen_checked.add(norm)
        # Skip if this name is part of an allowed company's name or verified background text
        if any(norm in allowed for allowed in allowed_names) or norm in allowed_background:
            continue
        if norm in ("ls", "spg"):
            pattern = rf"(?<![a-z0-9가-힣]){re.escape(norm)}(?![a-z0-9]|일|전|머|마|네|에|증)"
            if re.search(pattern, text_lower):
                findings.append(f"unverified_explore_company:{raw_name}")
        elif norm in text_lower:
            findings.append(f"unverified_explore_company:{raw_name}")

    return findings


def validate_generated_answer(text: str, evidence: dict[str, Any], *, decisions: dict | None = None) -> list[str]:
    """Return machine-readable rejection reasons; an empty list permits output.

    General prose without financial quantities is not rejected. These checks do
    not certify every qualitative conclusion or every news number's semantics.
    """
    if evidence.get("intentRouting"):
        return validate_intent_route(text)
    if evidence.get("topicPlanning"):
        return validate_topic_plan(text)
    if request := evidence.get("turnPlanning"):
        return validate_turn_plan(text, request)
    if request := evidence.get("groundedDiscoverySelect"):
        accepted, findings = read_grounded_discovery_selection(text, request)
        # Accept valid selections (Partial Acceptance) and intentional empty {"items": []}.
        if accepted or not findings:
            return []
        return findings
    if request := evidence.get("industryNarrative"):
        return read_industry_narrative(text, request)[1]
    if request := evidence.get("industryDiscovery"):
        companies, findings = read_industry_companies(text, request)
        return [] if companies else findings
    if request := evidence.get("marketGeneration"):
        accepted, findings = inspect_market_generation(text, request)
        # A valid card can be used when another card keeps its verified default.
        return [] if accepted else findings
    expected = (quantities(evidence["confirmedNarrative"]) if evidence.get("narrativeKind") == "summary"
                else _evidence_quantities(evidence))
    findings = []
    if re.search(r'(?:선택\s*결과|\{)\s*\{?\s*"actions"\s*:', text):
        findings.append("internal_action_payload")
    if evidence.get("intent") == "evaluate" and len(evidence.get("companies") or []) == 1:
        quote = next(iter((evidence.get("liveQuotes") or {}).values()), {})
        if "종가" in str(quote.get("quoteLabel") or "") and re.search(r"현재가(?:는|가|[:：])?\s*[\d,]+\s*원", text):
            findings.append("closing_price_reported_as_live")
        if re.search(r"(?:높은|낮은)\s*(?:수익성(?:과|·)\s*)?밸류에이션|밸류에이션(?:은|이|가)\s*(?:상대적으로\s*)?(?:높|낮)", text):
            findings.append("valuation_level_without_benchmark")
        for sentence in re.split(r"\n|(?<=[다요])\.\s*", text):
            if (re.search(r"제공되지\s*않|자료가\s*없|확인되지\s*않|미확인|누락", sentence)
                    and not re.search(r"추이|과거|전년|평균|별도\s*기간", sentence)):
                for key, label in {"roe": r"ROE|자기자본이익률", "debtRatio": r"부채비율", "marketCap": r"시가총액|시총"}.items():
                    if quote.get(key) not in (None, "", "-", "N/A") and re.search(label, sentence, re.I):
                        findings.append(f"available_metric_reported_missing:{key}")
    if decisions and evidence.get("narrativeKind") == "news":
        by_id = {source.get("sourceId"): source for source in evidence.get("news") or []}
        for item in decisions.get("newsCards") or []:
            source = by_id.get(item["sourceId"]) or {}
            reference = " ".join(filter(None, (source.get("summary"), source.get("context"))))
            facts = quantities(reference)
            if any(not any(_same_quantity(claim, fact) for fact in facts) for claim in quantities(item["summary"])):
                findings.append("news_quantity_not_in_attributed_article")
    if (evidence.get("narrativeKind") == "news" and evidence.get("newsSectionLimit", 2) > 1 and len(evidence.get("companies") or []) > 1
            and any(article.get("companyName") and article["companyName"] not in text for article in evidence.get("news") or [])):
        findings.append("missing_news_company")
    if evidence.get("narrativeKind") and re.search(r"https?\s*:|(?:[a-z0-9-]+\.)+[a-z]{2,}", text, re.I):
        findings.append("narrative_external_link")
    if (
        evidence.get("intent") == "concept"
        and (evidence.get("answerRequirements") or {}).get("conceptTask") == "example"
        and not evidence.get("companies")
        and re.search(r"가상|예를\s*들|예시", text)
    ):
        for example in approved_valuation_examples(evidence.get("conceptInfo") or {}):
            expected.extend(quantities(example))
    if limit := evidence.get("narrativeLineLimit"):
        if sum(bool(line.strip()) for line in text.splitlines()) > limit:
            findings.append("narrative_line_limit")
    for claim in quantities(text):
        approved_ratio = False
        if claim.dimension == '배':
            applies, value = comparison_ratio_value(text, claim.start, claim.end, evidence)
            if applies:
                approved_ratio = value is not None and _same_quantity(claim, Quantity('배', value, Decimal(0)))
                if not approved_ratio:
                    findings.append('company_ratio_mismatch:' + text[claim.start:claim.end].strip())
        if not approved_ratio and not any(_same_quantity(claim, fact) for fact in expected):
            findings.append("unsupported_quantity:" + text[claim.start:claim.end].strip())
    findings.extend(_growth_findings(text, evidence))
    findings.extend(_bound_quantity_findings(text, evidence))
    findings.extend(_cause_findings(text, evidence))
    findings.extend(_valuation_findings(text, evidence))
    findings.extend(_explore_company_findings(text, evidence))
    return list(dict.fromkeys(findings))
