"""Bind monetary company ratios to selected source rows, never to a global number."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import re
from typing import Any

from backend.services.finance.financial_periods import requested_periods, row_matches_period
from backend.services.finance.financial_service import _comparison_values, _is_confirmed, _period_type


_METRIC = re.compile(r'영업이익률|영업손익|영업손실|영업이익|매출액|매출|PER|PBR|ROE|EPS|BPS', re.I)
_FIELDS = {'매출': 'revenue', '매출액': 'revenue', '영업이익': 'operatingProfit',
           '영업손익': 'operatingProfit', '영업손실': 'operatingProfit'}
_SOURCE_PATH = re.compile(r'^\$\.(financials|peerFinancials)\[(\d+)\]\.(revenue100M|operatingProfit100M|revenue|operatingProfit)$')


def _positive(value: Any) -> Decimal | None:
    try:
        result = Decimal(str(value))
        return result if result.is_finite() and result > 0 else None
    except (InvalidOperation, ValueError):
        return None


def _source_matches(source: Any, company_id: str, metric: str, fact: dict, evidence: dict) -> bool:
    if not isinstance(source, dict):
        return False
    path = _SOURCE_PATH.fullmatch(str(source.get('fieldPath', '')))
    companies = evidence.get('companies') or []
    owners = {company['id']: index for index, company in enumerate(companies[:2])}
    if not path or company_id not in owners:
        return False
    expected_series = 'financials' if owners[company_id] == 0 else 'peerFinancials'
    rows = evidence.get(path[1]) or []
    index = int(path[2])
    if path[1] != expected_series or index >= len(rows):
        return False
    row = rows[index]
    expected_field = metric + '100M' if row.get(metric + '100M') is not None else metric
    if (path[3] != expected_field or row.get('sourceId') != source.get('sourceId')
            or row.get('companyId') not in (None, '', company_id)
            or str(row.get('period', '')).strip() != fact['period'] or row.get('basis') != fact['basis']
            or _period_type(row) != fact['periodType'] or row.get('currency', 'KRW') != fact['currency']
            or not _is_confirmed(row)):
        return False
    amount = _positive(source.get('amount100M'))
    actual = _comparison_values(row)[0 if metric == 'revenue' else 1]
    return amount is not None and actual is not None and actual.is_finite() and actual == amount


def _facts(evidence: dict) -> list[dict]:
    comparison = evidence.get('comparison') or {}
    if not isinstance(comparison, dict) or comparison.get('comparable') is not True:
        return []
    selection = comparison.get('selection') or {}
    if (not isinstance(selection, dict) or selection.get('basis') not in {'CFS', 'OFS'}
            or selection.get('periodType') not in {'annual', 'quarter'}
            or not selection.get('toPeriod') or not re.fullmatch(r'[A-Z]{3}', str(selection.get('currency', '')))):
        return []
    result = []
    for fact in comparison.get('derivedFacts') or []:
        if (not isinstance(fact, dict) or fact.get('kind') != 'company_amount_ratio'
                or fact.get('metric') not in {'revenue', 'operatingProfit'}
                or fact.get('numeratorCompanyId') == fact.get('denominatorCompanyId')
                or any(fact.get(key) != selection.get('toPeriod' if key == 'period' else key)
                       for key in ('period', 'basis', 'periodType', 'currency'))):
            continue
        if not all(_source_matches(fact.get(role), fact.get(role + 'CompanyId'), fact['metric'], fact, evidence)
                   for role in ('numerator', 'denominator')):
            continue
        numerator, denominator, value = (_positive(fact['numerator'].get('amount100M')),
                                         _positive(fact['denominator'].get('amount100M')), _positive(fact.get('value')))
        if numerator is not None and denominator is not None and value == numerator / denominator:
            result.append(fact)
    return result


def _continued_subject(prefix: str, previous: list, evidence: dict) -> str | None:
    """Inherit one explicit subject only into a second, tightly bounded clause."""
    if len(previous) != 1:
        return None
    earlier = previous[0]
    applicable, value = comparison_ratio_value(prefix, earlier.start(), earlier.end(), evidence)
    if not applicable or value is None:
        return None
    anchor, continuation = prefix[:earlier.start()], prefix[earlier.end():]
    subjects = []
    company_mentions = []
    for company in evidence.get('companies') or []:
        name = company.get('name')
        if not name:
            continue
        company_mentions.extend((m.start(), company['id']) for m in re.finditer(re.escape(name), anchor, re.I))
        pattern = (re.escape(name) + r'\s*(?:의\s*)?(?:매출액|매출|영업손익|영업손실|영업이익)\s*'
                   r'(?:은|는|이|가)\s*')
        subjects.extend((m.start(), company['id'], name) for m in re.finditer(pattern, anchor, re.I))
    company_mentions.sort()
    if (len(subjects) != 1 or len({owner for _, owner in company_mentions}) != 2
            or not company_mentions or company_mentions[0][1] != subjects[0][1]):
        return None
    subject_id, subject_name = subjects[0][1:]
    denominator = next(owner for _, owner in company_mentions if owner != subject_id)
    company = next(c for c in evidence['companies'] if c['id'] == denominator)
    # A new subject, date, metric list or third company cannot be smuggled into
    # this continuation. Its denominator must remain explicit and unchanged.
    pattern = (r'\s*(?:에\s*달하며|이며|이고)\s*,\s*'
               r'(?:매출액|매출|영업손익|영업손실|영업이익)\s*(?:도|은|는|이|가)\s*'
               + re.escape(company['name']) + r'\s*(?:보다|대비|에\s*비해)\s*(?:약|대략)?\s*')
    if not re.fullmatch(pattern, continuation, re.I):
        return None
    return subject_name + ' ' + continuation


def comparison_ratio_value(text: str, start: int, end: int, evidence: dict) -> tuple[bool, Decimal | None]:
    """Return (financial ratio claim, verified value) for bounded Korean forms.

    Supports "A 매출은 B보다 X배", "A 매출은 B의 X배", and
    "B보다 A 매출이 X배". Missing dates refer only to the current selection.
    An explicit incompatible metric, period or basis never receives an exemption.
    """
    left, right = 0, len(text)
    for boundary in re.finditer(r'[\n。!?！？]|(?<!\d)\.(?=\s|$)', text):
        if boundary.end() <= start:
            left = boundary.end()
        elif boundary.start() >= end:
            right = boundary.start()
            break
    sentence, prefix = text[left:right], text[left:start]
    # A second clause may omit the one explicit subject from a valid first
    # comparison; arbitrary earlier multiples/shared metric lists stay unbound.
    previous = list(re.finditer(r'[-+−]?\d[\d,]*(?:\.\d+)?\s*배', prefix))
    if previous:
        prefix = _continued_subject(prefix, previous, evidence) or prefix[previous[-1].end():]
    mentions = sorted((m.start(), m.end(), company['id'])
                      for company in evidence.get('companies') or [] if company.get('name')
                      for m in re.finditer(re.escape(company['name']), prefix, re.I))
    distinct = []
    for mention in reversed(mentions):
        if not distinct or mention[2] != distinct[0][2]:
            distinct.insert(0, mention)
        if len(distinct) == 2:
            break
    metrics = list(_METRIC.finditer(prefix))
    if len(distinct) == 2 and not metrics:
        # "A가 B보다 X배 큰 매출과 영업이익" leaves the multiple's metric
        # unresolved and must not borrow a coincidentally equal quote multiple.
        tail_metrics = _METRIC.findall(text[end:right])
        if len({_FIELDS.get(metric) for metric in tail_metrics} - {None}) > 1:
            return True, None
    if len(distinct) != 2 or not metrics:
        if previous and metrics and _FIELDS.get(metrics[-1].group()) is not None:
            return True, None
        return False, None
    last_metric = metrics[-1].group()
    if last_metric.upper() in {'PER', 'PBR', 'ROE', 'EPS', 'BPS'}:
        return False, None  # These retain the ordinary quote/evidence checks.
    first, second = distinct
    between, after = prefix[first[1]:second[0]], prefix[second[1]:]
    comparative = r'보다|대비|에\s*비해'
    possessive = r'\s*(?:의\s*)?(?:(?:영업이익률|영업손익|영업손실|영업이익|매출액|매출)\s*)?의\s*(?:약|대략)?\s*'
    if re.search(comparative, after) or re.fullmatch(possessive, after):
        numerator, denominator = first[2], second[2]
    elif re.search(comparative, between):
        numerator, denominator = second[2], first[2]
    else:
        return False, None
    metric = _FIELDS.get(last_metric)
    if metric is None or re.search(r'성장률|증감률|증가율|감소율|비중|비율', prefix[metrics[-1].end():]):
        return True, None
    explicit_fields = {_FIELDS.get(match.group()) for match in metrics if match.start() >= first[1]}
    if None in explicit_fields or len(explicit_fields) != 1:
        return True, None
    for fact in _facts(evidence):
        if (fact['numeratorCompanyId'] != numerator or fact['denominatorCompanyId'] != denominator
                or fact['metric'] != metric):
            continue
        periods = requested_periods(sentence)
        if periods and (not row_matches_period({'period': fact['period'], 'periodType': fact['periodType']}, periods[-1])
                        or ('Q' not in periods[-1] and fact['periodType'] != 'annual')):
            continue
        months = re.findall(r'(20\d{2})[./-](0?[1-9]|1[0-2])(?!\d)', sentence)
        if months and re.match(r'20\d{2}[./-]\d{1,2}', fact['period']):
            fact_month = tuple(int(v) for v in re.findall(r'\d+', fact['period'])[:2])
            if tuple(int(v) for v in months[-1]) != fact_month:
                continue
        bases = set()
        if re.search(r'CFS|연결', sentence, re.I): bases.add('CFS')
        if re.search(r'OFS|별도', sentence, re.I): bases.add('OFS')
        if bases and bases != {fact['basis']}:
            continue
        currencies = set(re.findall(r'\b(?:KRW|USD|EUR|JPY|CNY)\b', sentence, re.I))
        if currencies and {value.upper() for value in currencies} != {fact['currency']}:
            continue
        return True, Decimal(fact['value'])
    return True, None
