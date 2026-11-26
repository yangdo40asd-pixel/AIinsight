"""Selected comparison summaries must never reuse a primary-only latest year."""
import asyncio
from copy import deepcopy
import unittest
from unittest.mock import AsyncMock, patch

from backend.services.chat.answer_policy import summarize_previous_answer, _selected_transition, explain_profit_change
from backend.services.chat.answer_presentation import build_answer_sections
from backend.services.finance.financial_service import _build_dynamic_comparison, calculate_financial_summary
from backend.services.chat.orchestrator import process_chat_message
from db.repositories import InMemoryConversationRepository, InMemoryAnalysisResultRepository


def row(period, revenue, profit, period_type='annual'):
    return dict(period=period, periodType=period_type, basis='CFS', currency='KRW', unit='억 원',
                revenue=revenue, revenue100M=revenue, operatingProfit=profit, operatingProfit100M=profit,
                operatingMargin=profit / revenue * 100)


def fixture(question='', reverse=False, real=False):
    a = [row('2023', 100, 10), row('2024', 120, 24), row('2025', 160, 48)]
    b = [row('2023', 80, 8), row('2024', 100, 15)]
    ca = dict(id='hanbit-semi', name='한빛반도체', themeId='semiconductor')
    cb = dict(id='saerom-memo', name='새롬메모리', themeId='semiconductor')
    if real:
        ca = dict(id='samsung-elec', name='삼성전자', themeId='semiconductor')
        cb = dict(id='sk-hynix', name='SK하이닉스', themeId='semiconductor')
    if reverse:
        a, b, ca, cb = b, a, cb, ca
    sa, sb = calculate_financial_summary(a), calculate_financial_summary(b)
    comp = _build_dynamic_comparison(dict(company=ca, financials=a, sources=[]),
                                     dict(company=cb, financials=b, sources=[]), sa, sb, '반도체', request_message=question)
    previous = '공통 기간의 실적을 비교했습니다.\n\n실적 흐름\n두 기업의 재무값을 같은 기간으로 살펴봤습니다.'
    return dict(companies=[ca, cb], financials=a, annualFinancials=a, quarterlyFinancials=[],
                peerFinancials=b, financialSummary=sa, peerFinancialSummary=sb, comparison=comp,
                previousAnswer=previous, previousSections=build_answer_sections(previous, 'compare'),
                previousQuestion=question, news=[], sources=[], liveQuotes={})


