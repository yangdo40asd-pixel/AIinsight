"""Source-bound monetary ratios; no provider/model calls or global exemptions."""
from copy import deepcopy
from decimal import Decimal
import unittest

from backend.llm.answer_validation import validate_generated_answer
from backend.services.finance.financial_service import (
    _build_dynamic_comparison, _comparison_ratio_facts, calculate_financial_summary,
)


def row(company, year, revenue, profit):
    return dict(companyId=company, period=f'{year}.12', periodType='annual', basis='CFS', currency='KRW',
                unit='조 원', revenue100M=revenue, operatingProfit100M=profit,
                revenue=revenue / 10000, operatingProfit=profit / 10000,
                operatingMargin=round(profit / revenue * 100, 2) if revenue else 0,
                sourceId='naver-' + company, basisEvidence=dict(sourceId='dart-' + company))


def fixture(reverse=False):
    companies = [dict(id='samsung-elec', name='삼성전자'), dict(id='sk-hynix', name='SK하이닉스')]
    rows = [[row('samsung-elec', 2023, 2589355, 65670), row('samsung-elec', 2024, 3008709, 327260)],
            [row('sk-hynix', 2023, 327657, -77303), row('sk-hynix', 2024, 661930, 234673)]]
    if reverse:
        companies.reverse(); rows.reverse()
    bundles = [dict(company=company, financials=series, sources=[]) for company, series in zip(companies, rows)]
    original = deepcopy(bundles)
    summaries = [calculate_financial_summary(series) for series in rows]
    comparison = _build_dynamic_comparison(*bundles, *summaries, '반도체', '2024년 두 기업 실적 비교')
    assert bundles == original
    return dict(companies=companies, financials=rows[0], peerFinancials=rows[1],
                financialSummary=summaries[0], peerFinancialSummary=summaries[1], comparison=comparison,
                liveQuotes={}, news=[], sources=[])


def claim(value='4.5', metric='매출', period='2024년', numerator='삼성전자', denominator='SK하이닉스'):
    return f'{period} {numerator}의 {metric}은 {denominator}보다 약 {value}배입니다.'


