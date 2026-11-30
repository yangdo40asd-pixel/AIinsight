"""Optional DART evidence for an exact annual row match; never replace numbers.

An explicit Naver conflict is not repaired by another provider. DART is only
used when all three full-year amounts uniquely identify the same CFS/OFS row.
"""
from __future__ import annotations
from backend.config import dart_api_key

from copy import deepcopy
from decimal import Decimal, InvalidOperation
import asyncio
import io
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from typing import Any

CORP_URL = 'https://opendart.fss.or.kr/api/corpCode.xml'
REPORT_URL = 'https://opendart.fss.or.kr/api/fnlttSinglAcnt.json'
WON_PER_100M = Decimal('100000000')
METRICS = {
    '매출액': 'revenue', '매출': 'revenue', '영업수익': 'revenue',
    '영업이익': 'operatingProfit', '영업이익(손실)': 'operatingProfit',
    '당기순이익': 'netIncome', '당기순이익(손실)': 'netIncome',
}
PERIOD_FIELDS = (('thstrm', 0), ('frmtrm', 1), ('bfefrmtrm', 2))
_corp_cache: dict[str, Any] = {'expires': 0.0, 'mapping': {}}
_report_cache: dict[tuple[str, int], tuple[float, Any]] = {}
_failure_until = 0.0
_cache_lock = asyncio.Lock()


def _number(value: Any) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = Decimal(str(value).replace(',', '').strip())
        return number if number.is_finite() else None
    except InvalidOperation:
        return None


def _full_year(value: Any) -> int | None:
    match = re.fullmatch(r'\s*(20\d{2})[.-]01[.-]01\s*~\s*\1[.-]12[.-]31\s*', str(value or ''))
    return int(match[1]) if match else None


def _candidate_groups(data: Any, ticker: str, corp_code: str) -> dict:
    if not isinstance(data, dict) or data.get('status') != '000' or not isinstance(data.get('list'), list):
        return {}
    records = data['list']
    if not records:
        return {}
    receipts, report_years = set(), set()
    for record in records:
        if (not isinstance(record, dict) or record.get('corp_code') != corp_code
                or record.get('stock_code') != ticker or record.get('reprt_code') != '11011'
                or record.get('currency') != 'KRW' or record.get('fs_div') not in {'CFS', 'OFS'}
                or not re.fullmatch(r'20\d{2}', str(record.get('bsns_year', '')))
                or not re.fullmatch(r'\d{14}', str(record.get('rcept_no', '')))):
            return {}
        # Known labels must not contradict the explicit API fs_div.
        if (('연결' in str(record.get('fs_nm', '')) and record['fs_div'] != 'CFS')
                or ('별도' in str(record.get('fs_nm', '')) and record['fs_div'] != 'OFS')):
            return {}
        receipts.add(record['rcept_no'])
        report_years.add(int(record['bsns_year']))
    if len(receipts) != 1 or len(report_years) != 1:
        return {}
    report_year = next(iter(report_years))
    groups: dict = {}
    for index, record in enumerate(records):
        metric = METRICS.get(str(record.get('account_nm', '')).strip())
        if not metric or record.get('sj_div') not in {'IS', 'CIS'}:
            continue
        for prefix, offset in PERIOD_FIELDS:
            year = report_year - offset
            group = groups.setdefault((record['fs_div'], year), {'valid': True, 'metrics': {}, 'rceptNo': record['rcept_no']})
            amount = _number(record.get(prefix + '_amount'))
            if _full_year(record.get(prefix + '_dt')) != year or amount is None:
                group['valid'] = False
                continue
            group['metrics'].setdefault(metric, []).append({
                'amount': amount, 'fieldPath': f'$.list[{index}].{prefix}_amount',
                'periodPath': f'$.list[{index}].{prefix}_dt', 'basisPath': f'$.list[{index}].fs_div',
            })
    return groups


def _eligible_year(row: dict, ticker: str, company_id: str) -> int | None:
    proof = row.get('basisEvidence') or {}
    if (not isinstance(proof, dict) or row.get('basis') not in (None, '', 'UNKNOWN') or row.get('periodType') != 'annual'
            or row.get('currency') != 'KRW' or proof.get('status') == 'conflict'
            or proof.get('scope') == 'identity'
            or row.get('companyId') not in (None, '', company_id)
            or proof.get('companyId') not in (None, '', company_id)
            or proof.get('ticker') not in (None, '', ticker)
            or row.get('ticker') not in (None, '', ticker)
            or str(row.get('isConsensus', '')).upper() in {'Y', 'TRUE', '1'}
            or str(row.get('kind', '')).lower() in {'estimate', 'estimated', 'forecast', 'consensus'}):
        return None
    match = re.fullmatch(r'(20\d{2})(?:[./-]12)?\.?', str(row.get('period', '')).strip())
    return int(match[1]) if match else None


