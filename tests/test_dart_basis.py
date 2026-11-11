"""DART joining and request policy checks using fixtures/mocked I/O only."""
from copy import deepcopy
import asyncio
import io
import json
import os
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
import zipfile

from backend.adapters import dart_basis as dart


def row():
    return {'period': '2025.12', 'periodType': 'annual', 'currency': 'KRW', 'basis': 'UNKNOWN',
            'companyId': 'sample', 'sourceId': 'naver-annual', 'isConsensus': False, 'kind': 'actual',
            'revenue100M': 100, 'operatingProfit100M': 20, 'netIncome100M': 15,
            'revenue': 0.01, 'operatingProfit': 0.002, 'netIncome': 0.0015, 'unit': '조 원',
            'amountPrecision100M': {'revenue': 1, 'operatingProfit': 1, 'netIncome': 1},
            'basisEvidence': {'status': 'missing', 'scope': 'none', 'ticker': '123456'}}


def report(year=2025):
    rows = []
    for account, amount in [('매출액', 100), ('영업이익', 20), ('당기순이익(손실)', 15)]:
        item = {'corp_code': '12345678', 'stock_code': '123456', 'reprt_code': '11011',
                'bsns_year': str(year), 'currency': 'KRW', 'rcept_no': '20260310002820',
                'fs_div': 'CFS', 'fs_nm': '연결재무제표', 'sj_div': 'IS', 'account_nm': account}
        for prefix, offset in dart.PERIOD_FIELDS:
            item[prefix + '_dt'] = f'{year-offset}.01.01 ~ {year-offset}.12.31'
            item[prefix + '_amount'] = str(amount * 100000000)
        rows.append(item)
    return {'status': '000', 'list': rows}


def apply(rows=None, data=None):
    return dart.apply_dart_basis(rows if rows is not None else [row()], data if data is not None else report(),
                                 '123456', 'sample', '12345678', 'dart-proof')


