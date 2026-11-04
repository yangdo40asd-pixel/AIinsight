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

NUMBER = r"[-+−]?\d[\d,]*(?:\.\d+)?"
QUANTITY = re.compile(
    rf"(?P<number>{NUMBER})\s*(?:(?P<money>조|억|만)\s*원?|(?P<won>원)|(?P<ratio>%p|%|배))"
)
COMPOUND = re.compile(rf"(?P<large>{NUMBER})\s*조\s*(?P<small>{NUMBER})\s*억\s*원?")
METRIC = re.compile(r"영업이익률|영업손익|영업손실|영업이익|당기순이익|매출액|매출|시가총액|현재가|주가|PER|PBR|EPS|BPS|ROE", re.I)
YEARS = re.compile(r"20\d{2}")
CAUSE = re.compile(r"때문|덕분|영향으로|견인|이끌|원인|기인")
OPERATING_CAUSES = re.compile(
    r"공급망\s*최적화|공정\s*미세화|자동화|원가\s*절감|비용\s*절감|"
    r"생산\s*효율|생산량\s*확대|파운드리\s*수주|HBM\w*[^\n,.。]{0,18}비중\s*확대"
)
NUMERIC_EVIDENCE_FIELDS = (
    "financials", "annualFinancials", "quarterlyFinancials", "peerFinancials",
    "financialSummary", "peerFinancialSummary", "liveQuotes", "news", "sources",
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


def _evidence_quantities(evidence: dict[str, Any]) -> list[Quantity]:
    # Company catalogue descriptions and a previous generated answer are not
    # fresh numerical evidence. Only collected records and computed summaries
    # may authorise a generated quantity.
    trusted = {key: evidence[key] for key in NUMERIC_EVIDENCE_FIELDS if key in evidence}
    expected = [q for text in _strings(trusted) for q in quantities(text)]
    for key in ("financials", "annualFinancials", "quarterlyFinancials", "peerFinancials"):
        for row in evidence.get(key) or []:
            scale = Decimal(10**12 if row.get("unit", "조 원") == "조 원" else 10**8)
            for metric in ("revenue", "operatingProfit", "netIncome"):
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
    return result


def _bound_quantity_findings(text: str, evidence: dict[str, Any]) -> list[str]:
    companies = evidence.get("companies") or []
    owners = {c["id"]: _owner_evidence(evidence, i) for i, c in enumerate(companies)}
    findings = []
    for line in text.splitlines():
        for claim in quantities(line):
            prefix = line[:claim.start]
            owner = _owner_at(line, claim.start, companies)
            if owner not in owners or "각각" in prefix:
                continue  # Shared comparison clauses have no unambiguous owner.
            scoped = owners[owner]
            if not any(_same_quantity(claim, fact) for fact in _evidence_quantities(scoped)):
                findings.append(f"company_quantity_mismatch:{owner}:" + line[claim.start:claim.end])
                continue
            metrics = list(METRIC.finditer(prefix))
            years = YEARS.findall(prefix)
            if claim.dimension != "money" or not metrics or not years:
                continue
            field = {"매출액": "revenue", "매출": "revenue", "영업이익": "operatingProfit",
                     "영업손익": "operatingProfit", "당기순이익": "netIncome"}.get(metrics[-1].group())
            if field is None:
                continue
            rows = []
            for key in ("financials", "annualFinancials", "quarterlyFinancials"):
                rows.extend(scoped.get(key) or [])
            same_year = [r for r in rows if str(r.get("period", "")).startswith(years[-1])]
            if same_year:
                amounts = []
                for row in same_year:
                    raw, value = row.get(field + "100M"), row.get(field)
                    if raw is not None or value is not None:
                        scale = 10**12 if row.get("unit", "조 원") == "조 원" else 10**8
                        amounts.append(Quantity("money", _decimal(raw) * 10**8 if raw is not None else _decimal(value) * scale, Decimal(0)))
                if amounts and not any(_same_quantity(claim, v) for v in amounts):
                    findings.append(f"period_metric_mismatch:{owner}:{years[-1]}:{field}")
    return findings


def _growth_findings(text: str, evidence: dict[str, Any]) -> list[str]:
    findings = []
    transitions = _annual_transitions(evidence)
    companies = evidence.get("companies") or []
    for line in text.splitlines():
        for q in quantities(line):
            if q.dimension not in ("%", "%p"):
                continue
            prefix = line[:q.start]
            metric_matches = list(METRIC.finditer(prefix))
            years = YEARS.findall(prefix)
            if len(years) < 2 or not metric_matches:
                continue
            metric = metric_matches[-1].group()
            if metric not in ("영업이익률", "영업손익", "영업손실", "영업이익", "매출액", "매출"):
                continue
            if metric == "영업이익률" and q.dimension == "%":
                continue  # A margin level is not a growth rate.
            owner = _owner_at(line, q.start, companies)
            groups = [transitions[owner]] if owner in transitions else list(transitions.values())
            if len(groups) != 1:
                continue  # Do not bind an ambiguous comparison to one company.
            pair = tuple(years[-2:])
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
    findings = []
    sources = evidence.get("news") or []
    companies = evidence.get("companies") or []
    for sentence in re.split(r"[\n。]|(?<=[다요])\.(?:\s|$)", text):
        cause = OPERATING_CAUSES.search(sentence)
        if not cause or not CAUSE.search(sentence):
            continue
        # Questions, explicitly unverified possibilities and stated limits do
        # not assert a business cause. Keep these useful explanations available.
        if re.search(r"확인.{0,12}(필요|어렵|않|못)|단정.{0,6}(않|못)|가능성|가설|수\s*있", sentence):
            continue
        owner = _owner_at(sentence, len(sentence), companies)
        company = next((c for c in companies if c.get("id") == owner), None)
        normalized_claim = re.sub(r"\s+", "", sentence).strip("• -")
        supported = False
        for source in sources:
            if company and source.get("companyName") not in (None, "", company.get("name")):
                continue
            source_text = str(source.get("title", "")) + " " + str(source.get("summary", ""))
            # Exact source statement is acceptable as a reported cause. Mere
            # co-occurrence of 'HBM' or 'automation' is not evidence of causation.
            if CAUSE.search(source_text) and normalized_claim in re.sub(r"\s+", "", source_text):
                supported = True
                break
        if not supported:
            findings.append("unsupported_operating_cause:" + re.sub(r"\s+", "", cause.group()))
    return findings


def _valuation_findings(text: str, evidence: dict[str, Any]) -> list[str]:
    findings = []
    for sentence in re.split(r"[\n。]|(?<=[다요])\.(?:\s|$)", text):
        if re.search(r"단정.{0,10}(않|못|어렵)|판단.{0,10}(않|못|어렵)|아닙|아니|"
                     r"뜻.{0,10}않|의미.{0,10}않|확인.{0,10}필요|(?:할|볼)\s*수\s*없", sentence):
            continue
        if re.search(r"(?:매수|매도).{0,12}(권장|추천)|보수적\s*매수|매도\s*후\s*추적", sentence):
            findings.append("trade_recommendation")
        # The current evidence contract has price ratios, not independently
        # established fair values or industry-average benchmarks. Describing
        # a lower multiple remains allowed; declaring mispricing does not.
        if re.search(r"(?:저평가|고평가|과대평가|투자\s*매력도가?\s*높)", sentence):
            findings.append("unsupported_valuation_conclusion")
        if re.search(r"(?:PER|PBR).{0,30}평균\s*수준", sentence, re.I):
            findings.append("unsupported_valuation_average")
        if re.search(
            r"(?:PER|PBR|주가수익비율|주가순자산비율).{0,90}"
            r"(?:안정적(?:인)?\s*수준|합리적(?:인)?\s*가격|매력적(?:인)?\s*가격)",
            sentence, re.I,
        ):
            findings.append("unsupported_valuation_assessment")
    return findings


def validate_generated_answer(text: str, evidence: dict[str, Any]) -> list[str]:
    """Return machine-readable rejection reasons; an empty list permits output.

    General prose without financial quantities is not rejected. These checks do
    not certify every qualitative conclusion or every news number's semantics.
    """
    expected = _evidence_quantities(evidence)
    findings = []
    for claim in quantities(text):
        if not any(_same_quantity(claim, fact) for fact in expected):
            findings.append("unsupported_quantity:" + text[claim.start:claim.end].strip())
    findings.extend(_growth_findings(text, evidence))
    findings.extend(_bound_quantity_findings(text, evidence))
    findings.extend(_cause_findings(text, evidence))
    findings.extend(_valuation_findings(text, evidence))
    return list(dict.fromkeys(findings))
