"""Offline three-turn contracts using the real planner and result storage.

Only collection and model boundaries are mocked. These are routing/snapshot
regressions, not evidence of live API availability or actual model quality.
"""
from copy import deepcopy
import unittest
from unittest.mock import AsyncMock, patch

from backend.services.chat.context_resolver import resolve_context
from backend.services.chat.orchestrator import process_chat_message
from db.repositories import InMemoryConversationRepository, InMemoryAnalysisResultRepository


COMPANIES = {
    'samsung-elec': '삼성전자',
    'sk-hynix': 'SK하이닉스',
}


def _bundle(company_id):
    rows = [dict(period=str(year), periodType='annual', basis='CFS', currency='KRW', unit='억 원',
                 revenue100M=amount, revenue=amount, operatingProfit100M=amount / 10,
                 operatingProfit=amount / 10, operatingMargin=10,
                 sourceId='source-' + company_id, companyId=company_id)
            for year, amount in ((2023, 100), (2024, 120), (2025, 150))]
    return dict(company=dict(id=company_id, name=COMPANIES[company_id], themeId='semiconductor'),
                financials=rows, annualFinancials=rows, quarterlyFinancials=[], priceHistory=[],
                news=[], sources=[dict(sourceId='source-' + company_id)], liveSnapshot=None,
                isLive=False, fetchFailed=False)


async def _run_chain(questions, seed_context=None):
    conversations = InMemoryConversationRepository()
    results = InMemoryAnalysisResultRepository()
    loader = AsyncMock(side_effect=lambda company_id: deepcopy(_bundle(company_id)))
    async def model_reply(**kwargs):
        return {"text": kwargs["evidence"]["confirmedNarrative"], "model": "offline-test", "mode": "gemini"}

    model = AsyncMock(side_effect=model_reply)
    replies, originals = [], []
    conversation_id = None
    if seed_context:
        # An unknown id must not create a conversation. Seed an empty one, then apply context.
        created = await conversations.get_or_create_conversation(None)
        conversation_id = created["id"]
        await conversations.update_context(conversation_id, seed_context)
    with patch('backend.services.chat.orchestrator.conversation_repo', conversations), \
         patch('backend.services.chat.orchestrator.analysis_result_repo', results), \
         patch('backend.services.finance.financial_service._load_company_bundle', loader), \
         patch('backend.services.chat.orchestrator.generate_response', model), \
         patch('backend.services.chat.context_resolver.search_krx_stock_sync', side_effect=AssertionError('network forbidden')):
        for question in questions:
            reply = await process_chat_message(question, conversation_id)
            conversation_id = reply['conversationId']
            replies.append(reply)
            originals.append(deepcopy(reply['result']))
        saved = [await results.get_result(original['resultId']) for original in originals]
        unchanged = saved == originals
    return replies, originals, loader, model, unchanged


