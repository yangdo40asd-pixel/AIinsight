"""Small, data-backed presentation policies shared by normal and fallback replies."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import re
from typing import Any
from backend.llm.causal_evidence import supported_profit_causes
from backend.llm.answer_validation import validate_generated_answer
from backend.services.answer_presentation import build_answer_sections, summary_candidates
from backend.services.financial_periods import requested_periods, row_matches_period, period_type
from backend.services.financial_service import calculate_interval_summary


def _amount(row: dict[str, Any], metric: str) -> Decimal | None:
    value = row.get(metric + '100M')
    if value is None:
        value = row.get(metric)
        if value is not None:
            scales = {'조 원': Decimal(10000), '억 원': Decimal(1), '억원': Decimal(1), '원': Decimal('0.00000001')}
            value = Decimal(str(value)) * scales.get(row.get('unit'), Decimal(1))
    try:
        number = Decimal(str(value)) if value is not None else None
        return number if number is not None and number.is_finite() else None
    except InvalidOperation:
        return None


def _selected_transition(summary: dict[str, Any], message: str,
                         rows: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    transitions = list(summary.get('periodTransitions') or [])
    requested = requested_periods(message)
    rows = rows or []

    def matches(period: Any, target: str) -> bool:
        candidates = [row for row in rows if row.get('period') == period] or [{'period': period}]
        return any(row_matches_period(row, target) and ('Q' in target or period_type(row) != 'quarter')
                   for row in candidates)

    if len(requested) >= 2:
        choices = transitions + ([summary['multiYearTransition']] if summary.get('multiYearTransition') else [])
        selected = next((transition for transition in choices
                         if matches(transition.get('fromPeriod'), requested[-2])
                         and matches(transition.get('toPeriod'), requested[-1])), None)
        if selected:
            return selected
        starts = [row for row in rows if matches(row.get('period'), requested[-2])]
        ends = [row for row in rows if matches(row.get('period'), requested[-1])]
        if len(starts) == len(ends) == 1:
            before, after = starts[0], ends[0]
            if (before.get('basis', 'UNKNOWN') == after.get('basis', 'UNKNOWN')
                    and period_type(before) == period_type(after)
                    and before.get('currency', 'KRW') == after.get('currency', 'KRW')):
                return calculate_interval_summary(before, after)['periodTransitions'][0]
        return None
    if requested:
        return next((transition for transition in reversed(transitions)
                     if matches(transition.get('toPeriod'), requested[-1])), None)
    return transitions[-1] if transitions else None


def explain_profit_change(evidence: dict[str, Any], message: str = '') -> str:
    companies = evidence.get('companies') or []
    name = companies[0]['name'] if companies else '이 기업'
    rows = [r for r in evidence.get('financials', [])
            if str(r.get('isConsensus', '')).upper() not in {'Y', 'TRUE', '1'}
            and str(r.get('kind', '')).lower() not in {'estimate', 'estimated', 'consensus', 'forecast'}
            and '(E)' not in str(r.get('period', '')).upper()]
    rows.sort(key=lambda r: tuple(int(v) for v in re.findall(r'\d+', str(r.get('period', '')))))
    summary = evidence.get('financialSummary') or {}
    transition = _selected_transition(summary, message, rows)
    if len(rows) < 2 or not transition:
        return f'{name}의 영업이익 변화를 설명하려면 비교할 두 기간의 실적이 필요합니다.'
    before = next((r for r in rows if r['period'] == transition['fromPeriod']), None)
    after = next((r for r in rows if r['period'] == transition['toPeriod']), None)
    if not before or not after:
        return f'{name}의 요청 기간에 맞는 비교 자료를 확인하지 못했습니다.'
    op_before, op_after = (_amount(r, 'operatingProfit') for r in (before, after))
    rev_before, rev_after = (_amount(r, 'revenue') for r in (before, after))
    if op_before is None or op_after is None:
        return f'{name}의 비교 기간 영업이익을 확인하지 못했습니다.'
    if op_before < 0 < op_after:
        change = '영업손실에서 영업흑자로 전환했습니다'
    elif op_before > 0 > op_after:
        change = '영업흑자에서 영업손실로 전환했습니다'
    elif op_after < 0:
        change = '영업손실이 줄었습니다' if op_after > op_before else '영업손실이 커졌습니다' if op_after < op_before else '영업손실이 같은 수준입니다'
    else:
        change = '영업이익이 늘었습니다' if op_after > op_before else '영업이익이 줄었습니다' if op_after < op_before else '영업이익이 같은 수준입니다'
    lead = f"{name}는 {before['period']} 대비 {after['period']}에 {change}."
    explanations = []
    if rev_before is not None and rev_after is not None:
        explanations.append('매출은 ' + ('늘었고' if rev_after > rev_before else '줄었고' if rev_after < rev_before else '같은 수준이고'))
    margin_before, margin_after = before.get('operatingMargin'), after.get('operatingMargin')
    if margin_before is not None and margin_after is not None:
        direction = '높아졌습니다' if margin_after > margin_before else '낮아졌습니다' if margin_after < margin_before else '같은 수준입니다'
        explanations.append(f'매출에서 영업이익으로 남는 비중은 {margin_before}%에서 {margin_after}%로 {direction}')
    detail = transition.get('summaryText', '')
    paragraphs = [lead]
    if explanations:
        explanation = ' '.join(explanations)
        if len(explanations) == 1 and explanation.startswith('매출은 '):
            explanation = explanation.replace('늘었고', '늘었습니다').replace('줄었고', '줄었습니다').replace('같은 수준이고', '같은 수준입니다')
        paragraphs.append(explanation + '.')
    if detail and detail != '데이터 없음':
        paragraphs.append(detail)
    for cause in supported_profit_causes(evidence, message):
        attribution = '관련 보도에 따르면' if cause['sourceKind'] == 'news' else '회사 설명에 따르면'
        paragraphs.append(f"{attribution} {cause['text']}")
    return '\n\n'.join(paragraphs)


def uses_calculated_profit_explanation(message: str, intent: str, evidence: dict[str, Any]) -> bool:
    return (intent in {'analyze', 'evaluate'} and bool(evidence.get('financials'))
            and any(word in message for word in ['왜', '이유', '원인', '변했', '변화', '증가한', '급증', '감소한'])
            and any(word in message for word in ['영업이익', '실적', '이익', '매출', '수익']))


def requested_summary_lines(message: str) -> int:
    for text, count in [('한 줄', 1), ('한줄', 1), ('한 문장', 1), ('두 줄', 2), ('두줄', 2), ('세 줄', 3), ('세줄', 3)]:
        if text in message:
            return count
    numeric = re.search(r'([1-5])\s*줄', message)
    return int(numeric.group(1)) if numeric else 3


def _summary_number(summary: dict[str, Any], key: str) -> Decimal | None:
    try:
        value = Decimal(str(summary[key]))
        return value if value.is_finite() else None
    except (KeyError, InvalidOperation, ValueError):
        return None


def _profit_direction(summary: dict[str, Any]) -> str | None:
    text = summary.get('opProfitStatusText')
    known = {'흑자 전환': '영업손실에서 흑자로 전환했습니다', '적자 전환': '영업흑자에서 손실로 전환했습니다',
             '적자 축소': '영업손실이 줄었습니다', '적자 확대': '영업손실이 커졌습니다', '적자 규모 동일': '영업손실이 같은 수준입니다'}
    if text in known:
        return known[text]
    growth = _summary_number(summary, 'opProfitGrowthRate')
    if growth is None:
        return None
    return '영업이익이 늘었습니다' if growth > 0 else '영업이익이 줄었습니다' if growth < 0 else '영업이익이 같은 수준입니다'


def _comparison_summary(message: str, evidence: dict[str, Any], comparison: dict[str, Any]) -> str:
    """Summarize the approved selection, never the primary company's latest row."""
    if comparison.get('comparable') is False:
        return comparison.get('summary') or '동일 기준의 비교 자료를 확인하지 못했습니다.'
    selection = comparison.get('selection') or {}
    summaries = comparison.get('financialSummaries') or {}
    ids = [comparison.get('company1Id'), comparison.get('company2Id')]
    names = [comparison.get('company1Name'), comparison.get('company2Name')]
    if not selection or not all(company_id in summaries for company_id in ids):
        # Older saved results have no selected summaries. Their comparison text
        # remains authoritative; do not manufacture a primary-company interval.
        prior = str(evidence.get('previousAnswer') or comparison.get('summary') or '').strip()
        sections = evidence.get('previousSections') or build_answer_sections(prior, 'compare')
        safe = [candidate for candidate in summary_candidates(prior, sections)
                if not validate_generated_answer(candidate, evidence)]
        return '\n'.join(safe[:requested_summary_lines(message)]) if safe else comparison.get('summary') or '비교 요약 자료가 없습니다.'
    first, second = (summaries[company_id] for company_id in ids)
    target, origin = selection.get('toPeriod'), selection.get('fromPeriod')
    if (not target or any(summary.get('latestPeriod') != target for summary in (first, second))
            or (origin and any(summary.get('prevPeriod') != origin for summary in (first, second)))):
        return '선택된 비교 기간과 일치하는 두 기업의 요약 자료를 확인하지 못했습니다.'
    names = [name or next((c.get('name') for c in evidence.get('companies') or [] if c.get('id') == company_id), company_id)
             for name, company_id in zip(names, ids)]
    revenues = [_summary_number(summary, 'latestRevenue100M') for summary in (first, second)]
    margins = [_summary_number(summary, 'latestOperatingMargin') for summary in (first, second)]
    basis = {'CFS': '연결', 'OFS': '별도'}.get(selection.get('basis'), '회계 기준 미확인')
    kind = {'annual': '연간', 'quarter': '분기'}.get(selection.get('periodType'), '해당 기간')
    scope = f'{target} {kind}·{basis} 기준'
    differences = []
    if all(value is not None for value in revenues):
        differences.append(f'매출 규모는 {names[0] if revenues[0] > revenues[1] else names[1]}가 더 크고' if revenues[0] != revenues[1] else '두 기업의 매출 규모는 같고')
    if all(value is not None for value in margins):
        differences.append(f'영업이익률은 {names[0] if margins[0] > margins[1] else names[1]}가 더 높습니다' if margins[0] != margins[1] else '영업이익률도 같습니다')
    candidates = [f"{scope}으로 보면 " + ' '.join(differences).replace('크고', '큽니다').replace('같고', '같습니다') + '.'
                  if len(differences) == 1 else f"{scope}으로 보면 " + ' '.join(differences) + '.'] if differences else [comparison.get('summary') or f'{scope}의 두 기업을 비교했습니다.']
    values = []
    if all(summary.get('latestRevenueFormatted') for summary in (first, second)):
        values.append('매출은 ' + ', '.join(f"{name} {summary['latestRevenueFormatted']}" for name, summary in zip(names, (first, second))))
    if all(value is not None for value in margins):
        values.append('영업이익률은 ' + ', '.join(f'{name} {format(value.normalize(), "f")}%' for name, value in zip(names, margins)))
    if values:
        candidates.append('이며 '.join(values) + '입니다.')
    if origin and comparison.get('growthComparable'):
        directions = [_profit_direction(summary) for summary in (first, second)]
        if all(directions):
            candidates.append(f'{origin} → {target} 구간에서 ' + ' '.join(f'{name}는 {direction}.' for name, direction in zip(names, directions)))
    safe = [candidate for candidate in candidates if not validate_generated_answer(candidate, evidence)]
    return '\n'.join(safe[:requested_summary_lines(message)]) if safe else comparison.get('summary') or '비교 요약 자료가 없습니다.'


