"""Resolve only explicit accounting-basis metadata at its declared scope.

IFRS is an accounting standard, not proof of consolidated statements. This
module never borrows another provider's caption or infers basis from a company.
"""
from __future__ import annotations

from copy import deepcopy
import re
from typing import Any


ALIASES = {
    'CFS': 'CFS', '연결': 'CFS', 'IFRS연결': 'CFS', 'KIFRS연결': 'CFS',
    '연결재무제표': 'CFS', 'CONSOLIDATED': 'CFS',
    'OFS': 'OFS', '별도': 'OFS', 'IFRS별도': 'OFS', 'KIFRS별도': 'OFS',
    '별도재무제표': 'OFS', 'SEPARATE': 'OFS', 'STANDALONE': 'OFS',
}
REASON_TEXT = {
    'explicit_column_basis': '해당 기간 열의 명시적 연결·별도 기준 확인',
    'explicit_table_basis': '해당 재무표의 명시적 연결·별도 기준 확인',
    'basis_not_explicit': '자료에 명시적 연결·별도 기준이 없어 미확인으로 유지',
    'conflicting_column_basis': '같은 기간 열의 연결·별도 기준 필드가 충돌',
    'conflicting_table_basis': '같은 재무표의 연결·별도 기준 필드가 충돌',
    'company_code_mismatch': '응답 기업 코드가 수집 대상과 일치하지 않아 기준 전파 차단',
}


def _explicit_basis(value: Any) -> str:
    if not isinstance(value, str):
        return 'UNKNOWN'
    return ALIASES.get(re.sub(r'[\s()\[\]_-]', '', value).upper(), 'UNKNOWN')


def _candidates(record: dict[str, Any], prefix: str, scope: str) -> list[dict[str, Any]]:
    result = []
    for key in ('basis', 'accountingStandard'):
        raw = record.get(key)
        if raw is None or raw == '':
            continue
        result.append({'scope': scope, 'fieldPath': prefix + key,
                       'rawValue': deepcopy(raw), 'basis': _explicit_basis(raw)})
    return result


def _ticker(value: Any) -> str:
    text = str(value if value is not None else '').strip()
    return text.zfill(6) if text.isdigit() else text


def resolve_financial_basis(finance_data: Any, column: dict[str, Any] | None = None,
                            source_context: dict[str, Any] | None = None,
                            column_index: int | None = None) -> dict[str, Any]:
    """Return basis plus auditable optional provenance; do not alter input.

    Column evidence is more specific than table evidence. Conflicting explicit
    values within the selected scope stay UNKNOWN; a generic IFRS label neither
    confirms basis nor hides a later explicit label in the same scope.
    """
    data = finance_data if isinstance(finance_data, dict) else {}
    info = data.get('financeInfo') if isinstance(data.get('financeInfo'), dict) else {}
    column = column if isinstance(column, dict) else {}
    context = source_context if isinstance(source_context, dict) else {}
    table = _candidates(data, '', 'table') + _candidates(info, 'financeInfo.', 'table')
    column_path = f'financeInfo.trTitleList[{column_index}]' if column_index is not None else 'financeInfo.trTitleList[*]'
    specific = _candidates(column, column_path + '.', 'column')
    all_candidates = specific + table
    response_codes = [{'fieldPath': path, 'rawValue': deepcopy(record['itemCode']), 'ticker': _ticker(record['itemCode'])}
                      for path, record in (('itemCode', data), ('financeInfo.itemCode', info))
                      if record.get('itemCode') is not None and str(record['itemCode']).strip()]
    expected_ticker = _ticker(context.get('ticker'))
    codes = {candidate['ticker'] for candidate in response_codes}
    code_conflict = len(codes) > 1 or bool(expected_ticker and any(code != expected_ticker for code in codes))
    known_column = [candidate for candidate in specific if candidate['basis'] != 'UNKNOWN']
    known_table = [candidate for candidate in table if candidate['basis'] != 'UNKNOWN']
    chosen = known_column or known_table
    values = {candidate['basis'] for candidate in chosen}
    scope = 'column' if known_column else 'table' if known_table else 'none'
    if code_conflict:
        basis, status, scope, reason = 'UNKNOWN', 'conflict', 'identity', 'company_code_mismatch'
    elif len(values) > 1:
        basis, status, reason = 'UNKNOWN', 'conflict', f'conflicting_{scope}_basis'
    elif values:
        basis, status, reason = next(iter(values)), 'confirmed', f'explicit_{scope}_basis'
    else:
        basis, status, reason = 'UNKNOWN', 'missing', 'basis_not_explicit'
    proof = {
        'basis': basis, 'status': status, 'reason': reason, 'description': REASON_TEXT[reason], 'scope': scope,
        'rawValue': chosen[0]['rawValue'] if status == 'confirmed' else None,
        'fieldPath': chosen[0]['fieldPath'] if status == 'confirmed' else None,
        'fieldPaths': [candidate['fieldPath'] for candidate in chosen],
        'rawCandidates': all_candidates,
        'companyId': context.get('companyId'), 'ticker': expected_ticker or None,
        'sourceId': context.get('sourceId'), 'url': context.get('url'),
        'responseItemCodes': response_codes,
    }
    return {'basis': basis, 'basisEvidence': proof}
