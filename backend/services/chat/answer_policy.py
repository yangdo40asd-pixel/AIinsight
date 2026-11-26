"""Small, data-backed presentation policies shared by normal and fallback replies."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import re
from typing import Any
from backend.adapters.market_client import format_krw_100m
from backend.llm.causal_evidence import supported_profit_causes
from backend.llm.answer_validation import validate_generated_answer
from backend.services.chat.answer_presentation import build_answer_sections, summary_candidates
from backend.services.finance.financial_periods import period_order, period_type, quarter_period, requested_annual_years, requested_periods, row_matches_period
from backend.services.finance.financial_service import calculate_interval_summary
from backend.services.finance.result_data import annual_financial_rows, is_forecast_row


def _amount(row: dict[str, Any], metric: str) -> Decimal | None:
    try:
        raw = row.get(metric + '100M')
        if raw is not None:
            number = Decimal(str(raw))
        elif row.get(metric) is not None:
            scales = {'조 원': Decimal(10000), '억 원': Decimal(1), '억원': Decimal(1), '원': Decimal('0.00000001')}
            number = Decimal(str(row[metric])) * scales.get(row.get('unit'), Decimal(1))
        else:
            return None
        return number if number.is_finite() else None
    except InvalidOperation:
        return None


_BASIS_TEXT = {
    "CFS": ("자회사 포함", "회사가 지배하는 자회사의 실적을 함께 집계한 수치입니다. 이를 연결 실적이라고 합니다."),
    "OFS": ("회사 자체 실적", "해당 회사 자체의 매출과 영업손익을 집계한 수치입니다. 이를 별도 실적이라고 합니다."),
    "UNKNOWN": ("집계 범위 미확인", "자료에서 자회사 포함 여부를 확인하지 못했습니다."),
}


def _annual_period_label(period: str) -> tuple[str, str]:
    match = re.search(r"(20\d{2})(?:[.\-/](0[1-9]|1[0-2]))?", period)
    return (f"{match[1]}년", f"{int(match[2])}월 결산" if match[2] else "") if match else (period, "")


def _performance_values(row: dict[str, Any]) -> tuple[Decimal | None, Decimal | None, Decimal | None]:
    revenue, operating = _amount(row, 'revenue'), _amount(row, 'operatingProfit')
    # Require the same row's usable figures. Missing ratios remain absent.
    margin = operating / revenue * 100 if revenue and revenue > 0 and operating is not None else None
    if margin is not None:
        margin = margin.quantize(Decimal(".01"))
    return revenue, operating, margin


def _performance_change(before: tuple, after: tuple) -> tuple[list[str], list[str]]:
    revenue0, op0, margin0 = before
    revenue1, op1, margin1 = after
    revenue_change = "확인 불가"
    operating_change = "확인 불가"
    margin_change = f"{margin1 - margin0:+.2f}%p" if margin0 is not None and margin1 is not None else "확인 불가"
    points = []
    if revenue0 is not None and revenue1 is not None:
        if revenue0 > 0:
            rate = (revenue1 - revenue0) / revenue0 * 100
            revenue_change = f"{rate:+.1f}%" if rate else "변화 없음"
            if rate:
                direction = "늘었습니다" if rate > 0 else "줄었습니다"
                points.append(f"매출은 {abs(rate):.1f}% {direction}.")
        if revenue1 == revenue0:
            points.append("매출은 같은 수준입니다.")
    if op0 is not None and op1 is not None:
        if op0 >= 0 > op1:
            operating_change = "적자 전환" if op0 else "영업손실 발생"
            points.append("영업손익은 흑자에서 적자로 돌아섰습니다." if op0 else "영업손실이 발생했습니다.")
        elif op0 < 0 <= op1:
            operating_change = "흑자 전환" if op1 else "손익분기"
            points.append("영업손익은 적자에서 흑자로 돌아섰습니다." if op1 else "영업손실에서 손익분기 수준으로 개선됐습니다.")
        elif op0 == op1:
            operating_change = "변화 없음"
            points.append("영업손익은 같은 수준입니다.")
        else:
            delta = format_krw_100m(float(abs(op1 - op0)))
            higher = op1 > op0
            operating_change = f"{'+' if higher else '-'}{delta}"
            if op1 < 0:
                points.append(f"영업손실은 {delta} {'줄었습니다' if higher else '늘었습니다'}.")
            else:
                points.append(f"영업이익은 {delta} {'늘었습니다' if higher else '줄었습니다'}.")
    return [revenue_change, operating_change, margin_change], points


def _quarter_label(period: str) -> str:
    year, quarter = period.split("Q")
    return f"{year}년 {quarter}분기"


def _select_quarter_rows(rows: list[dict[str, Any]], message: str) -> tuple[list[dict[str, Any]], list[str]]:
    quarters = [period for period in requested_periods(message) if 'Q' in period]
    rows_with_keys = sorted(((row, quarter_period(row)) for row in rows), key=lambda item: item[1] or "")
    if quarters:
        selected = [row for row, key in rows_with_keys if key in quarters]
        found = {quarter_period(row) for row in selected}
        return selected, [_quarter_label(period) for period in dict.fromkeys(quarters) if period not in found]

    years = requested_annual_years(message)
    named_quarter = re.search(r"([1-4])\s*분기|(?<![a-z])Q\s*([1-4])", message, re.I)
    quarter_num = (named_quarter[1] or named_quarter[2]) if named_quarter else ""
    eligible = [(row, key) for row, key in rows_with_keys if key
                and (not years or key[:4] in years)
                and (not quarter_num or key[-1] == quarter_num)]
    if not eligible:
        return [], [f"{'·'.join(years)}년" if years else f"{quarter_num}분기"] if years or quarter_num else []
    latest, latest_key = eligible[-1]
    if years or quarter_num:
        return [latest], []
    # Use the same fiscal quarter in the past year. Forecast and latest
    # annual rows were already excluded before we get here.
    year, quarter = latest_key.split("Q")
    previous_key = f"{int(year) - 1}Q{quarter}"
    previous = next((row for row, key in reversed(rows_with_keys) if key == previous_key), None)
    return ([previous, latest] if previous else [latest]), []


def build_performance_results(message: str, evidence: dict[str, Any], *, scope: str) -> dict[str, Any]:
    """Select periods once and use those same rows in chat and API presentation."""
    is_quarter = scope == "quarter"
    period_description = "분기" if is_quarter else "연간"
    company = (evidence.get("companies") or [{}])[0]
    name = company.get("name") or "해당 기업"
    candidates = (evidence.get("quarterlyFinancials") or []) if is_quarter else annual_financial_rows(evidence)
    rows = sorted(
        (row for row in candidates if not is_forecast_row(row)
         and (not is_quarter or (quarter_period(row) and any(
             _amount(row, metric) is not None for metric in ("revenue", "operatingProfit")
         )))
         and row.get("currency", "KRW") == "KRW" and requested_periods(str(row.get("period") or ""))
         and (not row.get("companyId") or row.get("companyId") == company.get("id"))),
        key=period_order,
    )
    basis_match = re.search(r"(연결|별도)\s*(?:기준|재무|실적|매출|영업)", message)
    if basis_match:
        basis_code = {"연결": "CFS", "별도": "OFS"}[basis_match[1]]
        rows = [row for row in rows if row.get("basis") == basis_code]

    if is_quarter:
        selected, missing = _select_quarter_rows(rows, message)
    else:
        years = requested_annual_years(message)
        if not years:
            years = list(dict.fromkeys(str(period_order(row)[0]) for row in rows))[-2:]
        selected = [row for row in rows if any(row_matches_period(row, year) for year in years)]
        missing = [f"{year}년" for year in years if not any(row_matches_period(row, year) for row in selected)]
    missing_label = "·".join(missing)
    if not selected:
        period = f"{missing_label} " if missing_label else ""
        basis = f"{basis_match[1]} 기준 " if basis_match else ""
        return {"headline": f"{name}의 {period}{basis}확정 {period_description} 실적을 현재 조회 자료에서 확인하지 못했습니다."}

    labels = [(_quarter_label(quarter_period(row)), "분기 결산") if is_quarter
              else _annual_period_label(str(row['period'])) for row in selected]
    basis_codes = [row.get("basis") if row.get("basis") in _BASIS_TEXT else "UNKNOWN" for row in selected]
    common_basis = basis_codes[0] if len(set(basis_codes)) == 1 else ""
    common_month = labels[0][1] if len({label[1] for label in labels}) == 1 else ""
    compare = (
        len(selected) > 1 and not missing and common_basis in {"CFS", "OFS"}
        and bool(common_month) and len({label[0] for label in labels}) == len(selected)
    )
    context = ' · '.join(filter(None, (name, common_month or f'{period_description} 확정', _BASIS_TEXT[common_basis][0] if common_basis else '결산기별 집계 범위')))
    scope = _BASIS_TEXT[common_basis][1] if common_basis else "자회사 포함 실적과 회사 자체 실적은 집계 범위가 다릅니다."
    columns = ["지표"]
    for (year, month), code in zip(labels, basis_codes):
        columns.append(" · ".join(filter(None, (year, '' if common_month else month, '' if common_basis else _BASIS_TEXT[code][0]))))
    values = [_performance_values(row) for row in selected]
    delta, points = _performance_change(values[0], values[-1]) if compare else ([], [])
    show_delta = compare and any(change != "확인 불가" for change in delta)
    if show_delta:
        columns.append(f"{labels[0][0]} 대비" if len(labels) > 2 else "변화")

    table = [["매출"], ["영업손익"], ["영업이익률"]]
    period_summaries = []
    for (year, _month), (revenue, operating, margin) in zip(labels, values):
        rev_text = format_krw_100m(float(revenue)) if revenue is not None else "미확인"
        op_text = format_krw_100m(float(abs(operating))) if operating is not None else "미확인"
        op_kind = "영업손실" if operating is not None and operating < 0 else "영업이익"
        op_cell = f"{op_text} {'손실' if operating < 0 else '이익'}" if operating is not None else "미확인"
        table[0].append(rev_text)
        table[1].append(op_cell)
        table[2].append(f"{margin:.2f}%" if margin is not None else "미확인")
        period_summaries.append(f"{year} 매출 {rev_text}, {op_kind} {op_text}")
    if show_delta:
        for row, change in zip(table, delta):
            row.append(change)

    headline = ' '.join(points) if points else f"{name}의 확정 {period_description} 실적입니다."
    if points:
        headline = f"{labels[-1][0]} 실적을 {labels[0][0]}과 비교하면 " + headline
    elif is_quarter or len(selected) == 1:
        headline = period_summaries[-1] + "입니다."
    if (len(selected) == 1 and re.search(r"영업\s*(?:이익|손익|손실)", message)
            and not re.search(r"매출|이익률", message)):
        operating = values[-1][1]
        if operating is not None:
            kind = "영업손실" if operating < 0 else "영업이익"
            amount = format_krw_100m(float(abs(operating)))
            headline = f"{labels[-1][0]} {kind}은 {amount}입니다."
        else:
            headline = f"{labels[-1][0]} 영업손익은 조회 자료에서 확인되지 않았습니다."

    latest_margin = values[-1][2]
    interpretation = ""
    if latest_margin is not None:
        per_hundred = abs(latest_margin).quantize(Decimal('.1'))
        if per_hundred:
            label = "손실" if latest_margin < 0 else "이익"
            amount = format(per_hundred.normalize(), 'f')
            interpretation = f"{labels[-1][0]}에는 매출 100원당 본업에서 약 {amount}원의 {label}이 난 셈입니다."
        else:
            interpretation = f"{labels[-1][0]}의 영업이익률은 0%에 가깝습니다."
    if len(selected) > 1 and not compare:
        scope += (" 집계 범위가 같은 것으로 확인된 분기에만 증감률을 표시합니다." if is_quarter
                  else " 같은 결산월과 집계 범위가 확인된 기간에만 증감을 비교할 수 있습니다.")
    source_ids = []
    for row in selected:
        source_ids.append(row.get("sourceId"))
        basis_evidence = row.get("basisEvidence") or {}
        if basis_evidence.get("status") == "confirmed" and basis_evidence.get("basis") == row.get("basis"):
            source_ids.append(basis_evidence.get("sourceId"))
    return {
        "headline": headline, "context": context, "columns": columns, "rows": table,
        "interpretation": interpretation, "basisNote": scope,
        "periodSummaries": period_summaries,
        "selectedPeriods": [quarter_period(row) if is_quarter else str(row["period"])[:4] for row in selected],
        "comparisonYears": [labels[0][0], labels[-1][0]] if compare and all(row[1] is not None for row in values) else [],
        "missingNote": f"{missing_label}의 확정 {period_description} 실적은 확인되지 않았습니다." if missing else "",
        "sourceIds": list(dict.fromkeys(source_id for source_id in source_ids if source_id)),
    }


def build_annual_results(message: str, evidence: dict[str, Any]) -> dict[str, Any]:
    return build_performance_results(message, evidence, scope="annual")


def performance_results_text(results: dict[str, Any]) -> str:
    values = '\n'.join(results.get("periodSummaries") or [])
    return '\n\n'.join(dict.fromkeys(part for part in (
        results.get("headline"), values, results.get("interpretation"), results.get("basisNote"), results.get("missingNote"),
    ) if part))


def explain_quarterly_change(results: dict[str, Any], periods: list[str], message: str) -> str:
    operating_only = bool(re.search(r"영업\s*(?:이익|손익|손실)", message)) and not re.search(r"매출|실적", message)
    lines = []
    for row in results.get("rows") or []:
        if row[0] not in ({"영업손익"} if operating_only else {"매출", "영업손익"}):
            continue
        details = [f"{_quarter_label(period)} {value}" for period, value in zip(periods, row[1:])]
        if not details:
            continue
        delta = row[-1] if len(row) > len(periods) + 1 else ""
        line = f"{row[0]}은 {', '.join(details)}입니다."
        if delta and delta != "확인 불가":
            line += f" 변화는 {delta}입니다."
        lines.append(line)
    if not lines:
        return performance_results_text(results)
    if len(periods) < 2:
        lines.append("비교할 다른 확정 분기의 실적이 필요합니다.")
    elif results.get("basisNote") and not results.get("comparisonYears"):
        lines.append(results["basisNote"])
    if re.search(r"왜|원인|이유", message):
        lines.append("실적표만으로는 변화를 일으킨 사업 원인을 확인하기 어렵습니다.")
    return "\n\n".join(lines)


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
    lead = f"{name}의 {before['period']} 대비 {after['period']} 실적을 보면 {change}."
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
    asks_cause = bool(re.search(r'왜|원인|이유', message))
    causes = supported_profit_causes(evidence, message) if asks_cause else []
    for cause in causes:
        attribution = '관련 보도에 따르면' if cause['sourceKind'] == 'news' else '회사 설명에 따르면'
        paragraphs.append(f"{attribution} {cause['text']}")
    if asks_cause and not causes:
        paragraphs.append('이 기간의 실적 변화를 직접 설명하는 회사 자료나 보도는 확보하지 못했습니다.')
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


def explain_comparison_profitability(comparison: dict[str, Any], *, asks_cause: bool) -> str:
    selection = comparison.get('selection') or {}
    selected = comparison.get('financialSummaries') or {}
    if comparison.get('comparable') is not True or not selection.get('toPeriod'):
        return '두 기업의 영업이익률을 같은 기준으로 비교할 자료를 확인하지 못했습니다.'
    names = [comparison['company1Name'], comparison['company2Name']]
    values = [_summary_number(selected.get(comparison[key]) or {}, 'latestOperatingMargin')
              for key in ('company1Id', 'company2Id')]
    if any(value is None for value in values):
        return '두 기업의 같은 기간 영업이익률이 모두 확인되어야 수익성을 비교할 수 있습니다.'
    first, second = values
    basis = {'CFS': '연결', 'OFS': '별도'}.get(selection.get('basis'), '회계 기준 미확인')
    period_type = {'annual': '연간', 'quarter': '분기'}.get(selection.get('periodType'), '')
    scope = f"{selection['toPeriod']} {period_type} {basis} 기준"
    if first == second:
        return f'{scope} 두 기업의 영업이익률은 {first:.2f}%로 같습니다.'
    winner = names[0 if first > second else 1]
    factual = (
        f'{scope}, 영업이익률은 {winner} 쪽이 {abs(first - second):.2f}%p 높습니다.\n\n'
        f'{names[0]} {first:.2f}% · {names[1]} {second:.2f}%'
    )
    if asks_cause:
        return factual + '\n\n영업이익률은 매출에서 영업이익으로 남은 비율입니다. 제품별 수익성이나 원가 차이가 이 격차를 얼마나 설명하는지는 조회한 재무표로 확인하기 어렵습니다.'
    return factual + '\n\n같은 매출 100원당 영업이익을 얼마나 남겼는지 비교한 값입니다.'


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

    previous = str(evidence.get('previousAnswer') or '').strip()
    previous_performance = evidence.get('quarterlyResults') or evidence.get('annualResults')
    if previous and previous_performance:
        scope = "quarter" if evidence.get('quarterlyResults') else "annual"
        results = build_performance_results(message, evidence, scope=scope) if requested_annual_years(message) else previous_performance
        return '\n'.join([line for line in performance_results_text(results).splitlines() if line.strip()][:target_lines])
    if (evidence.get('generationMeta') or {}).get('reason') == 'calculated_financial_change' and previous:
        paragraphs = [part.strip() for part in previous.split('\n\n') if part.strip()]
        if len(paragraphs) >= 3 and len(paragraphs) > target_lines:
            # Prefer the conclusion, what changed, and the answer about cause.
            paragraphs = [paragraphs[0], paragraphs[1], paragraphs[-1]]
        return '\n'.join(paragraphs[:target_lines])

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