def summarize_previous_answer(message: str, evidence: dict[str, Any]) -> str:
    comparison = evidence.get('comparison')
    if isinstance(comparison, dict) and comparison:
        return _comparison_summary(message, evidence, comparison)

    target_lines = requested_summary_lines(message)
    companies = evidence.get('companies') or []
    live_quotes = evidence.get('liveQuotes') or {}
    summary = evidence.get('financialSummary') or {}
    news = evidence.get('news') or []

    # 계획06 D03: When summarizing a single company with live market data into 3 lines,
    # provide a non-overlapping 3-part summary ([시세 · 밸류에이션], [핵심 실적 추이], [최근 이슈 · 점검점]).
    if target_lines == 3 and len(companies) == 1 and live_quotes and summary.get('latestPeriod') not in (None, '', '-'):
        c0 = companies[0]
        cname = c0.get('name', '해당 기업')
        q0 = live_quotes.get(c0.get('id')) or next(iter(live_quotes.values()), {})
        q_avail = bool(q0.get('quoteAvailable', q0.get('currentPrice') not in (None, '', '-', '0')))
        price_str = f"현재가 {q0['currentPrice']}원({q0.get('changeRate', '-')})" if q_avail else "현재가 미확인"
        per_str = q0.get('perDisplay') or q0.get('per', '-')
        line1 = (
            f"• [시세 · 밸류에이션] {cname}: {price_str}, 시가총액 {q0.get('marketCap', '-')}, "
            f"외국인 지분율 {q0.get('foreignRate', '-')}, PER {per_str} · PBR {q0.get('pbr', '-')} · ROE {q0.get('roe', '-')}"
        )
        rev_gr = summary.get('revenueGrowthRate')
        rev_gr_txt = f"({summary.get('prevPeriod')} 대비 {'+' if rev_gr > 0 else ''}{rev_gr}%)" if summary.get('revenueGrowthAvailable') and rev_gr is not None else ""
        op_status = summary.get('opProfitStatusText', '-')
        op_gr_txt = f"({summary.get('prevPeriod')} 대비 {op_status})" if summary.get('prevPeriod') not in (None, '', '-') and op_status != '-' else ""
        line2 = (
            f"• [핵심 실적 추이] {summary['latestPeriod']} 기준 매출액 {summary.get('latestRevenueFormatted', '-')}{rev_gr_txt}, "
            f"영업이익 {summary.get('latestOperatingProfitFormatted', '-')}{op_gr_txt}, 영업이익률 {summary.get('latestOperatingMargin', '-')}%"
        )
        if news:
            n0 = news[0]
            line3 = f"• [최근 이슈 · 점검점] 최근 주요 보도({n0.get('date', '-')}): {n0.get('title', '')} — 실적 모멘텀 및 부채비율({q0.get('debtRatio', '-')}) 추이 함께 점검"
        else:
            line3 = f"• [재무 안정성 · 점검점] 부채비율 {q0.get('debtRatio', '-')}, ROE {q0.get('roe', '-')}로 수익성 추이와 밸류에이션 정합성을 함께 점검"
        return "\n".join([line1, line2, line3])

    previous = str(evidence.get('previousAnswer') or '').strip()
    if previous:
        sections = evidence.get('previousSections') or build_answer_sections(previous, 'analyze')
        if any(section.get('role') == 'financials' for section in sections) and (evidence.get('financialSummary') or {}).get('periodTransitions'):
            # Derive meaning from the same requested interval, not a repeated
            # first numeric sentence or the latest unrelated interval.
            computed = explain_profit_change(evidence, evidence.get('previousQuestion', '')).split('\n\n')
            if len(computed) > 1:
                sections = [dict(section, text=computed[1]) if section.get('role') == 'financials' else section
                            for section in sections]
                transition = _selected_transition(evidence['financialSummary'], evidence.get('previousQuestion', ''), evidence.get('financials') or []) or {}
                before, after = transition.get('revenueFromFormatted'), transition.get('revenueToFormatted')
                if before and after and before in previous and after in previous:
                    sections.append({'role': 'context', 'text': f'같은 기간 매출은 {before}에서 {after}으로 변했습니다.'})
        candidates = summary_candidates(previous, sections)
        safe = [candidate for candidate in candidates if not validate_generated_answer(candidate, evidence)]
        if safe:
            return '\n'.join(safe[:target_lines])
        if (evidence.get('financialSummary') or {}).get('periodTransitions'):
            return '\n'.join(summary_candidates(explain_profit_change(evidence), [])[:target_lines])
    comparison = evidence.get('comparison')
    if comparison and not comparison.get('comparable', True):
        return comparison['summary']
    return summary.get('trendSummary') or '요약할 앞선 답변이 없습니다. 궁금한 기업이나 주제를 먼저 질문해 주세요.'
