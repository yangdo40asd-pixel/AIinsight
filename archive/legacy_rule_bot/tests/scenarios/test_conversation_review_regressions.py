import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from backend.services.chat.answer_policy import explain_profit_change, summarize_previous_answer
from backend.services.chat.context_resolver import resolve_context
from backend.services.finance.financial_service import calculate_financial_summary
from backend.services.documents.excel_exporter import build_report_rows
from backend.services.chat.orchestrator import process_chat_message, synthesize_dynamic_financial_answer
from db.repositories import InMemoryConversationRepository, InMemoryAnalysisResultRepository
from frontend.components.chat_view import ChatViewController
from frontend.components.canvas_panel import CanvasPanelController


def evidence(company_id='samsung-elec', previous=(100, 10), latest=(80, -8)):
    rows = [{'period': str(year), 'basis': 'CFS', 'unit': '억 원', 'revenue': rev,
             'operatingProfit': op, 'revenue100M': rev, 'operatingProfit100M': op,
             'operatingMargin': op / rev * 100}
            for year, (rev, op) in zip((2024, 2025), (previous, latest))]
    return {'companies': [{'id': company_id, 'name': company_id, 'themeId': 'semiconductor'}],
            'financials': rows, 'annualFinancials': rows, 'financialSummary': calculate_financial_summary(rows),
            'news': [], 'sources': [], 'liveQuotes': {}, 'isLive': False}