class ComparisonSummaryTests(unittest.TestCase):
    def test_explicit_comparison_fallback_describes_both_periods_for_each_company(self):
        data = fixture("2023년과 2024년 연간 실적을 비교해줘")
        comparison = data["comparison"]
        self.assertTrue(comparison["comparable"])
        answer = comparison["summary"]
        self.assertIn("2023부터 2024까지 연간 실적", answer)
        self.assertIn("한빛반도체 · 2023 → 2024", answer)
        self.assertIn("새롬메모리 · 2023 → 2024", answer)
        self.assertNotIn("2025", answer)

    def test_common_past_period_does_not_become_primary_only_latest(self):
        data = fixture('한빛반도체와 새롬메모리 실적 비교해줘')
        answer = summarize_previous_answer('세 줄로 요약해줘', data)
        self.assertIn('2024', answer)
        self.assertIn('한빛반도체', answer)
        self.assertIn('새롬메모리', answer)
        self.assertNotIn('2025', answer)
        self.assertNotIn('30%', answer)
        self.assertLessEqual(len(answer.splitlines()), 3)

    def test_single_year_comparison_never_adds_growth(self):
        data = fixture('2024년 두 기업 실적 비교해줘')
        answer = summarize_previous_answer('세 줄로 요약해줘', data)
        self.assertIn('2024', answer)
        for unwanted in ('2023', '2025', '증가', '늘었', '대비', '→'):
            self.assertNotIn(unwanted, answer)

    def test_no_previous_answer_still_summarizes_both_selected_companies(self):
        data = fixture()
        data['previousAnswer'], data['previousSections'] = '', []
        answer = summarize_previous_answer('두 기업을 세 줄로 요약해줘', data)
        self.assertIn('한빛반도체', answer)
        self.assertIn('새롬메모리', answer)
        self.assertNotIn('2025', answer)

    def test_company_order_does_not_change_actual_winners(self):
        answer = summarize_previous_answer('세 줄로 요약해줘', fixture(reverse=True))
        self.assertIn('매출 규모는 한빛반도체가 더 크고', answer)
        self.assertIn('영업이익률은 한빛반도체가 더 높습니다', answer)

    def test_one_line_is_selected_comparison_conclusion(self):
        answer = summarize_previous_answer('한 줄로 요약해줘', fixture())
        self.assertEqual(len(answer.splitlines()), 1)
        self.assertIn('2024', answer)
        self.assertIn('매출 규모', answer)

    def test_incompatible_comparison_is_preserved_even_with_previous_answer(self):
        data = fixture()
        data['comparison'] = dict(comparable=False, summary='연결·별도 기준이 달라 직접 비교를 보류합니다.')
        self.assertEqual(summarize_previous_answer('세 줄로 요약해줘', data), data['comparison']['summary'])

    def test_legacy_without_selection_uses_legacy_comparison_not_latest_primary(self):
        data = fixture()
        data['comparison'] = dict(comparable=True, summary='한빛반도체와 새롬메모리를 같은 조건으로 비교했습니다.')
        data['previousAnswer'], data['previousSections'] = '', []
        answer = summarize_previous_answer('세 줄로 요약해줘', data)
        self.assertIn('새롬메모리', answer)
        self.assertNotIn('2025', answer)

    def test_selected_summary_identity_mismatch_does_not_fall_back_to_latest(self):
        data = fixture()
        data['comparison']['financialSummaries']['hanbit-semi']['latestPeriod'] = '2025'
        answer = summarize_previous_answer('세 줄로 요약해줘', data)
        self.assertIn('선택된 비교 기간', answer)
        self.assertNotIn('160', answer)

    def test_summary_does_not_mutate_snapshot(self):
        data = fixture()
        original = deepcopy(data)
        summarize_previous_answer('세 줄로 요약해줘', data)
        self.assertEqual(data, original)

    def test_equal_values_are_not_reported_as_a_positional_winner(self):
        data = fixture()
        data['peerFinancials'] = deepcopy(data['financials'])
        ca, cb = data['companies']
        data['comparison'] = _build_dynamic_comparison(
            dict(company=ca, financials=data['financials'], sources=[]),
            dict(company=cb, financials=data['peerFinancials'], sources=[]),
            calculate_financial_summary(data['financials']), calculate_financial_summary(data['peerFinancials']),
            '반도체')
        answer = summarize_previous_answer('세 줄로 요약해줘', data)
        self.assertIn('매출 규모는 같고', answer)
        self.assertIn('영업이익률도 같습니다', answer)
        self.assertNotIn('더 크고', answer)

    def test_target_before_base_uses_shared_requested_period_parser(self):
        data = fixture()
        transition = _selected_transition(data['financialSummary'], '2025년 실적은 2024년 대비 왜 개선됐어?', data['financials'])
        self.assertEqual((transition['fromPeriod'], transition['toPeriod']), ('2024', '2025'))

    def test_explicit_reverse_direction_is_not_sorted_away(self):
        data = fixture()
        transition = _selected_transition(data['financialSummary'], '2025년 대비 2023년 실적', data['financials'])
        self.assertEqual((transition['fromPeriod'], transition['toPeriod']), ('2025', '2023'))
        self.assertLess(transition['opProfitGrowthRate'], 0)

    def test_quarters_with_same_year_choose_requested_interval(self):
        rows = [row('2025.03', 100, 10, 'quarter'), row('2025.06', 100, 20, 'quarter'), row('2025.09', 100, 30, 'quarter')]
        summary = calculate_financial_summary(rows)
        message = '2025년 2분기 대비 2025년 3분기 영업이익이 왜 늘었어?'
        transition = _selected_transition(summary, message, rows)
        self.assertEqual((transition['fromPeriod'], transition['toPeriod']), ('2025.06', '2025.09'))
        answer = explain_profit_change(dict(companies=[{'id': 'hanbit-semi', 'name': '한빛반도체'}], financials=rows, financialSummary=summary), message)
        self.assertIn('20.0%에서 30.0%', answer)
        self.assertNotIn('10.0%에서 20.0%', answer)

    def test_annual_request_does_not_choose_same_year_quarter_transition(self):
        rows = [row('2024Q3', 100, 10, 'quarter'), row('2025Q3', 100, 20, 'quarter')]
        self.assertIsNone(_selected_transition(calculate_financial_summary(rows), '2024년 대비 2025년 연간 실적', rows))

    def test_summary_turn_reuses_snapshot_when_model_is_unavailable(self):
        async def run():
            data = fixture(real=True)
            planner = AsyncMock(return_value=data)
            model = AsyncMock(return_value=None)
            with patch('backend.services.chat.orchestrator.conversation_repo', InMemoryConversationRepository()), \
                 patch('backend.services.chat.orchestrator.analysis_result_repo', InMemoryAnalysisResultRepository()), \
                 patch('backend.services.chat.orchestrator.plan_evidence', planner), \
                 patch('backend.services.chat.orchestrator.generate_response', model), \
                 patch('backend.services.chat.context_resolver.search_krx_stock_sync', return_value=None):
                first = await process_chat_message('삼성전자와 SK하이닉스 실적 비교해줘')
                second = await process_chat_message('세 줄로 요약해줘', first['conversationId'])
            self.assertEqual(planner.await_count, 1)
            model.assert_awaited_once()
            self.assertNotEqual(first['result']['resultId'], second['result']['resultId'])
            self.assertNotIn('2025', second['message']['content'])
        asyncio.run(run())


if __name__ == '__main__':
    unittest.main()
