"""Offline period selection contracts for peer comparisons; no data/model calls."""
import asyncio
from copy import deepcopy
import unittest
from unittest.mock import AsyncMock, patch

from backend.services.finance.financial_service import _build_dynamic_comparison, calculate_financial_summary, plan_evidence
from backend.services.finance.financial_periods import requested_periods
from backend.services.chat.orchestrator import process_chat_message, synthesize_dynamic_financial_answer
from backend.services.chat.response_scope import select_response_evidence
from db.repositories import InMemoryConversationRepository, InMemoryAnalysisResultRepository


def row(period, revenue=100, profit=10, **metadata):
    result = dict(period=str(period), revenue=revenue, operatingProfit=profit,
                  revenue100M=revenue, operatingProfit100M=profit,
                  operatingMargin=profit / revenue * 100 if revenue else 0,
                  unit='억 원', basis='CFS', currency='KRW', periodType='annual')
    result.update(metadata)
    return result


def bundle(name, rows):
    return dict(company=dict(id=name, name=name, themeId='semiconductor'), financials=rows,
                annualFinancials=[r for r in rows if r['periodType'] == 'annual'],
                quarterlyFinancials=[r for r in rows if r['periodType'] == 'quarter'],
                news=[], sources=[dict(sourceId='source-' + name)], priceHistory=[], liveSnapshot=None,
                isLive=False, fetchFailed=False)


def compare(a, b, message=''):
    return _build_dynamic_comparison(bundle('A', a), bundle('B', b),
                                     calculate_financial_summary(a), calculate_financial_summary(b),
                                     '동종기업', request_message=message)


def evidence(a, b, message=''):
    return dict(companies=[bundle('A', a)['company'], bundle('B', b)['company']],
                financials=a, annualFinancials=a, quarterlyFinancials=[], peerFinancials=b,
                financialSummary=calculate_financial_summary(a), peerFinancialSummary=calculate_financial_summary(b),
                comparison=compare(a, b, message), sources=[dict(sourceId='source-A'), dict(sourceId='source-B')])


def conversation_evidence(message):
    a, b = [row(2023, 90), row(2024, 100), row(2025, 120)], [row(2023, 180), row(2024, 200), row(2025, 230)]
    data = evidence(a, b, message)
    companies = [dict(id='samsung-elec', name='삼성전자', themeId='semiconductor'),
                 dict(id='sk-hynix', name='SK하이닉스', themeId='semiconductor')]
    data['companies'] = companies
    data['comparison'] = _build_dynamic_comparison(
        dict(company=companies[0], financials=a, sources=[]),
        dict(company=companies[1], financials=b, sources=[]),
        data['financialSummary'], data['peerFinancialSummary'], '반도체', request_message=message)
    return data