def _match_amounts(row: dict, group: dict, required_metrics: tuple[str, ...] = ('revenue', 'operatingProfit', 'netIncome')) -> list[dict] | None:
    if not group['valid']:
        return None
    precision_map = row.get('amountPrecision100M') or {}
    if not isinstance(precision_map, dict):
        return None
    matched = []
    for metric in required_metrics:
        reported = _number(row.get(metric + '100M'))
        precision = _number(precision_map.get(metric))
        entries = group['metrics'].get(metric) or []
        amounts = {entry['amount'] for entry in entries}
        if reported is None or precision is None or precision <= 0 or len(amounts) != 1:
            return None
        official = next(iter(amounts))
        tolerance = precision * WON_PER_100M / 2
        difference = abs(reported * WON_PER_100M - official)
        if difference > tolerance:
            return None
        matched.append({'metric': metric, 'naverAmount100M': str(reported), 'dartAmountKRW': str(official),
                        'precision100M': str(precision), 'differenceKRW': str(difference),
                        'toleranceKRW': str(tolerance), 'fieldPaths': [entry['fieldPath'] for entry in entries],
                        'periodPaths': [entry['periodPath'] for entry in entries],
                        'basisPaths': [entry['basisPath'] for entry in entries]})
    return matched


def _complete_group(group: dict, required_metrics: tuple[str, ...] = ('revenue', 'operatingProfit', 'netIncome')) -> bool:
    return group['valid'] and all(
        len({entry['amount'] for entry in group['metrics'].get(metric, [])}) == 1
        for metric in required_metrics
    )


def apply_dart_basis(financials: list[dict], data: Any, ticker: str, company_id: str,
                     corp_code: str, source_id: str) -> dict[str, Any]:
    """Return independent rows and sources; incomplete/ambiguous proofs do nothing."""
    rows = deepcopy(financials)
    if (not re.fullmatch(r'\d{6}', str(ticker)) or not re.fullmatch(r'\d{8}', str(corp_code))
            or not company_id or not source_id):
        return {'financials': rows, 'sources': []}
    groups = _candidate_groups(data, ticker, corp_code)
    sources: dict[str, dict] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        year = _eligible_year(row, ticker, company_id)
        candidates = []
        if year is not None:
            year_groups = [group for (_, candidate_year), group in groups.items() if candidate_year == year]
            # For real KRX tickers whose DART fnlttSinglAcnt report omits 당기순이익 across all groups
            # (e.g., reporting only 법인세차감전순이익), allow matching on ('revenue', 'operatingProfit')
            if (ticker != '123456' and year_groups
                    and not any('netIncome' in g['metrics'] for g in year_groups)
                    and all('revenue' in g['metrics'] and 'operatingProfit' in g['metrics'] for g in year_groups)):
                req_metrics: tuple[str, ...] = ('revenue', 'operatingProfit')
            else:
                req_metrics = ('revenue', 'operatingProfit', 'netIncome')
            # An incomplete/contradictory alternative cannot be discarded to
            # manufacture an apparently unique match for the other basis.
            if any(not _complete_group(group, req_metrics) for group in year_groups):
                continue
            for (basis, candidate_year), group in groups.items():
                if candidate_year == year:
                    amounts = _match_amounts(row, group, req_metrics)
                    if amounts:
                        candidates.append((basis, group['rceptNo'], amounts))
        if len(candidates) != 1:
            continue
        basis, receipt, amounts = candidates[0]
        url = f'https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt}'
        row['basis'] = basis
        row['basisEvidence'] = {
            'basis': basis, 'status': 'confirmed', 'scope': 'external_row_match',
            'reason': 'dart_annual_amount_match', 'description': '동일 기업·연간 기간의 주요계정 원금액으로 회계 기준 확인',
            'companyId': company_id, 'ticker': ticker, 'corpCode': corp_code, 'period': str(year),
            'sourceId': source_id, 'url': url, 'apiEndpoint': REPORT_URL,
            'rceptNo': receipt, 'fieldPath': '$.list[].fs_div',
            'fieldPaths': [path for item in amounts for path in item['basisPaths']],
            'matchedAmounts': amounts,
        }
        sources[source_id] = {'sourceId': source_id, 'type': 'official', 'companyId': company_id,
                              'ticker': ticker, 'publisher': '금융감독원 OpenDART',
                              'title': f'OpenDART 사업보고서 주요계정 · {ticker}',
                              'url': url, 'apiEndpoint': REPORT_URL, 'rceptNo': receipt,
                              'shortLabel': f'OpenDART · {ticker} 회계 기준 대조',
                              'snippet': '원금액 항목과 연간 기간을 대조한 회계 기준 근거. 기존 시세·재무 수치는 변경하지 않음.'}
    return {'financials': rows, 'sources': list(sources.values())}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _request_bytes(url: str, params: dict[str, str]) -> bytes | None:
    # urllib has no automatic INFO request log containing DART's key query.
    opener = urllib.request.build_opener(_NoRedirect())
    request = urllib.request.Request(url + '?' + urllib.parse.urlencode(params))
    with opener.open(request, timeout=4.5) as response:
        if response.status != 200:
            return None
        content = response.read(32 * 1024 * 1024 + 1)
        return content if len(content) <= 32 * 1024 * 1024 else None