class ComparisonRatioTests(unittest.TestCase):
    def setUp(self):
        self.data = fixture()

    def assertRatioRejected(self, text, data=None):
        reasons = validate_generated_answer(text, data or self.data)
        self.assertTrue(any(r.startswith(('company_ratio_mismatch:', 'unsupported_quantity:')) for r in reasons),
                        (text, reasons))

    def test_derived_facts_keep_exact_amounts_and_explicit_source_paths(self):
        facts = self.data['comparison']['derivedFacts']
        self.assertEqual(len(facts), 4)
        fact = next(f for f in facts if f['metric'] == 'revenue' and f['numeratorCompanyId'] == 'samsung-elec')
        self.assertEqual(Decimal(fact['value']), Decimal(3008709) / Decimal(661930))
        self.assertEqual(fact['period'], '2024.12')
        self.assertEqual(fact['numerator']['sourceId'], 'naver-samsung-elec')
        self.assertEqual(fact['numerator']['basisSourceId'], 'dart-samsung-elec')
        self.assertEqual(fact['numerator']['fieldPath'], '$.financials[1].revenue100M')
        self.assertEqual(fact['denominator']['fieldPath'], '$.peerFinancials[1].revenue100M')

    def test_real_draft_shape_is_accepted_in_either_company_order_without_mutation(self):
        text = ('SK하이닉스는 2024.12 기준 매출액 66.19조 원, 영업이익 23.47조 원입니다.\n'
                '삼성전자는 같은 기간 매출액 300.9조 원, 영업이익 32.73조 원입니다.\n'
                '삼성전자의 매출액 300.9조 원이 SK하이닉스 66.19조 원보다 약 4.5배 큰 규모를 보입니다.')
        for data in (self.data, fixture(reverse=True)):
            original = deepcopy(data)
            self.assertEqual(validate_generated_answer(text, data), [])
            self.assertEqual(data, original)

    def test_existing_rounding_tolerance_accepts_4_point_5_and_rejects_4_point_6(self):
        self.assertEqual(validate_generated_answer(claim('4.5'), self.data), [])
        self.assertEqual(validate_generated_answer(claim('4.55'), self.data), [])
        self.assertRatioRejected(claim('4.6'))
        self.assertRatioRejected(claim('4.54'))

    def test_company_direction_and_comparative_word_order_are_bound(self):
        self.assertEqual(validate_generated_answer('2024년 SK하이닉스보다 삼성전자의 매출은 약 4.5배입니다.', self.data), [])
        self.assertEqual(validate_generated_answer('2024년 삼성전자의 매출은 SK하이닉스의 약 4.5배입니다.', self.data), [])
        self.assertEqual(validate_generated_answer('2024년 삼성전자의 매출은 SK하이닉스 매출의 약 4.5배입니다.', self.data), [])
        self.assertEqual(validate_generated_answer(claim('0.22', numerator='SK하이닉스', denominator='삼성전자'), self.data), [])
        self.assertRatioRejected(claim(numerator='SK하이닉스', denominator='삼성전자'))

    def test_operating_profit_ratio_is_separate_from_revenue_and_margin(self):
        self.assertEqual(validate_generated_answer(claim('1.4', metric='영업이익'), self.data), [])
        self.assertRatioRejected(claim('4.5', metric='영업이익'))
        self.assertRatioRejected(claim('4.5', metric='영업이익률'))
        self.assertRatioRejected(claim('4.5', metric='매출 성장률'))

    def test_second_comparison_clause_can_inherit_one_unambiguous_subject(self):
        text = ('삼성전자의 매출액은 SK하이닉스의 약 4.5배에 달하며, '
                '영업이익도 SK하이닉스보다 약 1.4배 높습니다.')
        for data in (self.data, fixture(reverse=True)):
            with self.subTest(companies=data['companies']):
                self.assertEqual(validate_generated_answer(text, data), [])

    def test_elliptical_second_clause_still_requires_correct_metric_direction_and_period(self):
        prefix = '삼성전자의 매출액은 SK하이닉스의 약 4.5배에 달하며, '
        for continuation in ('영업이익도 SK하이닉스보다 약 4.5배 높습니다.',
                             '영업이익도 삼성전자보다 약 1.4배 높습니다.',
                             '2025년 영업이익도 SK하이닉스보다 약 1.4배 높습니다.',
                             '영업이익과 매출도 SK하이닉스보다 약 1.4배 높습니다.'):
            with self.subTest(continuation=continuation):
                self.assertRatioRejected(prefix + continuation)

    def test_subject_inheritance_does_not_cross_sentence_or_unrelated_multiple(self):
        for prefix in ('삼성전자의 매출액은 SK하이닉스의 약 4.5배입니다. ',
                       '삼성전자 PER은 4.5배이며, '):
            with self.subTest(prefix=prefix):
                self.assertRatioRejected(prefix + '영업이익도 SK하이닉스보다 약 1.4배 높습니다.')

    def test_front_loaded_multiple_shared_by_two_metrics_is_rejected(self):
        text = ('실적 규모에서 삼성전자가 SK하이닉스보다 약 4.5배 큰 매출(300.9조 vs 66.19조)과 '
                '영업이익(32.73조 vs 23.47조)을 기록했습니다.')
        data = deepcopy(self.data)
        data['liveQuotes'] = {c['id']: dict(companyName=c['name'], per='4.5배') for c in data['companies']}
        self.assertIn('company_ratio_mismatch:4.5배', validate_generated_answer(text, data))
        normal = ('삼성전자의 매출액은 SK하이닉스의 약 4.5배에 달하며, '
                  '영업이익도 SK하이닉스보다 약 1.4배 높습니다.')
        self.assertIn('company_ratio_mismatch:4.5배', validate_generated_answer(text + '\n' + normal, data))

    def test_wrong_period_basis_and_currency_cannot_borrow_the_selected_ratio(self):
        for period in ('2025년', '2024.09', '2024년 3분기', '2024년 별도(OFS) 기준', '2024년 USD 기준'):
            with self.subTest(period=period):
                self.assertRatioRejected(claim(period=period))

    def test_ratio_number_existing_as_a_quote_does_not_waive_wrong_metric_or_period(self):
        data = deepcopy(self.data)
        data['liveQuotes'] = {c['id']: dict(companyName=c['name'], per='4.5배') for c in data['companies']}
        for text in (claim(metric='영업이익'), claim(period='2025년'), claim(numerator='SK하이닉스', denominator='삼성전자')):
            with self.subTest(text=text):
                self.assertIn('company_ratio_mismatch:4.5배', validate_generated_answer(text, data))

    def test_derived_fact_is_not_a_global_number_or_per_exemption(self):
        self.assertRatioRejected('삼성전자 PER은 4.5배입니다.')
        self.assertRatioRejected('삼성전자 매출은 약 4.5배입니다.')
        self.assertRatioRejected('2024년 매출 4.5배입니다.')
        data = deepcopy(self.data)
        data['liveQuotes']['samsung-elec'] = dict(companyName='삼성전자', per='4.5배')
        self.assertEqual(validate_generated_answer('삼성전자 PER은 4.5배입니다.', data), [])
        self.assertIn('unsupported_valuation_conclusion', validate_generated_answer('삼성전자 PER 4.5배로 저평가입니다.', data))

    def test_legacy_incompatible_or_unselected_comparison_cannot_authorize_ratio(self):
        mutations = [lambda c: c.pop('derivedFacts'), lambda c: c.pop('selection'),
                     lambda c: c.update(comparable=False), lambda c: c['selection'].update(basis='UNKNOWN')]
        for mutate in mutations:
            data = deepcopy(self.data)
            mutate(data['comparison'])
            with self.subTest(comparison=data['comparison']):
                self.assertRatioRejected(claim(), data)

    def test_fact_value_or_source_amount_path_cannot_be_forged(self):
        mutations = [lambda f: f.update(value='4.5'), lambda f: f['numerator'].update(amount100M='9999999'),
                     lambda f: f['numerator'].update(fieldPath='$.peerFinancials[1].revenue100M'),
                     lambda f: f['numerator'].update(sourceId='wrong-source'),
                     lambda f: f['numerator'].pop('fieldPath')]
        for mutate in mutations:
            data = deepcopy(self.data)
            target = next(f for f in data['comparison']['derivedFacts']
                          if f['metric'] == 'revenue' and f['numeratorCompanyId'] == 'samsung-elec')
            mutate(target)
            with self.subTest(fact=target):
                self.assertRatioRejected(claim(), data)

    def test_basis_proof_alone_does_not_supply_missing_monetary_source(self):
        data = deepcopy(self.data)
        for fact in data['comparison']['derivedFacts']:
            fact['numerator'] = dict(amount100M=fact['numerator']['amount100M'], basisSourceId='basis-only')
        self.assertRatioRejected(claim(), data)

    def test_original_array_path_can_prove_amount_without_a_source_id(self):
        data = deepcopy(self.data)
        for rows in (data['financials'], data['peerFinancials']):
            for value in rows:
                value.pop('sourceId')
        companies = data['companies']
        data['comparison'] = _build_dynamic_comparison(
            dict(company=companies[0], financials=data['financials'], sources=[]),
            dict(company=companies[1], financials=data['peerFinancials'], sources=[]),
            data['financialSummary'], data['peerFinancialSummary'], '반도체', '2024년 비교')
        self.assertEqual(validate_generated_answer(claim(), data), [])

    def test_changed_original_amount_invalidates_previously_computed_ratio(self):
        data = deepcopy(self.data)
        data['financials'][1]['revenue100M'] = 9999999
        self.assertRatioRejected(claim(), data)

    def test_negative_or_zero_money_never_creates_that_metric_ratio(self):
        for profit in (-10, 0):
            a, b = [row('a', 2024, 100, 20)], [row('b', 2024, 50, profit)]
            companies = [dict(id='a', name='한빛'), dict(id='b', name='새롬')]
            comparison = _build_dynamic_comparison(
                dict(company=companies[0], financials=a, sources=[]), dict(company=companies[1], financials=b, sources=[]),
                calculate_financial_summary(a), calculate_financial_summary(b), '기업', '2024년 비교')
            self.assertTrue(comparison['comparable'])
            self.assertEqual({f['metric'] for f in comparison['derivedFacts']}, {'revenue'})
            data = dict(companies=companies, financials=a, peerFinancials=b, comparison=comparison)
            self.assertRatioRejected('2024년 한빛의 영업이익은 새롬보다 2배입니다.', data)

    def test_nonfinite_values_and_mismatched_basis_do_not_produce_facts(self):
        a, b = row('a', 2024, 100, 20), row('b', 2024, 50, 10)
        bundles = [dict(company=dict(id='a'), financials=[a]), dict(company=dict(id='b'), financials=[b])]
        selection = dict(toPeriod='2024.12', basis='CFS', periodType='annual', currency='KRW')
        for nonfinite in ('NaN', 'Infinity', '-Infinity'):
            a.update(revenue100M=nonfinite, operatingProfit100M=nonfinite)
            self.assertEqual(_comparison_ratio_facts(*bundles, a, b, selection), [])
        a.update(revenue100M=100, operatingProfit100M=20, basis='OFS')
        self.assertEqual(_comparison_ratio_facts(*bundles, a, b, selection), [])


if __name__ == '__main__':
    unittest.main()