class AnswerPolicyTests(unittest.TestCase):
    def test_loss_transition_does_not_claim_growth_or_improvement(self):
        answer = explain_profit_change(evidence())
        self.assertIn('영업흑자에서 영업손실로 전환', answer)
        self.assertIn('낮아졌습니다', answer)
        self.assertNotIn('영업레버리지', answer)
        self.assertNotIn('신규 수주', answer)

    def test_loss_reduction_and_profit_growth_are_distinct(self):
        loss = explain_profit_change(evidence(previous=(100, -20), latest=(100, -10)))
        self.assertIn('영업손실이 줄었습니다', loss)
        self.assertIn('높아졌습니다', loss)
        profit = explain_profit_change(evidence(previous=(100, 10), latest=(120, 18)))
        self.assertIn('영업이익이 늘었습니다', profit)
        self.assertNotIn('공시된 연결', profit)

    def test_requested_multi_year_interval_is_used_in_explanation(self):
        data = evidence(previous=(100, 10), latest=(120, 18))
        data['financials'].insert(0, {'period': '2023', 'basis': 'CFS', 'unit': '억 원', 'revenue': 90, 'operatingProfit': 9, 'revenue100M': 90, 'operatingProfit100M': 9, 'operatingMargin': 10})
        data['financialSummary'] = calculate_financial_summary(data['financials'])
        answer = explain_profit_change(data, '2023년 대비 2025년 영업이익이 왜 늘었어?')
        self.assertIn('2023 대비 2025', answer)
        self.assertIn('2023 → 2025', answer)

    def test_requested_one_and_three_lines_preserve_prior_content(self):
        data = {'previousAnswer': '매출이 증가했습니다. 이익률도 높아졌습니다. 비용의 사업상 원인은 확인이 필요합니다. 다른 내용입니다.'}
        self.assertEqual(len(summarize_previous_answer('세 줄로 요약해줘', data).splitlines()), 3)
        self.assertEqual(summarize_previous_answer('한 줄로 요약해줘', data), '매출이 증가했습니다.')

    def test_own_previous_period_does_not_select_competitor(self):
        route = resolve_context('삼성전자 전년 대비 영업이익을 분석해줘', {'companyIds': []})
        self.assertEqual(route['intent'], 'analyze')
        self.assertEqual(route['targetCompanyIds'], ['samsung-elec'])

    def test_explicit_two_company_summary_is_summary(self):
        route = resolve_context('삼성전자와 SK하이닉스 비교를 세 줄로 요약해줘', {'companyIds': []})
        self.assertEqual(route['intent'], 'summary')
        self.assertEqual(route['targetCompanyIds'], ['samsung-elec', 'sk-hynix'])

    def test_broad_theme_clears_old_company_focus(self):
        route = resolve_context('요즘 관심 가질 만한 테마주 알려줘', {'companyIds': ['samsung-sdi'], 'themeId': 'secondary-battery'})
        self.assertEqual(route['nextContext']['companyIds'], [])
        self.assertIsNone(route['nextContext']['themeId'])

    def test_fallback_comparison_does_not_assign_business_quality_by_position(self):
        data = {'comparison': {'company1Name': '장비회사', 'company2Name': '제조회사',
                              'summary': '동일 기간의 영업이익률은 장비회사 8%, 제조회사 5%입니다.'}}
        answer = synthesize_dynamic_financial_answer('두 회사 비교해줘', 'compare', False, data)
        self.assertIn('장비회사 8%', answer)
        self.assertNotIn('종합 포트폴리오 안정성', answer)
        self.assertNotIn('고부가 제품 집중도', answer)

    def test_fallback_first_analysis_explains_latest_change_without_all_history(self):
        data = evidence(previous=(100, 10), latest=(120, 18))
        data['financials'].insert(0, {'period': '2023', 'basis': 'CFS', 'unit': '억 원', 'revenue': 90,
                                    'operatingProfit': 9, 'revenue100M': 90, 'operatingProfit100M': 9, 'operatingMargin': 10})
        data['financialSummary'] = calculate_financial_summary(data['financials'])
        answer = synthesize_dynamic_financial_answer('분석해줘', 'analyze', False, data)
        self.assertIn('2024 대비 2025', answer)
        self.assertIn('남는 비중', answer)
        self.assertNotIn('2023 → 2024', answer)

    def test_summary_reuses_snapshot_for_generation_and_retains_fallback(self):
        async def run():
            conversations = InMemoryConversationRepository()
            results = InMemoryAnalysisResultRepository()
            plan = AsyncMock(return_value=evidence())
            generate = AsyncMock(side_effect=[
                {'text': '매출은 줄었습니다. 영업손실로 전환했습니다. 수익성도 낮아졌습니다.', 'model': 'test'},
                None,
            ])
            with patch('backend.services.chat.orchestrator.conversation_repo', conversations), patch('backend.services.chat.orchestrator.analysis_result_repo', results), patch('backend.services.chat.orchestrator.plan_evidence', plan), patch('backend.services.chat.orchestrator.generate_response', generate):
                first = await process_chat_message('삼성전자 분석해줘')
                old = await results.get_result(first['result']['resultId'])
                reply = await process_chat_message('세 줄로 다시 요약해줘', first['conversationId'])
                self.assertEqual(plan.await_count, 1)
                self.assertEqual(generate.await_count, 2)
                self.assertEqual(generate.await_args.kwargs['evidence']['narrativeKind'], 'summary')
                self.assertEqual(len(reply['message']['content'].splitlines()), 3)
                self.assertNotEqual(reply['result']['resultId'], first['result']['resultId'])
                self.assertNotIn('previousAnswer', old)
        asyncio.run(run())

    def test_calculated_profit_reply_does_not_call_model_then_discard_it(self):
        async def run():
            model = AsyncMock()
            with patch('backend.services.chat.orchestrator.plan_evidence', AsyncMock(return_value=evidence())), patch('backend.services.chat.orchestrator.generate_response', model):
                reply = await process_chat_message('삼성전자 영업이익이 왜 줄었어?')
            model.assert_not_awaited()
            self.assertEqual(reply['message']['generationMeta']['reason'], 'calculated_financial_change')
            self.assertIn('영업손실', reply['message']['content'])
        asyncio.run(run())


