"""Approved comparison calculations extend evidence without promoting prose."""
from copy import deepcopy
import unittest

from backend.llm.answer_validation import validate_generated_answer, _annual_transitions, _owner_evidence, _selected_comparison_summaries
from backend.services.finance.financial_service import _build_dynamic_comparison, calculate_financial_summary


def row(year, revenue, profit):
    return dict(period=str(year), periodType='annual', basis='CFS', currency='KRW', unit='억 원',
                revenue=revenue, revenue100M=revenue, operatingProfit=profit, operatingProfit100M=profit,
                operatingMargin=profit / revenue * 100)


def fixture():
    a = [row(2023, 100, 10), row(2024, 120, 18), row(2025, 200, 40)]
    b = [row(2023, 300, 60), row(2024, 350, 70), row(2025, 500, 150)]
    companies = [dict(id='alpha', name='한빛반도체'), dict(id='beta', name='새롬메모리')]
    sums = [calculate_financial_summary(a), calculate_financial_summary(b)]
    comparison = _build_dynamic_comparison(dict(company=companies[0], financials=a, sources=[]),
                                          dict(company=companies[1], financials=b, sources=[]),
                                          *sums, '동종기업', request_message='2025년 대비 2023년 두 기업 비교')
    return dict(companies=companies, financials=a, peerFinancials=b, financialSummary=sums[0],
                peerFinancialSummary=sums[1], comparison=comparison, news=[])


