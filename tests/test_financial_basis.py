"""Explicit accounting-basis ownership; all source data is injected offline."""
from copy import deepcopy
import unittest

from backend.adapters.financial_basis import resolve_financial_basis
from backend.adapters.market_client import _parse_financial_sheet, _build_live_snapshot


def sheet():
    return {'itemCode': '005930', 'financePeriodType': 'annual',
            'financeInfo': {'itemCode': '005930',
                            'trTitleList': [{'key': 'a', 'title': '2024.12.', 'isConsensus': 'N'},
                                            {'key': 'b', 'title': '2025.12.', 'isConsensus': 'N'}],
                            'rowList': [{'title': '매출액', 'columns': {'a': {'value': '1,000'}, 'b': {'value': '1,200'}}},
                                        {'title': '영업이익', 'columns': {'a': {'value': '100'}, 'b': {'value': '180'}}}]}}


CONTEXT = {'companyId': 'samsung-elec', 'ticker': '005930', 'sourceId': 'src-live-naver-fin-005930',
           'url': 'https://m.stock.naver.com/api/stock/005930/finance/annual'}


class FinancialBasisResolutionTests(unittest.TestCase):
    def test_explicit_consolidated_basis(self):
        data = sheet()
        data['financeInfo']['basis'] = 'CFS'
        result = resolve_financial_basis(data, source_context=CONTEXT)
        self.assertEqual(result['basis'], 'CFS')
        self.assertEqual(result['basisEvidence']['status'], 'confirmed')
        self.assertEqual(result['basisEvidence']['fieldPath'], 'financeInfo.basis')

    def test_explicit_separate_basis_alias(self):
        data = sheet()
        data['accountingStandard'] = 'IFRS(별도)'
        result = resolve_financial_basis(data, source_context=CONTEXT)
        self.assertEqual(result['basis'], 'OFS')
        self.assertEqual(result['basisEvidence']['rawValue'], 'IFRS(별도)')

    def test_generic_ifrs_does_not_imply_consolidated(self):
        for label in ('IFRS', 'K-IFRS', '한국채택국제회계기준'):
            with self.subTest(label=label):
                data = sheet()
                data['financeInfo']['accountingStandard'] = label
                result = resolve_financial_basis(data, source_context=CONTEXT)
                self.assertEqual(result['basis'], 'UNKNOWN')
                self.assertEqual(result['basisEvidence']['status'], 'missing')
                self.assertEqual(result['basisEvidence']['rawCandidates'][0]['rawValue'], label)

    def test_missing_basis_is_unknown_even_for_large_company(self):
        result = resolve_financial_basis(sheet(), source_context=CONTEXT)
        self.assertEqual(result['basis'], 'UNKNOWN')
        self.assertEqual(result['basisEvidence']['reason'], 'basis_not_explicit')
        self.assertIn('미확인', result['basisEvidence']['description'])

    def test_generic_first_field_does_not_hide_later_explicit_basis(self):
        data = sheet()
        data['financeInfo']['basis'] = 'IFRS'
        data['accountingStandard'] = 'K-IFRS (연결)'
        result = resolve_financial_basis(data, source_context=CONTEXT)
        self.assertEqual(result['basis'], 'CFS')
        self.assertEqual(result['basisEvidence']['fieldPath'], 'accountingStandard')
        self.assertEqual(len(result['basisEvidence']['rawCandidates']), 2)

    def test_same_scope_explicit_conflict_remains_unknown(self):
        data = sheet()
        data['basis'] = 'CFS'
        data['financeInfo']['accountingStandard'] = 'OFS'
        result = resolve_financial_basis(data, source_context=CONTEXT)
        self.assertEqual(result['basis'], 'UNKNOWN')
        self.assertEqual(result['basisEvidence']['status'], 'conflict')
        self.assertEqual(result['basisEvidence']['reason'], 'conflicting_table_basis')
        self.assertEqual(set(result['basisEvidence']['fieldPaths']), {'basis', 'financeInfo.accountingStandard'})

    def test_specific_column_basis_overrides_different_table_scope(self):
        data = sheet()
        data['basis'] = 'CFS'
        data['financeInfo']['trTitleList'][0]['basis'] = 'OFS'
        rows = _parse_financial_sheet(data, 'annual', CONTEXT)['financials']
        self.assertEqual([row['basis'] for row in rows], ['OFS', 'CFS'])
        self.assertEqual(rows[0]['basisEvidence']['scope'], 'column')
        self.assertEqual(rows[0]['basisEvidence']['fieldPath'], 'financeInfo.trTitleList[0].basis')
        self.assertEqual(rows[1]['basisEvidence']['scope'], 'table')

    def test_same_column_conflict_does_not_fall_back_to_table(self):
        data = sheet()
        data['basis'] = 'CFS'
        data['financeInfo']['trTitleList'][0].update(basis='CFS', accountingStandard='OFS')
        row = _parse_financial_sheet(data, 'annual', CONTEXT)['financials'][0]
        self.assertEqual(row['basis'], 'UNKNOWN')
        self.assertEqual(row['basisEvidence']['reason'], 'conflicting_column_basis')

    def test_generic_column_ifrs_can_inherit_explicit_table_basis(self):
        data = sheet()
        data['basis'] = 'OFS'
        data['financeInfo']['trTitleList'][0]['accountingStandard'] = 'IFRS'
        result = resolve_financial_basis(data, data['financeInfo']['trTitleList'][0], CONTEXT, 0)
        self.assertEqual(result['basis'], 'OFS')
        self.assertEqual(result['basisEvidence']['scope'], 'table')

    def test_response_company_mismatch_blocks_basis_propagation(self):
        data = sheet()
        data['itemCode'] = data['financeInfo']['itemCode'] = '000660'
        data['basis'] = 'CFS'
        result = resolve_financial_basis(data, source_context=CONTEXT)
        self.assertEqual(result['basis'], 'UNKNOWN')
        self.assertEqual(result['basisEvidence']['reason'], 'company_code_mismatch')
        self.assertEqual(result['basisEvidence']['scope'], 'identity')

    def test_root_and_info_company_conflict_is_not_ignored(self):
        data = sheet()
        data['basis'] = 'CFS'
        data['financeInfo']['itemCode'] = '000660'
        result = resolve_financial_basis(data)
        self.assertEqual(result['basis'], 'UNKNOWN')
        self.assertEqual(result['basisEvidence']['status'], 'conflict')

    def test_company_code_integer_format_is_normalized(self):
        data = sheet()
        data['itemCode'] = data['financeInfo']['itemCode'] = 5930
        data['basis'] = 'CFS'
        self.assertEqual(resolve_financial_basis(data, source_context=CONTEXT)['basis'], 'CFS')

    def test_resolver_does_not_modify_source_or_context(self):
        data, context = sheet(), deepcopy(CONTEXT)
        data['basis'] = 'CFS'
        before = deepcopy((data, context))
        result = resolve_financial_basis(data, source_context=context)
        result['basisEvidence']['rawCandidates'][0]['rawValue'] = 'changed'
        self.assertEqual((data, context), before)

    def test_column_field_absence_does_not_invent_period_basis(self):
        data = sheet()
        data['corporationSummary'] = {'comment1': 'IFRS 연결 기준 설명이 다른 문맥에 있습니다.'}
        self.assertEqual(resolve_financial_basis(data, source_context=CONTEXT)['basis'], 'UNKNOWN')