class ComparisonPeriodTests(unittest.TestCase):
    def test_default_selects_latest_common_confirmed_period_and_recalculates_values(self):
        a = [row(2023, 90), row(2024, 100), row(2025, 999)]
        b = [row(2023, 180), row(2024, 200)]
        data = evidence(a, b)
        original = deepcopy(data)
        comparison = data['comparison']
        self.assertTrue(comparison['comparable'])
        self.assertEqual(comparison['selection'], dict(fromPeriod='2023', toPeriod='2024', basis='CFS',
                                                      periodType='annual', currency='KRW', requested=[], requestMessage=''))
        self.assertEqual(comparison['metrics'][0]['comp1Value'], '100억 원')
        self.assertIn('2024 동일 결산', comparison['summary'])
        self.assertNotIn('999', comparison['summary'])
        view = select_response_evidence('두 기업 실적 비교', 'compare', data)
        for key in ('financials', 'peerFinancials'):
            self.assertEqual([r['period'] for r in view[key]], ['2023', '2024'])
        self.assertEqual(view['financialSummary']['latestPeriod'], '2024')
        self.assertEqual(comparison['financialSummaries']['A'], view['financialSummary'])
        self.assertEqual(comparison['financialSummaries']['B'], view['peerFinancialSummary'])
        self.assertEqual(view['comparison'], comparison)
        self.assertEqual(data, original)
        self.assertEqual(data['financialSummary']['latestPeriod'], '2025')

    def test_truly_missing_common_period_is_incompatible(self):
        result = compare([row(2025)], [row(2024)])
        self.assertFalse(result['comparable'])
        self.assertEqual(result['metrics'], [])
        self.assertIsNone(result['selection']['toPeriod'])

    def test_explicit_single_year_is_not_replaced_or_expanded_to_growth(self):
        a, b = [row(2024, 100), row(2025, 999)], [row(2024, 200), row(2025, 2222)]
        message = '2024년 두 기업 실적 비교해줘'
        data = evidence(a, b, message)
        result = data['comparison']
        self.assertTrue(result['comparable'])
        self.assertEqual(result['selection']['toPeriod'], '2024')
        self.assertIsNone(result['selection']['fromPeriod'])
        self.assertFalse(result['growthComparable'])
        self.assertEqual(result['selection']['requestMessage'], message)
        self.assertFalse(any(m['metricName'].startswith('매출 성장률') for m in result['metrics']))
        self.assertNotIn('대비', result['metrics'][1]['comp1Value'])
        view = select_response_evidence(message, 'compare', data)
        self.assertEqual([r['period'] for r in view['financials']], ['2024'])
        self.assertEqual(view['financialSummary']['latestPeriod'], '2024')
        answer = synthesize_dynamic_financial_answer(message, 'compare', False, data)
        self.assertIn('2024 연간 실적(연결)', answer)
        self.assertNotIn('2025', answer)

    def test_unavailable_requested_year_or_forecast_never_falls_back_to_common_older_year(self):
        a = [row(2024), row(2025)]
        for b in ([row(2024)], [row(2024), row(2025, isConsensus=True)],
                  [row(2024), row('2025(E)')], [row(2024), row(2025, kind='forecast')]):
            with self.subTest(b=b):
                result = compare(a, b, '2025년 비교해줘')
                self.assertFalse(result['comparable'])
                self.assertEqual(result['selection']['requested'], ['2025'])
                self.assertIsNone(result['selection']['toPeriod'])
                self.assertIn('요청 기간', result['mismatchReason'])

    def test_requested_start_is_not_replaced_by_another_common_start(self):
        result = compare([row(2022), row(2025)], [row(2022), row(2024), row(2025)],
                         '2023년 대비 2025년 두 기업 비교')
        self.assertFalse(result['comparable'])
        self.assertEqual(result['selection']['requested'], ['2023', '2025'])
        self.assertIn('2023', result['mismatchReason'])

    def test_target_before_base_wording_normalizes_direction(self):
        a, b = [row(2024, 100), row(2025, 120)], [row(2024, 200), row(2025, 220)]
        for base in ('대비', '보다', '에 비해'):
            message = f'2025년 두 기업 매출은 2024년 {base} 비교해줘'
            with self.subTest(base=base):
                self.assertEqual(requested_periods(message), ['2024', '2025'])
                data = evidence(a, b, message)
                self.assertEqual(data['comparison']['selection']['fromPeriod'], '2024')
                self.assertEqual(data['comparison']['selection']['toPeriod'], '2025')
                growth = next(m for m in data['comparison']['metrics'] if m['metricName'].startswith('매출 성장률'))
                self.assertEqual(growth['comp1Value'], '+20.0%')

    def test_explicit_reverse_interval_is_not_sorted(self):
        a, b = [row(2023, 100), row(2025, 200)], [row(2023, 200), row(2025, 250)]
        message = '2025년 대비 2023년 두 기업 비교'
        data = evidence(a, b, message)
        self.assertEqual(data['comparison']['selection']['fromPeriod'], '2025')
        self.assertEqual(data['comparison']['selection']['toPeriod'], '2023')
        view = select_response_evidence(message, 'compare', data)
        self.assertEqual(view['financialSummary']['latestPeriod'], '2023')
        self.assertEqual(view['financialSummary']['prevPeriod'], '2025')
        self.assertEqual(view['financialSummary']['revenueGrowthRate'], -50)
        self.assertEqual(view['peerFinancialSummary']['revenueGrowthRate'], -20)
        self.assertEqual(data['comparison']['financialSummaries']['A']['revenueGrowthRate'], -50)
        self.assertEqual(data['financialSummary']['latestPeriod'], '2025')

    def test_growth_uses_latest_common_start_not_each_company_previous_period(self):
        a = [row(2022, 100), row(2024, 180), row(2025, 200)]
        b = [row(2022, 50), row(2023, 120), row(2025, 150)]
        data = evidence(a, b)
        self.assertTrue(data['comparison']['growthComparable'])
        self.assertEqual(data['comparison']['selection']['fromPeriod'], '2022')
        growth = next(m for m in data['comparison']['metrics'] if m['metricName'].startswith('매출 성장률'))
        self.assertEqual((growth['comp1Value'], growth['comp2Value']), ('+100.0%', '+200.0%'))
        view = select_response_evidence('두 기업 비교', 'compare', data)
        self.assertEqual([r['period'] for r in view['financials']], ['2022', '2025'])
        self.assertEqual([r['period'] for r in view['peerFinancials']], ['2022', '2025'])

    def test_no_common_start_allows_only_level_comparison(self):
        result = compare([row(2023), row(2025, 140)], [row(2024), row(2025, 130)])
        self.assertTrue(result['comparable'])
        self.assertFalse(result['growthComparable'])
        self.assertIsNone(result['selection']['fromPeriod'])
        self.assertFalse(any(m['metricName'].startswith('매출 성장률') for m in result['metrics']))
        self.assertNotIn('대비', result['metrics'][1]['comp1Value'])

    def test_compatibility_metadata_remains_strict(self):
        for metadata in (dict(basis='OFS'), dict(basis='UNKNOWN'), dict(periodType='quarter'),
                         dict(periodType='unknown'), dict(currency='USD'), dict(isConsensus=True)):
            a, b = row('2025.12'), row('2025.12', **metadata)
            with self.subTest(metadata=metadata):
                self.assertFalse(compare([a], [b])['comparable'])
        self.assertFalse(compare([row(2025, basis='UNKNOWN')], [row(2025, basis='UNKNOWN')])['comparable'])
        for metadata in (dict(period=''), dict(currency='UNKNOWN'), dict(currency=None), dict(periodType='monthly')):
            unknown = row(2025)
            unknown.update(metadata)
            with self.subTest(unknown=metadata):
                self.assertFalse(compare([unknown], [deepcopy(unknown)])['comparable'])
        self.assertTrue(compare([row(2025, basis='OFS')], [row(2025, basis='OFS')])['comparable'])

    def test_start_metadata_must_match_target_and_other_company(self):
        for metadata in (dict(basis='OFS'), dict(basis='UNKNOWN'), dict(currency='USD'),
                         dict(periodType='quarter'), dict(isConsensus=True)):
            with self.subTest(metadata=metadata):
                result = compare([row(2024), row(2025)], [row(2024, **metadata), row(2025)])
                self.assertTrue(result['comparable'])
                self.assertFalse(result['growthComparable'])
                explicit = compare([row(2024), row(2025)], [row(2024, **metadata), row(2025)],
                                   '2024년 대비 2025년 비교')
                self.assertFalse(explicit['comparable'])

    def test_same_quarter_normal_and_annual_substitution_forbidden(self):
        a = [row('2025.06', periodType='quarter'), row('2025.09', 120, periodType='quarter')]
        b = [row('2025.06', 200, periodType='quarter'), row('2025.09', 230, periodType='quarter')]
        result = compare(a, b, '2025년 3분기 두 기업 비교')
        self.assertTrue(result['comparable'])
        self.assertEqual(result['selection']['toPeriod'], '2025.09')
        self.assertEqual(result['selection']['periodType'], 'quarter')
        self.assertFalse(compare(a, b, '2025년 실적 비교')['comparable'])
        self.assertFalse(compare(a, [row('2025.09')], '2025년 3분기 비교')['comparable'])

    def test_currency_same_units_may_differ_but_zero_start_has_no_growth(self):
        a = row(2025, 1, .1, unit='조 원')
        a.pop('revenue100M'); a.pop('operatingProfit100M')
        result = compare([a], [row(2025, 10000, 1000)])
        self.assertTrue(result['comparable'])
        self.assertEqual(result['metrics'][0]['comp1Value'], result['metrics'][0]['comp2Value'])
        result = compare([row(2024, 0, 0), row(2025)], [row(2024), row(2025)])
        self.assertTrue(result['comparable'])
        self.assertFalse(result['growthComparable'])

    def test_explicit_quarter_growth_preserves_same_period_type_and_direction(self):
        a = [row('2024.09', 100, periodType='quarter'), row('2025.09', 120, periodType='quarter')]
        b = [row('2024.09', 200, periodType='quarter'), row('2025.09', 230, periodType='quarter')]
        message = '2025년 3분기 두 기업 실적을 2024년 3분기 대비 비교'
        data = evidence(a, b, message)
        self.assertTrue(data['comparison']['growthComparable'])
        self.assertEqual(data['comparison']['selection']['fromPeriod'], '2024.09')
        self.assertEqual(data['comparison']['selection']['toPeriod'], '2025.09')
        self.assertEqual(data['comparison']['financialSummaries']['A']['revenueGrowthRate'], 20)
        view = select_response_evidence(message, 'compare', data)
        self.assertEqual(view['financialSummary']['periodTransitions'][0]['label'], '2024.09 → 2025.09')

    def test_ambiguous_same_period_basis_is_not_chosen_by_row_order(self):
        a, b = [row(2025), row(2025, basis='OFS')], [row(2025), row(2025, basis='OFS')]
        self.assertFalse(compare(a, b)['comparable'])

    def test_conflicting_duplicate_target_values_are_never_chosen_by_row_order(self):
        original = row(2025, 100, 10, netIncome100M=20)
        for changes in (dict(revenue100M=999), dict(operatingProfit100M=99),
                        dict(netIncome100M=99), dict(operatingMargin=99)):
            duplicate = dict(original, **changes)
            for repeated in ([original, duplicate], [duplicate, original]):
                for side in ('A', 'B'):
                    a, b = ([row(2024)] + repeated, [row(2024), row(2025, 200)])
                    if side == 'B':
                        a, b = b, a
                    with self.subTest(changes=changes, side=side, order=repeated):
                        result = compare(a, b)
                        self.assertFalse(result['comparable'])
                        self.assertEqual(result['metrics'], [])
                        self.assertIn('종료 기간(2025)', result['mismatchReason'])
                        self.assertIn('중복 재무 값 불일치', result['mismatchReason'])

    def test_conflicting_duplicate_start_cannot_authorize_arbitrary_growth(self):
        a = [row(2023, 90), row(2024, 100), row(2024, 999), row(2025, 120)]
        b = [row(2023, 180), row(2024, 200), row(2025, 220)]
        for message in ('', '2024년 대비 2025년 두 기업 비교'):
            with self.subTest(message=message):
                result = compare(a, b, message)
                self.assertFalse(result['comparable'])
                self.assertIn('시작 기간(2024)', result['mismatchReason'])

    def test_same_values_with_different_source_ids_are_compatible(self):
        a = [row(2024, 100, sourceId='one'), row(2024, 100, sourceId='two'),
             row(2025, 120, sourceId='three'), row(2025, 120, sourceId='four')]
        b = [row(2024, 200), row(2025, 220)]
        original = deepcopy(a)
        result = compare(a, b)
        self.assertTrue(result['comparable'])
        self.assertTrue(result['growthComparable'])
        self.assertEqual(result['financialSummaries']['A']['revenueGrowthRate'], 20)
        self.assertEqual(a, original)

    def test_equivalent_display_units_and_raw_amounts_are_not_false_conflicts(self):
        trillion = row(2025, 1, .1, unit='조 원', sourceId='trillion')
        trillion.pop('revenue100M'); trillion.pop('operatingProfit100M')
        hundred_million = row(2025, 10000, 1000, sourceId='hundred-million')
        result = compare([trillion, hundred_million], [row(2025, 20000, 2000)])
        self.assertTrue(result['comparable'])