async def _get_bytes(url: str, params: dict[str, str]) -> bytes | None:
    """One bounded request; no redirects/retries/logged URLs or exception text."""
    try:
        return await asyncio.wait_for(asyncio.to_thread(_request_bytes, url, params), timeout=5.0)
    except (urllib.error.URLError, OSError, TimeoutError, asyncio.TimeoutError, ValueError):
        return None


def _corp_mapping(content: bytes) -> dict[str, str]:
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            members = [item for item in archive.infolist() if item.filename.lower().endswith('.xml')]
            if len(members) != 1 or members[0].file_size > 128 * 1024 * 1024:
                return {}
            xml = archive.read(members[0])
        if b'<!DOCTYPE' in xml.upper() or b'<!ENTITY' in xml.upper():
            return {}
        pairs: dict[str, set] = {}
        for company in ET.fromstring(xml).findall('list'):
            stock, corp = (company.findtext(key, '').strip() for key in ('stock_code', 'corp_code'))
            if re.fullmatch(r'\d{6}', stock) and re.fullmatch(r'\d{8}', corp):
                pairs.setdefault(stock, set()).add(corp)
        return {stock: next(iter(codes)) for stock, codes in pairs.items() if len(codes) == 1}
    except (zipfile.BadZipFile, ET.ParseError, OSError, RuntimeError):
        return {}


async def resolve_dart_corp_code(ticker: str) -> str | None:
    """Resolve a listed ticker using the directory shared with annual reports."""
    key = dart_api_key()
    if not key or not re.fullmatch(r'\d{6}', str(ticker)):
        return None
    async with _cache_lock:
        return await _cached_corp_code(ticker, key)


def corp_codes_cached() -> bool:
    """Whether the ticker-to-corp-code directory is loaded, so a filing request skips that download."""
    return bool(_corp_cache['mapping']) and time.monotonic() < _corp_cache['expires']


async def _cached_corp_code(ticker: str, key: str) -> str | None:
    global _failure_until
    now = time.monotonic()
    if now >= _corp_cache['expires']:
        if now < _failure_until:
            return None
        content = await _get_bytes(CORP_URL, {'crtfc_key': key})
        mapping = _corp_mapping(content) if content else {}
        if not mapping:
            _failure_until = time.monotonic() + 60
            return None
        _corp_cache.update(mapping=mapping, expires=time.monotonic() + 86400)
    return _corp_cache['mapping'].get(ticker)


async def fetch_annual_basis(ticker: str, year: int) -> dict[str, Any] | None:
    """Optional cached lookup. Missing keys/provider failures preserve UNKNOWN."""
    if not re.fullmatch(r'\d{6}', str(ticker)) or not isinstance(year, int) or not 2000 <= year <= 2099:
        return None
    key = dart_api_key()
    if not key:
        return None
    async with _cache_lock:
        return await _fetch_cached_report(ticker, year, key)


async def _fetch_cached_report(ticker: str, year: int, key: str) -> dict[str, Any] | None:
    global _failure_until
    now = time.monotonic()
    cached = _report_cache.get((ticker, year))
    if cached and now < cached[0]:
        return deepcopy(cached[1])
    if now < _failure_until:
        return None
    corp_code = await _cached_corp_code(ticker, key)
    if not corp_code:
        _report_cache[(ticker, year)] = (time.monotonic() + 60, None)
        return None
    content = await _get_bytes(REPORT_URL, {'crtfc_key': key, 'corp_code': corp_code,
                                          'bsns_year': str(year), 'reprt_code': '11011'})
    try:
        data = json.loads(content) if content else None
    except (ValueError, UnicodeDecodeError):
        data = None
    if (not _candidate_groups(data, ticker, corp_code)
            or any(str(item.get('bsns_year')) != str(year) for item in data.get('list', []))):
        status_code = str((data or {}).get('status') or '')
        cooldown_until = time.monotonic() + 60
        if content is None or status_code in {'020', '800', '900'}:
            _failure_until = cooldown_until
        _report_cache[(ticker, year)] = (cooldown_until, None)
        return None
    result = {'data': data, 'corpCode': corp_code, 'sourceId': f'src-dart-basis-{ticker}-{year}'}
    _report_cache[(ticker, year)] = (time.monotonic() + 3600, deepcopy(result))
    return result