class DartBasisJoinTests(unittest.TestCase):
    def test_three_amount_join_changes_only_basis_and_adds_proof(self):
        rows, data = [row()], report()
        original_rows, original_data = deepcopy(rows), deepcopy(data)
        result = apply(rows, data)
        actual = result['financials'][0]
        self.assertEqual(actual['basis'], 'CFS')
        self.assertEqual(actual['sourceId'], 'naver-annual')
        self.assertEqual(actual['basisEvidence']['scope'], 'external_row_match')
        self.assertEqual(actual['basisEvidence']['sourceId'], 'dart-proof')
        self.assertEqual(len(actual['basisEvidence']['matchedAmounts']), 3)
        self.assertEqual(actual['revenue100M'], rows[0]['revenue100M'])
        self.assertEqual(actual['netIncome'], rows[0]['netIncome'])
        self.assertEqual(rows, original_rows)
        self.assertEqual(data, original_data)
        source = result['sources'][0]
        self.assertEqual(source['url'], 'https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260310002820')
        self.assertNotIn('crtfc_key', json.dumps(result))

    def test_sole_matching_ofs_is_valid(self):
        data = report()
        for item in data['list']:
            item.update(fs_div='OFS', fs_nm='재무제표')
        self.assertEqual(apply(data=data)['financials'][0]['basis'], 'OFS')

    def test_same_amounts_in_cfs_and_ofs_are_ambiguous(self):
        data = report()
        other = deepcopy(data['list'])
        for item in other:
            item.update(fs_div='OFS', fs_nm='재무제표')
        data['list'].extend(other)
        self.assertEqual(apply(data=data)['financials'][0]['basis'], 'UNKNOWN')

    def test_duplicate_same_value_allowed_but_conflicting_values_rejected(self):
        data = report()
        duplicate = deepcopy(data['list'][2])
        duplicate['sj_div'] = 'CIS'
        data['list'].append(duplicate)
        self.assertEqual(apply(data=data)['financials'][0]['basis'], 'CFS')
        duplicate['thstrm_amount'] = '1600000000'
        self.assertEqual(apply(data=data)['financials'][0]['basis'], 'UNKNOWN')

    def test_conflicting_or_incomplete_alternative_cannot_create_false_unique_match(self):
        for incomplete in (False, True):
            with self.subTest(incomplete=incomplete):
                data = report()
                other = deepcopy(data['list'])
                for item in other:
                    item.update(fs_div='OFS', fs_nm='재무제표')
                if incomplete:
                    data['list'].pop()
                else:
                    wrong_duplicate = deepcopy(data['list'][2])
                    wrong_duplicate['thstrm_amount'] = '1600000000'
                    data['list'].append(wrong_duplicate)
                data['list'].extend(other)
                self.assertEqual(apply(data=data)['financials'][0]['basis'], 'UNKNOWN')

    def test_amount_precision_not_display_rounding_controls_tolerance(self):
        rows, data = [row()], report()
        rows[0]['revenue100M'] = 100.25
        rows[0]['amountPrecision100M']['revenue'] = 0.01
        data['list'][0]['thstrm_amount'] = '10025400000'
        self.assertEqual(apply(rows, data)['financials'][0]['basis'], 'CFS')
        data['list'][0]['thstrm_amount'] = '10025600000'
        self.assertEqual(apply(rows, data)['financials'][0]['basis'], 'UNKNOWN')
        del rows[0]['amountPrecision100M']
        self.assertEqual(apply(rows, data)['financials'][0]['basis'], 'UNKNOWN')

    def test_inclusive_precision_boundary_and_missing_raw_amount(self):
        data = report()
        data['list'][0]['thstrm_amount'] = '10050000000'
        self.assertEqual(apply(data=data)['financials'][0]['basis'], 'CFS')
        data['list'][0]['thstrm_amount'] = '10050000001'
        self.assertEqual(apply(data=data)['financials'][0]['basis'], 'UNKNOWN')
        rows = [row()]
        rows[0]['netIncome100M'] = None
        self.assertEqual(apply(rows)['financials'][0]['basis'], 'UNKNOWN')

    def test_shareholder_net_income_and_pretax_profit_cannot_substitute(self):
        for name in ('지배주주순이익', '법인세차감전 순이익', '당기순이익(지배)'):
            with self.subTest(name=name):
                data = report()
                data['list'][2]['account_nm'] = name
                self.assertEqual(apply(data=data)['financials'][0]['basis'], 'UNKNOWN')

    def test_wrong_dart_metadata_cannot_be_joined(self):
        for field, value in [('corp_code', '99999999'), ('stock_code', '999999'), ('reprt_code', '11013'),
                             ('bsns_year', '2024'), ('currency', 'USD'), ('rcept_no', 'bad'),
                             ('fs_div', 'UNKNOWN'), ('fs_nm', '별도재무제표')]:
            with self.subTest(field=field):
                data = report()
                data['list'][0][field] = value
                self.assertEqual(apply(data=data)['financials'][0]['basis'], 'UNKNOWN')

    def test_same_response_receipt_conflict_is_not_silently_split(self):
        data = report()
        data['list'][0]['rcept_no'] = '20260310002821'
        self.assertEqual(apply(data=data)['sources'], [])

    def test_only_full_january_to_december_annual_period_is_eligible(self):
        for period in ('2025.04.01 ~ 2025.12.31', '2025.01.01 ~ 2025.09.30', '2024.01.01 ~ 2024.12.31'):
            with self.subTest(period=period):
                data = report()
                data['list'][0]['thstrm_dt'] = period
                self.assertEqual(apply(data=data)['financials'][0]['basis'], 'UNKNOWN')

    def test_forecast_quarter_identity_and_existing_conflicts_are_preserved(self):
        changes = [dict(periodType='quarter'), dict(period='2025.3Q'), dict(period='2025.12(E)'),
                   dict(isConsensus=True), dict(kind='forecast'), dict(currency='USD'),
                   dict(companyId='other'), dict(basis='OFS'), dict(ticker='999999'),
                   dict(basisEvidence={'status': 'conflict'}), dict(basisEvidence={'scope': 'identity'})]
        for change in changes:
            with self.subTest(change=change):
                rows = [dict(row(), **change)]
                self.assertEqual(apply(rows)['financials'], rows)
                self.assertEqual(apply(rows)['sources'], [])

    def test_saved_real_responses_match_three_confirmed_years_only(self):
        from backend.adapters.market_client import _parse_financial_sheet
        directory = Path(__file__).resolve().parents[1] / 'docs/검수/2026-11-05_P03'
        for ticker, company, corp in [('005930', 'samsung-elec', '00126380'), ('000660', 'sk-hynix', '00164779')]:
            with self.subTest(ticker=ticker):
                data = json.loads((directory / f'{ticker}_DART_2025_주요계정.json').read_text(encoding='utf-8'))
                naver = json.loads((directory / f'{ticker}_annual_원자료.json').read_text(encoding='utf-8'))
                rows = _parse_financial_sheet(naver, 'annual', {'ticker': ticker, 'companyId': company, 'sourceId': 'naver-source'})['financials']
                original = deepcopy(rows)
                result = dart.apply_dart_basis(rows, data, ticker, company, corp, 'dart-source')
                self.assertEqual([r['basis'] for r in result['financials']], ['CFS', 'CFS', 'CFS', 'UNKNOWN'])
                self.assertEqual(rows, original)
                for before, after in zip(rows, result['financials']):
                    for field in ('sourceId', 'revenue100M', 'operatingProfit100M', 'netIncome100M'):
                        self.assertEqual(before[field], after[field])
                self.assertEqual(len(result['sources']), 1)