class ComparisonWiringTests(unittest.TestCase):
    def test_plan_preserves_raw_snapshot_and_passes_explicit_request_to_selection(self):
        a, b = [row(2024, 100), row(2025, 999)], [row(2024, 200), row(2025, 2222)]
        bundles = [bundle('A', a), bundle('B', b)]
        original = deepcopy(bundles)
        message = '2024년 두 기업 비교'
        with patch('backend.services.finance.financial_service._load_company_bundle', AsyncMock(side_effect=bundles)):
            data = asyncio.run(plan_evidence('compare', target_company_ids=['A', 'B'], request_message=message))
        self.assertEqual(data['comparison']['selection']['toPeriod'], '2024')
        self.assertEqual(data['financials'], a)
        self.assertEqual(data['peerFinancials'], b)
        self.assertEqual(data['financialSummary']['latestPeriod'], '2025')
        self.assertEqual(data['sources'], [dict(sourceId='source-A'), dict(sourceId='source-B')])
        self.assertEqual(bundles, original)

    def test_orchestrator_forwards_the_original_question(self):
        async def run():
            message = '삼성전자와 SK하이닉스의 2024년 실적 비교해줘'
            data = evidence([row(2024)], [row(2024)], message)
            data['comparison'].update(comparable=False, summary='비교 보류')
            plan = AsyncMock(return_value=data)
            model = AsyncMock(side_effect=AssertionError('model call'))
            with patch('backend.services.chat.orchestrator.conversation_repo', InMemoryConversationRepository()), \
                 patch('backend.services.chat.orchestrator.analysis_result_repo', InMemoryAnalysisResultRepository()), \
                 patch('backend.services.chat.orchestrator.plan_evidence', plan), \
                 patch('backend.services.chat.orchestrator.generate_response', model):
                await process_chat_message(message)
            self.assertEqual(plan.await_args.kwargs['request_message'], message)
            model.assert_not_awaited()
        asyncio.run(run())

    def test_summary_with_new_explicit_year_replans_instead_of_reusing_old_selection(self):
        async def run():
            first_question = '삼성전자와 SK하이닉스의 2024년 실적 비교해줘'
            next_question = '2025년 비교 내용을 세 줄로 요약해줘'
            first_data, next_data = conversation_evidence(first_question), conversation_evidence(next_question)
            plan = AsyncMock(side_effect=[first_data, next_data])
            model = AsyncMock(return_value=dict(text=first_data['comparison']['summary'], mode='groq', model='offline-test'))
            results = InMemoryAnalysisResultRepository()
            with patch('backend.services.chat.orchestrator.conversation_repo', InMemoryConversationRepository()), \
                 patch('backend.services.chat.orchestrator.analysis_result_repo', results), \
                 patch('backend.services.chat.orchestrator.plan_evidence', plan), \
                 patch('backend.services.chat.orchestrator.generate_response', model):
                first = await process_chat_message(first_question)
                reply = await process_chat_message(next_question, first['conversationId'])
                old = await results.get_result(first['result']['resultId'])
            self.assertEqual(plan.await_count, 2)
            self.assertEqual(plan.await_args.kwargs['request_message'], next_question)
            model.assert_not_awaited()
            self.assertEqual(old['comparison']['selection']['toPeriod'], '2024')
            self.assertEqual(reply['result']['comparison']['selection']['toPeriod'], '2025')
            self.assertNotIn('2024', reply['message']['content'])
            self.assertIn('2025', reply['message']['content'])
        asyncio.run(run())

    def test_plain_or_same_period_summary_reuses_snapshot_for_generation(self):
        async def run(next_question):
            first_question = '삼성전자와 SK하이닉스의 2024년 실적 비교해줘'
            data = conversation_evidence(first_question)
            plan = AsyncMock(return_value=data)
            model = AsyncMock(return_value=dict(text=data['comparison']['summary'], mode='groq', model='offline-test'))
            with patch('backend.services.chat.orchestrator.conversation_repo', InMemoryConversationRepository()), \
                 patch('backend.services.chat.orchestrator.analysis_result_repo', InMemoryAnalysisResultRepository()), \
                 patch('backend.services.chat.orchestrator.plan_evidence', plan), \
                 patch('backend.services.chat.orchestrator.generate_response', model):
                first = await process_chat_message(first_question)
                reply = await process_chat_message(next_question, first['conversationId'])
            self.assertEqual(plan.await_count, 1)
            model.assert_awaited_once()
            self.assertEqual(reply['result']['comparison']['selection'], first['result']['comparison']['selection'])
            self.assertIn('2024', reply['message']['content'])
            self.assertNotIn('2025', reply['message']['content'])
        for question in ('세 줄로 요약해줘', '2024년 비교 내용을 세 줄로 요약해줘'):
            with self.subTest(question=question):
                asyncio.run(run(question))

    def test_source_description_reflects_optional_dart_basis_check(self):
        answer = synthesize_dynamic_financial_answer('자료 출처가 뭐야?', 'general', False, {})
        self.assertIn('네이버 증권', answer)
        self.assertIn('OpenDART 원금액과 대조', answer)
        self.assertIn('재무 숫자를 교체하지 않습니다', answer)
        self.assertIn('KRX 직접 연동은 제공하지 않습니다', answer)
        self.assertNotIn('OpenDART나 KRX를 직접 조회하는 방식은 아닙니다', answer)

    def test_single_company_explicit_period_summary_preserves_one_data_query(self):
        async def run():
            question = '삼성전자 2023년 대비 2025년 실적 분석해줘'
            data = conversation_evidence(question)
            data['companies'] = data['companies'][:1]
            data['comparison'] = None
            data['peerFinancials'] = []
            data['peerFinancialSummary'] = None
            plan = AsyncMock(return_value=data)
            model = AsyncMock(return_value=dict(text='삼성전자의 2023년 대비 2025년 매출은 90억 원에서 120억 원으로 증가했습니다.',
                                               mode='groq', model='offline-test'))
            with patch('backend.services.chat.orchestrator.conversation_repo', InMemoryConversationRepository()), \
                 patch('backend.services.chat.orchestrator.analysis_result_repo', InMemoryAnalysisResultRepository()), \
                 patch('backend.services.chat.orchestrator.plan_evidence', plan), \
                 patch('backend.services.chat.orchestrator.generate_response', model):
                first = await process_chat_message(question)
                reply = await process_chat_message('2023년 대비 2025년 실적을 세 줄로 요약해줘', first['conversationId'])
            self.assertEqual(plan.await_count, 1)
            self.assertEqual(model.await_count, 2)
            self.assertEqual(reply['result']['financials'], first['result']['financials'])
            self.assertIsNone(reply['result']['comparison'])
        asyncio.run(run())


if __name__ == '__main__':
    unittest.main()