class ComparisonContextChainTests(unittest.IsolatedAsyncioTestCase):
    async def test_fixture_stock_names_cannot_enter_product_chat_or_be_replaced_in_comparisons(self):
        repositories = (InMemoryConversationRepository(), InMemoryAnalysisResultRepository())
        with (
            patch("backend.services.chat.orchestrator.conversation_repo", repositories[0]),
            patch("backend.services.chat.orchestrator.analysis_result_repo", repositories[1]),
            patch("backend.services.chat.orchestrator.generate_response", AsyncMock()) as model,
            patch("backend.services.finance.financial_service._load_company_bundle", AsyncMock()) as bundle,
        ):
            for question in ("한빛반도체를 분석해줘", "삼성전자와 새롬메모리 실적 비교해줘"):
                reply = await process_chat_message(question)
                self.assertEqual(reply["message"]["intent"], "clarify")
                self.assertIn("국내 상장 종목에서", reply["message"]["content"])
                self.assertIn("확인하지 못했습니다", reply["message"]["content"])
                self.assertFalse(reply["message"]["canvasAvailable"])
                self.assertFalse(reply["message"]["suggestions"])
        model.assert_not_awaited()
        bundle.assert_not_awaited()

    async def test_named_pair_summary_then_new_year_keeps_both_companies(self):
        replies, originals, loader, model, unchanged = await _run_chain([
            '삼성전자와 SK하이닉스의 2024년 실적 비교해줘',
            'SK하이닉스와 삼성전자 2024년 내용을 요약해줘',
            '2025년 내용을 요약해줘',
        ])
        self.assertEqual([r['message']['intent'] for r in replies], ['compare', 'summary', 'summary'])
        for reply in replies:
            self.assertEqual(set(c['id'] for c in reply['result']['companies']), set(COMPANIES))
            self.assertTrue(reply['result']['comparison']['comparable'])
        self.assertEqual(replies[-1]['result']['comparison']['selection']['toPeriod'], '2025')
        self.assertIsNone(replies[-1]['result']['comparison']['selection']['fromPeriod'])
        self.assertIn('삼성전자', replies[-1]['message']['content'])
        self.assertIn('SK하이닉스', replies[-1]['message']['content'])
        self.assertNotIn('2024', replies[-1]['message']['content'])
        self.assertEqual(loader.await_count, 4)  # two initial bundles and two reselected bundles
        model.assert_awaited_once()
        self.assertEqual(model.await_args.kwargs["evidence"]["narrativeKind"], "summary")
        self.assertIn("연간 실적(연결)", replies[0]['message']['content'])
        self.assertNotIn("뉴스", replies[0]['message']['content'])
        self.assertEqual(originals[0]['comparison']['selection']['toPeriod'], '2024')
        self.assertTrue(unchanged)

    async def test_explicit_two_company_summary_starts_and_retains_pair(self):
        replies, _, loader, model, unchanged = await _run_chain([
            '삼성전자와 SK하이닉스의 2024년 내용을 요약해줘',
            '세 줄로 요약해줘',
            '2025년 내용을 요약해줘',
        ])
        self.assertTrue(all(r['message']['intent'] == 'summary' for r in replies))
        self.assertTrue(all(len(r['result']['companies']) == 2 for r in replies))
        self.assertEqual([r['result']['comparison']['selection']['toPeriod'] for r in replies], ['2024', '2024', '2025'])
        self.assertEqual(loader.await_count, 4)
        model.assert_awaited_once()
        self.assertTrue(unchanged)

    async def test_repeated_pair_summaries_reuse_original_selection_without_refetching(self):
        replies, _, loader, model, unchanged = await _run_chain([
            '삼성전자와 SK하이닉스의 2024년 내용을 요약해줘',
            '두 기업 내용을 한 줄로 요약해줘',
            '세 줄로 다시 요약해줘',
        ])
        self.assertEqual(loader.await_count, 2)
        self.assertEqual(model.await_count, 2)
        self.assertEqual(len({r['result']['resultId'] for r in replies}), 3)
        for reply in replies:
            self.assertEqual(len(reply['result']['companies']), 2)
            self.assertEqual(reply['result']['comparison']['selection'], replies[0]['result']['comparison']['selection'])
            self.assertEqual(len(reply['result']['financials']), 3)
            self.assertEqual(len(reply['result']['peerFinancials']), 3)
        self.assertTrue(unchanged)

    async def test_two_exploration_candidates_do_not_become_a_comparison(self):
        context = dict(themeId='semiconductor', companyIds=list(COMPANIES), intent='explore')
        route = resolve_context('세 줄로 요약해줘', context)
        self.assertEqual(route['targetCompanyIds'], ['samsung-elec'])
        replies, _, _, model, unchanged = await _run_chain([
            '세 줄로 요약해줘',
            '2025년 내용을 요약해줘',
            '한 줄로 다시 요약해줘',
        ], seed_context=context)
        for reply in replies:
            self.assertEqual([c['id'] for c in reply['result']['companies']], ['samsung-elec'])
            self.assertFalse(reply['result'].get('comparison'))
        self.assertEqual(model.await_count, 2)
        self.assertTrue(unchanged)

    async def test_single_company_summary_does_not_add_another_company(self):
        replies, _, loader, model, unchanged = await _run_chain([
            '삼성전자 2024년 내용을 요약해줘',
            '세 줄로 요약해줘',
            '한 줄로 다시 요약해줘',
        ])
        for reply in replies:
            self.assertEqual([c['id'] for c in reply['result']['companies']], ['samsung-elec'])
            self.assertFalse(reply['result'].get('comparison'))
        self.assertEqual(loader.await_count, 1)
        self.assertEqual(model.await_count, 2)
        self.assertTrue(unchanged)


if __name__ == '__main__':
    unittest.main()
