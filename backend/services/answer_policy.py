"""Small, data-backed presentation policies shared by normal and fallback replies."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import re
from typing import Any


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


def explain_profit_change(evidence: dict[str, Any], message: str = '') -> str:
    companies = evidence.get('companies') or []
    name = companies[0]['name'] if companies else '이 기업'
    rows = [r for r in evidence.get('financials', [])
            if str(r.get('isConsensus', '')).upper() not in {'Y', 'TRUE', '1'}
            and str(r.get('kind', '')).lower() not in {'estimate', 'estimated', 'consensus', 'forecast'}
            and '(E)' not in str(r.get('period', '')).upper()]
    rows.sort(key=lambda r: tuple(int(v) for v in re.findall(r'\d+', str(r.get('period', '')))))
    summary = evidence.get('financialSummary') or {}
    transitions = list(summary.get('periodTransitions') or [])
    years = re.findall(r'20\d{2}', message)
    if len(years) >= 2:
        choices = transitions + ([summary['multiYearTransition']] if summary.get('multiYearTransition') else [])
        transition = next((t for t in choices if str(t.get('fromPeriod', ''))[:4] == years[-2] and str(t.get('toPeriod', ''))[:4] == years[-1]), None)
    else:
        transition = transitions[-1] if transitions else None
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


def summarize_previous_answer(message: str, evidence: dict[str, Any]) -> str:
    previous = str(evidence.get('previousAnswer') or '').strip()
    if previous:
        candidates = re.split(r'\n+|(?<=[.!?])\s+', previous)
        lines = []
        for candidate in candidates:
            candidate = candidate.strip().lstrip('•-* ').strip()
            if candidate and candidate not in lines:
                lines.append(candidate)
        return '\n'.join(lines[:requested_summary_lines(message)])
    comparison = evidence.get('comparison')
    if comparison and not comparison.get('comparable', True):
        return comparison['summary']
    summary = evidence.get('financialSummary') or {}
    return summary.get('trendSummary') or '요약할 앞선 답변이 없습니다. 궁금한 기업이나 주제를 먼저 질문해 주세요.'