class ChatLifecycleTests(unittest.IsolatedAsyncioTestCase):
    def test_empty_peer_never_shows_primary_company_financials(self):
        canvas = CanvasPanelController(Mock())
        canvas.selected_company_idx = 1
        result = {'companies': [{'id': 'a', 'name': 'A'}, {'id': 'b', 'name': 'B'}],
                  'annualFinancials': [{'period': '2025', 'revenue': 100}],
                  'news': [{'title': 'A news'}], 'peerFinancials': []}
        active = canvas._resolve_active_company_data(result)
        self.assertEqual(active['company']['id'], 'b')
        self.assertEqual(active['annualFinancials'], [])
        self.assertEqual(active['news'], [])

    def test_primary_news_is_not_mixed_with_peer_news(self):
        canvas = CanvasPanelController(Mock())
        active = canvas._resolve_active_company_data({'companies': [{'id': 'a'}, {'id': 'b'}],
                  'news': [{'title': 'A'}, {'title': 'B'}], 'primaryNews': [{'title': 'A'}]})
        self.assertEqual(active['news'], [{'title': 'A'}])

    def test_empty_annual_data_does_not_promote_quarters_in_canvas_or_excel(self):
        quarter = {'period': '2025.3Q', 'periodType': 'quarter', 'revenue': 100}
        result = {'companies': [{'id': 'a', 'name': 'A'}], 'annualFinancials': [],
                  'financials': [quarter], 'quarterlyFinancials': [quarter]}
        active = CanvasPanelController(Mock())._resolve_active_company_data(result)
        self.assertEqual(active['annualFinancials'], [])
        self.assertEqual(active['quarterlyFinancials'], [quarter])
        rows = build_report_rows(result)
        start = next(i for i, row in enumerate(rows) if row and row[0].startswith('[3.'))
        end = next(i for i, row in enumerate(rows) if row and row[0].startswith('[4.'))
        self.assertNotIn('2025.3Q', str(rows[start:end]))
        self.assertIn('2025.3Q', str(rows[end:]))

    def test_empty_peer_news_renders_empty_instead_of_primary_news(self):
        captured = []
        fake_ui = MagicMock()
        fake_ui.label.side_effect = lambda text: captured.append(text) or Mock()
        canvas = CanvasPanelController(Mock())
        with patch('frontend.components.canvas_panel.ui', fake_ui):
            canvas._render_news_tab({'name': 'B'}, {'news': []})
        self.assertIn('이 분석에서 확인된 관련 뉴스가 없습니다.', captured)
        self.assertNotIn('A-only event', str(captured))

    async def test_reset_while_request_pending_does_not_restore_old_chat(self):
        view = ChatViewController(Mock(), Mock())
        view.render_stream = Mock()
        view.render_context_bar = Mock()
        started, finish = asyncio.Event(), asyncio.Event()
        async def pending(**kwargs):
            started.set()
            await finish.wait()
            return {'conversationId': 'old', 'context': {}, 'message': {'role': 'assistant', 'content': 'old answer'}, 'result': None}
        with patch('frontend.components.chat_view.process_chat_message', pending):
            task = asyncio.create_task(view.send_prompt('삼성전자 분석해줘'))
            await started.wait()
            view.reset_chat()
            finish.set()
            await task
        self.assertEqual(view.messages, [])
        self.assertIsNone(view.conversation_id)
        self.assertFalse(view.is_loading)

    async def test_request_failure_leaves_question_and_releases_loading(self):
        view = ChatViewController(Mock(), Mock())
        view.render_stream = Mock()
        view.render_context_bar = Mock()
        with patch('frontend.components.chat_view.process_chat_message', AsyncMock(side_effect=RuntimeError('test'))), self.assertLogs('frontend.components.chat_view', level='ERROR'):
            await view.send_prompt('삼성전자 분석해줘')
        self.assertFalse(view.is_loading)
        self.assertEqual(view.messages[0]['content'], '삼성전자 분석해줘')
        self.assertEqual(view.messages[-1]['intent'], 'error')


if __name__ == '__main__':
    unittest.main()