def corp_zip(entries=None):
    entries = entries or [('123456', '12345678')]
    xml = '<result>' + ''.join(f'<list><stock_code>{stock}</stock_code><corp_code>{corp}</corp_code></list>'
                              for stock, corp in entries) + '</result>'
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w') as archive:
        archive.writestr('CORPCODE.xml', xml)
    return stream.getvalue()


class DartBasisFetchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        dart._corp_cache.update(expires=0, mapping={})
        dart._report_cache.clear()
        dart._failure_until = 0
        dart._cache_lock = asyncio.Lock()
        self.env = patch.dict(os.environ, {name: '' for name in ('DART_API_KEY', 'OPENDART_API_KEY', 'OPEN_DART_API_KEY')})
        self.env.start()
        self.addCleanup(self.env.stop)

    async def test_no_key_performs_no_io(self):
        with patch.object(dart, '_get_bytes', AsyncMock()) as get:
            self.assertIsNone(await dart.fetch_annual_basis('123456', 2025))
        get.assert_not_awaited()

    async def test_success_cache_returns_independent_data_and_reuses_corp_map(self):
        with patch.dict(os.environ, {'OPENDART_API_KEY': 'unit-test-not-real'}), \
             patch.object(dart, '_get_bytes', AsyncMock(side_effect=[corp_zip(), json.dumps(report()).encode(), json.dumps(report(2024)).encode()])) as get:
            first = await dart.fetch_annual_basis('123456', 2025)
            first['data']['list'][0]['account_nm'] = 'mutated'
            cached = await dart.fetch_annual_basis('123456', 2025)
            self.assertEqual(cached['data']['list'][0]['account_nm'], '매출액')
            self.assertEqual(get.await_count, 2)
            await dart.fetch_annual_basis('123456', 2024)
            self.assertEqual(get.await_count, 3)
            self.assertNotIn('unit-test-not-real', json.dumps(cached))

    async def test_failure_cooldown_prevents_immediate_repeated_requests(self):
        with patch.dict(os.environ, {'OPEN_DART_API_KEY': 'unit-test-not-real'}), \
             patch.object(dart, '_get_bytes', AsyncMock(return_value=None)) as get:
            self.assertIsNone(await dart.fetch_annual_basis('123456', 2025))
            self.assertIsNone(await dart.fetch_annual_basis('123456', 2025))
            self.assertEqual(get.await_count, 1)

    async def test_provider_limit_response_is_not_cached_as_success(self):
        dart._corp_cache.update(expires=10**15, mapping={'123456': '12345678'})
        with patch.dict(os.environ, {'DART_API_KEY': 'unit-test-not-real'}), \
             patch.object(dart, '_get_bytes', AsyncMock(return_value=b'{"status":"020","message":"limit"}')) as get:
            self.assertIsNone(await dart.fetch_annual_basis('123456', 2025))
            self.assertIsNone(await dart.fetch_annual_basis('123456', 2025))
            self.assertEqual(get.await_count, 1)

    async def test_http_timeout_has_one_attempt_and_no_exception_text(self):
        with patch.object(dart, '_request_bytes', side_effect=TimeoutError('private-key-url-must-not-be-logged')) as request:
            self.assertIsNone(await dart._get_bytes(dart.REPORT_URL, {'crtfc_key': 'unit-test-not-real'}))
        self.assertEqual(request.call_count, 1)

    async def test_wrong_report_year_is_not_returned_as_requested_report(self):
        dart._corp_cache.update(expires=10**15, mapping={'123456': '12345678'})
        with patch.dict(os.environ, {'DART_API_KEY': 'unit-test-not-real'}), \
             patch.object(dart, '_get_bytes', AsyncMock(return_value=json.dumps(report(2024)).encode())):
            self.assertIsNone(await dart.fetch_annual_basis('123456', 2025))

    async def test_simultaneous_lookup_shares_corp_and_report_requests(self):
        with patch.dict(os.environ, {'DART_API_KEY': 'unit-test-not-real'}), \
             patch.object(dart, '_get_bytes', AsyncMock(side_effect=[corp_zip(), json.dumps(report()).encode()])) as get:
            first, second = await asyncio.gather(dart.fetch_annual_basis('123456', 2025), dart.fetch_annual_basis('123456', 2025))
            self.assertEqual(get.await_count, 2)
            self.assertEqual(first, second)
            self.assertIsNot(first, second)

    def test_ambiguous_corp_code_map_is_not_used(self):
        self.assertEqual(dart._corp_mapping(corp_zip([('123456', '12345678'), ('123456', '99999999')])), {})


if __name__ == '__main__':
    unittest.main()