class FinancialBasisPipelineTests(unittest.TestCase):
    def test_legacy_signature_and_numeric_parser_are_preserved(self):
        rows = _parse_financial_sheet(sheet(), 'annual')['financials']
        self.assertEqual(rows[0]['period'], '2024.12')
        self.assertEqual(rows[0]['revenue100M'], 1000)
        self.assertEqual(rows[0]['operatingProfit100M'], 100)
        self.assertIsNone(rows[0]['netIncome'])
        self.assertEqual(rows[0]['basis'], 'UNKNOWN')
        self.assertIsNone(rows[0]['companyId'])

    def test_source_display_precision_is_retained_without_value_changes(self):
        data = sheet()
        data['financeInfo']['rowList'][0]['columns']['a']['value'] = '3,336,059'
        data['financeInfo']['rowList'][1]['columns']['a']['value'] = '100.25'
        row = _parse_financial_sheet(data, 'annual', CONTEXT)['financials'][0]
        self.assertEqual(row['amountPrecision100M'], {'revenue': 1.0, 'operatingProfit': 0.01, 'netIncome': None})
        self.assertEqual(row['revenue100M'], 3336059)
        self.assertEqual(row['operatingProfit100M'], 100.25)

    def test_zero_and_trailing_decimal_precision_are_not_guessed(self):
        data = sheet()
        data['financeInfo']['rowList'][0]['columns']['a']['value'] = '0'
        data['financeInfo']['rowList'][1]['columns']['a']['value'] = '-100.250'
        row = _parse_financial_sheet(data, 'annual', CONTEXT)['financials'][0]
        self.assertEqual(row['amountPrecision100M']['revenue'], 1.0)
        self.assertEqual(row['amountPrecision100M']['operatingProfit'], 0.001)
        self.assertEqual(row['operatingProfit100M'], -100.25)

    def test_missing_or_invalid_sheet_contract_is_unchanged(self):
        for value in (None, [], {}, {'financeInfo': []}):
            with self.subTest(value=value):
                self.assertEqual(_parse_financial_sheet(value)['financials'], [])

    def test_row_proof_keeps_company_source_and_period_together(self):
        data = sheet()
        data['basis'] = 'CFS'
        rows = _parse_financial_sheet(data, 'annual', CONTEXT)['financials']
        for row in rows:
            proof = row['basisEvidence']
            self.assertEqual(row['companyId'], 'samsung-elec')
            self.assertEqual(row['sourceId'], 'src-live-naver-fin-005930')
            self.assertEqual(proof['companyId'], row['companyId'])
            self.assertEqual(proof['sourceId'], row['sourceId'])
            self.assertEqual(proof['period'], row['period'])
            self.assertEqual(proof['periodType'], 'annual')
            self.assertEqual(proof['url'], CONTEXT['url'])
            self.assertEqual(proof['basis'], row['basis'])

    def test_identity_conflict_preserves_source_numbers_but_not_basis(self):
        data = sheet()
        data['itemCode'] = '000660'
        data['basis'] = 'CFS'
        row = _parse_financial_sheet(data, 'annual', CONTEXT)['financials'][0]
        self.assertEqual(row['revenue100M'], 1000)
        self.assertEqual(row['basis'], 'UNKNOWN')
        self.assertEqual(row['basisEvidence']['reason'], 'company_code_mismatch')

    def test_snapshot_uses_separate_annual_and_quarter_evidence_urls(self):
        annual, quarter = sheet(), sheet()
        annual['basis'], quarter['basis'] = 'CFS', 'OFS'
        quarter['financePeriodType'] = 'quarter'
        quarter['financeInfo']['trTitleList'][0]['title'] = '2025.03.'
        quarter['financeInfo']['trTitleList'][1]['title'] = '2025.06.'
        snap = _build_live_snapshot('samsung-elec', '005930', {'stockName': '삼성전자'}, {},
                                    annual, quarter, [], [], [])
        a, q = snap['annualFinancials'][0], snap['quarterlyFinancials'][0]
        self.assertEqual(a['basis'], 'CFS')
        self.assertEqual(q['basis'], 'OFS')
        self.assertEqual(a['basisEvidence']['periodType'], 'annual')
        self.assertEqual(q['basisEvidence']['periodType'], 'quarter')
        self.assertTrue(a['basisEvidence']['url'].endswith('/annual'))
        self.assertTrue(q['basisEvidence']['url'].endswith('/quarter'))
        source = snap['sources'][0]
        self.assertEqual(source['companyId'], 'samsung-elec')
        self.assertEqual(source['sourceId'], a['sourceId'])
        self.assertEqual(source['dataEndpoints']['quarter'], q['basisEvidence']['url'])

    def test_recorded_naver_shape_without_explicit_fields_stays_unknown(self):
        snap = _build_live_snapshot('samsung-elec', '005930', {'stockName': '삼성전자'}, {},
                                    sheet(), sheet(), [], [], [])
        self.assertTrue(snap['financials'])
        self.assertTrue(all(row['basis'] == 'UNKNOWN' for row in snap['annualFinancials'] + snap['quarterlyFinancials']))
        self.assertTrue(all(row['basisEvidence']['reason'] == 'basis_not_explicit' for row in snap['financials']))


if __name__ == '__main__':
    unittest.main()
