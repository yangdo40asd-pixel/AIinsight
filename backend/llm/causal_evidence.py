"""Normalize collected causal statements before approving financial explanations.

This bounded, offline review is deliberately separate from financial arithmetic.
Catalogue business descriptions and prior generated answers are not causal facts.
The matcher accepts normalized cause/effect paraphrases, but requires collected
company and performance-period ownership rather than using publication dates.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any


TOPICS = {
    'product_mix': r'고(?:부가(?:가치)?|수익)[^。.!?\n]{0,20}(?:비중|판매)[^。.!?\n]{0,10}(?:확대|증가|상승|개선)|제품\s*믹스\s*개선',
    'supply_diversification': r'공급\s*다변화',
    'demand': r'(?:반도체\s*)?수요\s*(?:증가|확대|회복|지속|성장)',
    'automation': r'자동화',
    'cost_reduction': r'(?:원가|비용)\s*(?:절감|감소|축소)|(?:매출\s*)?원가율\s*(?:하락|감소)',
    'production_efficiency': r'생산\s*효율|수율\s*(?:개선|상승|향상)',
    'sales_volume': r'(?:판매량|출하량|생산량)\s*(?:확대|증가|성장)',
    'selling_price': r'(?:판매\s*가격|판매\s*단가|판가|제품\s*가격)\s*(?:인상|상승|개선)',
    'supply_chain': r'공급망\s*최적화',
    'process_miniaturization': r'공정\s*미세화',
    'foundry_orders': r'파운드리\s*수주',
    'hbm_mix': r'HBM\w*[^。.!?\n]{0,20}비중\s*확대',
    'investment': r'(?:신규\s*)?(?:생산\s*라인|설비|공장)[^。.!?\n]{0,12}(?:투자|증설|도입)',
    'exchange_rate': r'환율\s*(?:상승|하락)|원화\s*(?:약세|강세)',
    'labor_event': r'노동조합|노조|파업',
}
TOPIC_PATTERNS = {name: re.compile(pattern, re.I) for name, pattern in TOPICS.items()}
CAUSAL_LINK = re.compile(r'때문|덕분|힘입|영향|견인|이끌|원인|기인|뒷받침|결과|기여|로\s*인해|에\s*따라|(?:추진|확대|개선|증가|절감|최적화|다변화|실패|중단|철회|지연|축소|감소)(?:으)?로')
METRICS = re.compile(r'영업이익률|수익성|영업이익|영업손익|영업손실|순이익|매출액|매출|실적|수주\s*모멘텀|수주|모멘텀|수치')
METRIC_NAMES = {'영업이익률': 'operating_margin', '수익성': 'operating_margin',
                '영업이익': 'operating_profit', '영업손익': 'operating_profit',
                '영업손실': 'operating_profit', '순이익': 'net_income',
                '매출액': 'revenue', '매출': 'revenue', '실적': 'performance',
                '수주 모멘텀': 'orders', '수주모멘텀': 'orders', '수주': 'orders', '모멘텀': 'business_momentum', '수치': 'performance'}
UP = re.compile(r'증가|늘|개선|높아|상승|성장|확대|흑자\s*전환')
DOWN = re.compile(r'감소|줄|낮아|하락|악화|축소|적자\s*전환')
UNCERTAIN = re.compile(r'가능성|가설|전망|예상|계획|예정|목표|수\s*있|것으로\s*기대')
DEFERRAL = re.compile(r'(?:원인|이유|영향).{0,35}(?:확인.{0,12}(?:필요|어렵|못|없|않)|(?:단정|판단).{0,12}(?:않|못|어렵|없))|근거.{0,15}(?:없|부족)')
NEGATIVE_IMPACT = re.compile(r'영향.{0,18}(?:미치지\s*않|주지\s*않)|영향(?:이|은|는|도)?\s*(?:(?:전혀|아직|거의)\s*)?(?:없|미미|제한적|크지\s*않)')
ASSERTION = re.compile(r'증가했|증가하였|개선됐|개선되었|개선했|감소했|확대됐|확대되었|지속시|결과로|덕분|때문|해석될|해석할|추정할|기여했')
SCENARIO_CONDITION = re.compile(r'경우|조건|한다면|된다면|발생하면|장기화하면|지속되면|증가하면|감소하면')


@dataclass(frozen=True)
class CausalStatement:
    text: str
    source_id: str
    company_id: str | None
    periods: frozenset[str]
    topics: frozenset[str]
    effects: tuple[tuple[str, str], ...]
    source_kind: str
    conditional: bool


def _sentences(text: str) -> list[str]:
    return [part.strip(' •-*') for part in re.split(r'\n+|(?<=[다요])\.(?:\s|$)|[。!?]', text) if part.strip(' •-*')]


def _claim_segments(sentence: str) -> list[str]:
    """A following caveat does not retract the preceding causal assertion."""
    return [part.strip(' ,') for part in re.split(
        r'(?:으나|지만|더라도)\s*[,，]?\s*|[,，]\s*(?=하지만|다만|그러나|제공된\s*자료|근거)',
        sentence) if part.strip(' ,')]


def _pure_deferral(text: str) -> bool:
    match = DEFERRAL.search(text)
    if not match:
        return False
    # "영향이 없다고 단정할 수 없습니다" states an epistemic limit, not
    # the negative-impact fact. An earlier affirmative clause remains reviewable.
    embedded = re.search(r'(?:없|않|미미|제한적).{0,12}(?:다고|라고|인).{0,8}(?:단정|판단).{0,12}(?:없|못|어렵|않)', text)
    if NEGATIVE_IMPACT.search(text) and not embedded:
        return False
    return not ASSERTION.search(text)


def _period_sequence(text: str, period_type: str = '') -> list[str]:
    found: list[str] = []
    for match in re.finditer(r'(20\d{2})(?:년|[.\-/\s])?\s*(?:([1-4])\s*(?:분기|Q)|Q\s*([1-4]))?', str(text), re.I):
        year, q1, q2 = match.groups()
        quarter = q1 or q2
        if not quarter and period_type.lower() in {'quarter', 'quarterly', '분기'}:
            month = re.search(rf'{year}[.\-/](03|06|09|12)(?:\D|$)', str(text))
            quarter = str(int(month[1]) // 3) if month else '?'
        found.append(year + ('Q' + quarter if quarter else ''))
    return found


def _periods(text: str, period_type: str = '') -> frozenset[str]:
    return frozenset(_period_sequence(text, period_type))


def _company(text: str, companies: list[dict[str, Any]], record: dict[str, Any] | None = None) -> str | None:
    record = record or {}
    by_id = {c['id']: c for c in companies if c.get('id')}
    declared = record.get('companyId') or record.get('company_id')
    declared_name = record.get('companyName') or record.get('company_name')
    mentioned = [c['id'] for c in companies if c.get('name') and c['name'] in text]
    if declared in by_id:
        if declared_name and by_id[declared].get('name') != declared_name:
            return None
        if any(company_id != declared for company_id in mentioned):
            return None
        return declared
    if declared_name:
        owner = next((c['id'] for c in companies if c.get('name') == declared_name), None)
        return owner if not any(company_id != owner for company_id in mentioned) else None
    return mentioned[0] if len(mentioned) == 1 else None


def _effects(text: str) -> tuple[tuple[str, str], ...]:
    effects = []
    for match in METRICS.finditer(text):
        window = text[match.end():match.end() + 30]
        up, down = UP.search(window), DOWN.search(window)
        direction = ('none' if NEGATIVE_IMPACT.search(window) else
                     'increase' if up and (not down or up.start() < down.start()) else
                     'decrease' if down else 'change')
        if match.group() == '영업손실' and direction in {'increase', 'decrease'}:
            direction = 'decrease' if direction == 'increase' else 'increase'
        effects.append((METRIC_NAMES[re.sub(r'\s+', ' ', match.group())], direction))
    return tuple(dict.fromkeys(effects))


def _normalize(text: str, evidence: dict[str, Any], record: dict[str, Any] | None = None,
               source_kind: str = 'generated') -> CausalStatement | None:
    topics = frozenset(name for name, pattern in TOPIC_PATTERNS.items() if pattern.search(text))
    effects = _effects(text)
    # Capture causal links with an unknown business topic too; they cannot be
    # approved merely because they escaped a keyword list.
    if not effects or not CAUSAL_LINK.search(text):
        return None
    record = record or {}
    period_text = ' '.join(str(record.get(key) or '') for key in
                           ('period', 'performancePeriod', 'reportPeriod', 'fiscalPeriod', 'targetPeriod'))
    periods = _periods(period_text, str(record.get('periodType') or '')) if period_text.strip() else _periods(text)
    explicit_text_periods = _periods(text)
    if period_text.strip() and explicit_text_periods and not periods.issubset(explicit_text_periods):
        return None  # Conflicting metadata cannot relabel a different period.
    return CausalStatement(text, str(record.get('sourceId') or record.get('source_id') or ''),
                           _company(text, evidence.get('companies') or [], record), periods,
                           topics, effects, source_kind, bool(UNCERTAIN.search(text) or DEFERRAL.search(text)))


def _collected_statements(evidence: dict[str, Any]) -> list[CausalStatement]:
    sources = {s.get('sourceId'): s for s in evidence.get('sources') or [] if s.get('sourceId')}
    result = []
    seen = set()
    for root in ('causalEvidence', 'news', 'sources'):
        for record in evidence.get(root) or []:
            if not isinstance(record, dict):
                continue
            combined = dict(sources.get(record.get('sourceId')) or {}, **record)
            declared_kind = str(combined.get('sourceKind') or combined.get('type') or '').lower()
            kind = ('official' if declared_kind in {'official', 'disclosure', 'earnings_release', '사업보고서', '공시', '공식자료'}
                    else 'news' if root == 'news' or declared_kind in {'news', 'news_summary', '뉴스'}
                    else 'collected_text')
            # A source descriptor's title/date/URL is provenance, not the
            # content of a filing. Never treat a bare link as reviewed text.
            content = combined.get('text') or combined.get('excerpt') or combined.get('summary') or ''
            if not content:
                continue
            title_periods = _periods(str(combined.get('title') or ''))
            for sentence in _sentences(str(content)):
                normalized = _normalize(sentence, evidence, combined, kind)
                if normalized and not normalized.periods and title_periods:
                    normalized = CausalStatement(normalized.text, normalized.source_id, normalized.company_id,
                                                 title_periods, normalized.topics, normalized.effects,
                                                 normalized.source_kind, normalized.conditional)
                if normalized and normalized.company_id and normalized.topics:
                    key = (normalized.text, normalized.company_id, normalized.periods, normalized.source_id)
                    if key not in seen:
                        seen.add(key)
                        result.append(normalized)
    return result


def _period_matches(claim: frozenset[str], source: frozenset[str]) -> bool:
    if not claim:
        return True
    # Annual and quarterly assertions are different scopes. Publication date
    # is not supplied here as a substitute for performance-period ownership.
    return bool(source) and claim.issubset(source)


def _effect_matches(claim: CausalStatement, source: CausalStatement) -> bool:
    for metric, direction in claim.effects:
        if not any((metric == smetric or metric == 'performance')
                   and (direction == 'change' or direction == sdirection)
                   for smetric, sdirection in source.effects):
            return False
    return True


def _supports(claim: CausalStatement, source: CausalStatement) -> bool:
    return (claim.company_id == source.company_id and bool(claim.topics)
            and claim.topics.issubset(source.topics)
            and _period_matches(claim.periods, source.periods)
            and _effect_matches(claim, source)
            and (claim.conditional or not source.conditional))


def _target_period(evidence: dict[str, Any], message: str = '', company_id: str | None = None) -> frozenset[str]:
    explicit = _period_sequence(message)
    if explicit:
        # Preserve the user's comparison direction rather than sorting years.
        return frozenset({explicit[-1]})
    companies = evidence.get('companies') or []
    index = next((i for i, company in enumerate(companies) if company.get('id') == company_id), 0)
    summary = evidence.get('peerFinancialSummary' if index == 1 else 'financialSummary') or {}
    latest = summary.get('latestPeriod') or summary.get('toPeriod') or ''
    rows = evidence.get('peerFinancials' if index == 1 else 'financials') or []
    row = next((row for row in rows if str(row.get('period')) == str(latest)), {})
    return _periods(str(latest), str(row.get('periodType') or ''))


def _supported_conditional_scenario(claim: CausalStatement, evidence: dict[str, Any]) -> bool:
    """Keep explicit future conditions about a collected event useful.

    A scenario does not establish a past operating cause. Its event premise must
    be present in collected content, not a catalogue or a preceding AI answer.
    """
    if not (claim.conditional and SCENARIO_CONDITION.search(claim.text) and claim.topics):
        return False
    if re.search(r'원인|덕분|때문|결과로|기인|증가했|개선됐|개선되었|감소했', claim.text):
        return False
    for key in ('news', 'causalEvidence'):
        for record in evidence.get(key) or []:
            if not isinstance(record, dict):
                continue
            text = str(record.get('text') or record.get('summary') or '')
            owner = _company(text, evidence.get('companies') or [], record)
            observed_topics = {name for name, pattern in TOPIC_PATTERNS.items() if pattern.search(text)}
            if owner == claim.company_id and claim.topics.issubset(observed_topics):
                return True
    return False


def review_operating_causes(text: str, evidence: dict[str, Any]) -> list[str]:
    """Return bounded causal rejection reasons; never calls a model/network."""
    sources = _collected_statements(evidence)
    companies = evidence.get('companies') or []
    owner = companies[0]['id'] if len(companies) == 1 else None
    findings = []
    for sentence in [part for sentence in _sentences(text) for part in _claim_segments(sentence)]:
        if _pure_deferral(sentence):
            continue
        claim = _normalize(sentence, evidence)
        if not claim:
            continue
        if claim.company_id is None and owner:
            claim = CausalStatement(claim.text, claim.source_id, owner, claim.periods, claim.topics,
                                     claim.effects, claim.source_kind, claim.conditional)
        implicit_period = _target_period(evidence, company_id=claim.company_id)
        matches = [source for source in sources if _supports(claim, source)
                   and (claim.periods or not implicit_period or
                        _period_matches(implicit_period, source.periods) or
                        (not source.periods and re.sub(r'\s+', '', claim.text) == re.sub(r'\s+', '', source.text)))]
        if not matches and _supported_conditional_scenario(claim, evidence):
            continue
        if not matches:
            # Pure accounting descriptions are already checked against the
            # financial table elsewhere; no operating cause was asserted.
            if not claim.topics and re.search(r'매출.{0,15}(?:증가|감소).{0,15}영업이익률', sentence):
                continue
            if (not claim.topics
                    and not any(direction == 'none' for _, direction in claim.effects)
                    and re.search(r'보도|기사|뉴스|증시|코스피|코스닥|투자심리|매도세|최저가|변동성|수급', sentence)):
                continue
            if any(direction == 'none' for _, direction in claim.effects):
                findings.append('unsupported_impact_absence')
            else:
                findings.append('unsupported_operating_cause:' + (','.join(sorted(claim.topics)) or 'unverified_topic'))
        elif re.search(r'공시|회사\s*(?:공식\s*)?발표|공식\s*확인', sentence) and not any(s.source_kind == 'official' for s in matches):
            findings.append('causal_source_scope_overstatement')
    return list(dict.fromkeys(findings))


def supported_profit_causes(evidence: dict[str, Any], message: str = '') -> list[dict[str, Any]]:
    """Return explicit, period-bound collected causes for the active company.

    News statements remain attributed reports; official excerpts are labelled
    separately. The caller must keep that distinction in its presentation.
    """
    companies = evidence.get('companies') or []
    if not companies:
        return []
    target = _target_period(evidence, message, companies[0]['id'])
    if not target:
        return []
    result = []
    for source in _collected_statements(evidence):
        if (source.source_id and source.company_id == companies[0]['id'] and not source.conditional
                and _period_matches(target, source.periods)
                and any(metric in {'operating_profit', 'operating_margin', 'performance'} for metric, _ in source.effects)
                and source.source_kind in {'official', 'news'}):
            result.append({'text': source.text, 'sourceId': source.source_id,
                           'companyId': source.company_id, 'period': sorted(target)[0],
                           'sourceKind': source.source_kind})
    return result