class ComparisonValidationTests(unittest.TestCase):
    def setUp(self):
        self.evidence = fixture()

    def test_reverse_selected_calculation_is_accepted_without_changing_original_summary(self):
        original = deepcopy(self.evidence)
        text = ('한빛반도체의 2025년 대비 2023년 매출 증감률은 -50%, 영업이익 증감률은 -75%입니다.\n'
                '새롬메모리의 2025년 대비 2023년 매출 증감률은 -40%, 영업이익 증감률은 -60%입니다.')
        self.assertEqual(validate_generated_answer(text, self.evidence), [])
        self.assertEqual(self.evidence, original)
        self.assertEqual(self.evidence['financialSummary']['latestPeriod'], '2025')
        self.assertEqual(self.evidence['comparison']['financialSummaries']['alpha']['latestPeriod'], '2023')

    def test_selected_margin_change_and_levels_remain_distinct(self):
        self.assertEqual(validate_generated_answer(
            '한빛반도체의 2025년 대비 2023년 영업이익률은 20%에서 10%로 바뀌었고 변화는 -10%p입니다.',
            self.evidence), [])
        reasons = validate_generated_answer(
            '한빛반도체의 2025년 대비 2023년 영업이익률 변화는 10%p입니다.', self.evidence)
        self.assertIn('period_growth_mismatch:alpha:2025->2023:marginChangePpt', reasons)

    def test_wrong_reverse_rate_is_rejected_even_when_it_exists_as_other_metric(self):
        reasons = validate_generated_answer(
            '한빛반도체의 2025년 대비 2023년 매출 증감률은 -75%입니다.', self.evidence)
        self.assertIn('period_growth_mismatch:alpha:2025->2023:revenueGrowthRate', reasons)
        self.assertFalse(any(r.startswith('unsupported_quantity:') for r in reasons))

    def test_selected_rate_cannot_be_used_for_opposite_period_direction(self):
        reasons = validate_generated_answer(
            '한빛반도체의 2023년 대비 2025년 매출 증감률은 -50%입니다.', self.evidence)
        self.assertIn('period_growth_mismatch:alpha:2023->2025:revenueGrowthRate', reasons)

    def test_peer_selected_rate_cannot_authorize_target_rate(self):
        reasons = validate_generated_answer(
            '한빛반도체의 2025년 대비 2023년 매출 증감률은 -40%입니다.', self.evidence)
        self.assertIn('company_quantity_mismatch:alpha:-40%', reasons)
        self.assertIn('period_growth_mismatch:alpha:2025->2023:revenueGrowthRate', reasons)
        self.assertFalse(any(r.startswith('unsupported_quantity:') for r in reasons))

    def test_parallel_companies_keep_selected_rate_ownership(self):
        prefix = '한빛반도체와 새롬메모리의 2025년 대비 2023년 매출 증감률은 각각 '
        self.assertEqual(validate_generated_answer(prefix + '-50%, -40%입니다.', self.evidence), [])
        reasons = validate_generated_answer(prefix + '-40%, -50%입니다.', self.evidence)
        self.assertIn('period_growth_mismatch:alpha:2025->2023:revenueGrowthRate', reasons)
        self.assertIn('period_growth_mismatch:beta:2025->2023:revenueGrowthRate', reasons)

    def test_company_scoping_carries_only_that_company_calculation(self):
        scoped = _owner_evidence(self.evidence, 0)
        self.assertEqual(set(scoped['comparison']['financialSummaries']), {'alpha'})
        self.assertEqual(set(_selected_comparison_summaries(scoped)), {'alpha'})
        reasons = validate_generated_answer('한빛반도체 매출 증감률은 -40%입니다.', scoped)
        self.assertIn('unsupported_quantity:-40%', reasons)

    def test_original_money_company_and_year_binding_remains_enforced(self):
        self.assertEqual(validate_generated_answer('한빛반도체의 2023년 매출은 100억 원입니다.', self.evidence), [])
        self.assertIn('company_quantity_mismatch:alpha:300억 원', validate_generated_answer(
            '한빛반도체의 2023년 매출은 300억 원입니다.', self.evidence))
        self.assertIn('period_metric_mismatch:alpha:2025:revenue', validate_generated_answer(
            '한빛반도체의 2025년 매출은 100억 원입니다.', self.evidence))

    def test_incompatible_or_legacy_comparison_does_not_authorize_new_quantities(self):
        mutations = [lambda c: c.update(comparable=False), lambda c: c.pop('selection'),
                     lambda c: c.update(selection=['malformed']),
                     lambda c: c['selection'].update(basis='UNKNOWN'),
                     lambda c: c['selection'].update(currency='UNKNOWN'),
                     lambda c: c['selection'].update(periodType='unknown')]
        for mutate in mutations:
            data = deepcopy(self.evidence)
            mutate(data['comparison'])
            with self.subTest(comparison=data['comparison']):
                self.assertIn('unsupported_quantity:-50%', validate_generated_answer(
                    '한빛반도체의 2025년 대비 2023년 매출 증감률은 -50%입니다.', data))

    def test_summary_with_wrong_company_or_interval_is_not_trusted(self):
        mutations = [lambda c: c['financialSummaries']['alpha'].update(latestPeriod='2024'),
                     lambda c: c['financialSummaries']['alpha'].update(prevPeriod='2024'),
                     lambda c: c['financialSummaries']['alpha']['periodTransitions'][0].update(fromPeriod='2024'),
                     lambda c: c['financialSummaries'].update(outsider=c['financialSummaries'].pop('alpha'))]
        for mutate in mutations:
            data = deepcopy(self.evidence)
            mutate(data['comparison'])
            with self.subTest(comparison=data['comparison']):
                self.assertIn('unsupported_quantity:-50%', validate_generated_answer(
                    '한빛반도체의 2025년 대비 2023년 매출 증감률은 -50%입니다.', data))

    def test_comparison_prose_metrics_and_arbitrary_summary_text_are_not_numeric_sources(self):
        data = deepcopy(self.evidence)
        data['comparison']['summary'] = '매출 9,999억 원, 증가율 999.9%'
        data['comparison']['metrics'].append(dict(metricName='매출', comp1Value='9,999억 원', comp2Value='999.9%'))
        data['comparison']['financialSummaries']['alpha']['trendSummary'] = '매출 9,999억 원, 증가율 999.9%'
        data['comparison']['financialSummaries']['alpha']['extra'] = '9,999억 원 / 999.9%'
        reasons = validate_generated_answer('한빛반도체 매출 9,999억 원, 증가율 999.9%입니다.', data)
        self.assertIn('unsupported_quantity:9,999억 원', reasons)
        self.assertIn('unsupported_quantity:999.9%', reasons)

    def test_extra_transition_outside_selection_does_not_authorize_a_number(self):
        data = deepcopy(self.evidence)
        data['comparison']['financialSummaries']['alpha']['periodTransitions'].append(
            dict(fromPeriod='2020', toPeriod='2021', revenueGrowthRate=-99.9, marginChangePpt=-99.9))
        reasons = validate_generated_answer('한빛반도체 매출 증감률은 -99.9%입니다.', data)
        self.assertIn('unsupported_quantity:-99.9%', reasons)

    def test_original_intervals_are_retained_alongside_selected_interval(self):
        transitions = _annual_transitions(self.evidence)['alpha']
        self.assertIn(('2025', '2023'), [(t['fromPeriod'], t['toPeriod']) for t in transitions])
        self.assertIn(('2023', '2024'), [(t['fromPeriod'], t['toPeriod']) for t in transitions])
        self.assertEqual(validate_generated_answer(
            '한빛반도체의 2023년 대비 2024년 매출은 20% 증가했습니다.', self.evidence), [])

    def test_selected_quarter_interval_is_not_flattened_into_annual_years(self):
        data = deepcopy(self.evidence)
        for rows in (data['financials'], data['peerFinancials']):
            for value in rows:
                value.update(period=value['period'] + '.09', periodType='quarter')
        companies = data['companies']
        data['financialSummary'] = calculate_financial_summary(data['financials'])
        data['peerFinancialSummary'] = calculate_financial_summary(data['peerFinancials'])
        data['comparison'] = _build_dynamic_comparison(
            dict(company=companies[0], financials=data['financials'], sources=[]),
            dict(company=companies[1], financials=data['peerFinancials'], sources=[]),
            data['financialSummary'], data['peerFinancialSummary'], '동종기업',
            request_message='2025년 3분기 대비 2023년 3분기 비교')
        self.assertTrue(data['comparison']['comparable'])
        self.assertEqual(_annual_transitions(data), {})

    def test_valid_news_forecast_and_other_original_year_are_not_rejected_as_outside_selection(self):
        data = deepcopy(self.evidence)
        data['news'] = [dict(companyName='한빛반도체', title='2026년 전망',
                             summary='2025년 대비 2026년 매출 12.3% 증가를 전망했습니다.')]
        self.assertEqual(validate_generated_answer(
            '한빛반도체는 2025년 대비 2026년 매출 12.3% 증가를 전망했습니다.', data), [])
        self.assertEqual(validate_generated_answer('한빛반도체의 2024년 매출은 120억 원입니다.', data), [])


if __name__ == '__main__':
    unittest.main()
