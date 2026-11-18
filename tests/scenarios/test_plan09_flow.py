"""User-visible multi-turn acceptance checks; no provider/network calls."""
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, patch
from copy import deepcopy

from backend.adapters.catalog import COMPANIES
from backend.services.context_resolver import resolve_context
from backend.services.answer_presentation import build_reading_blocks
from backend.services.orchestrator import process_chat_message
from backend.services.concept_response import concept_fallback_text
from backend.services.term_glossary import resolve_concept_entry
from backend.services.answer_requirements import extract_answer_requirements
from db.repositories import InMemoryConversationRepository, InMemoryAnalysisResultRepository


class ReadingContractTests(TestCase):
    def test_basic_fallback_does_not_reintroduce_unasked_jargon_or_examples(self):
        for prompt in ('반도체가 뭐야?', '반도체가 뭐야? 주식을 처음 보는 사람도 이해하게 설명해줘.'):
            text = concept_fallback_text(resolve_concept_entry(prompt), extract_answer_requirements(prompt))
            self.assertIn('물질', text)
            self.assertIn('메모리', text)
            self.assertIn('시스템', text)
            self.assertNotRegex(text, r'CPU|GPU|NPU|팹리스|파운드리|스마트폰')

    def test_preserves_every_paragraph_and_list_item(self):
        text = '정의입니다.\n\n생활 예시입니다.\n• A: 첫 설명\n• B: 둘째 설명\n\n선택해 주세요.'
        blocks = build_reading_blocks(text, comparison=True)
        self.assertEqual([b['kind'] for b in blocks], ['lead', 'paragraph', 'comparison', 'paragraph'])
        self.assertEqual(blocks[2]['items'], ['A: 첫 설명', 'B: 둘째 설명'])

    def test_one_short_answer_does_not_force_extra_cards(self):
        self.assertEqual(build_reading_blocks('짧은 답변입니다.'), [{'kind': 'lead', 'text': '짧은 답변입니다.'}])

    def test_long_generated_paragraph_is_split_without_dropping_sentences(self):
        text = '핵심입니다. ' + ' '.join(f'{i}번째 설명으로 내용을 보존하는 충분히 긴 예시 문장입니다.' for i in range(9))
        blocks = build_reading_blocks(text)
        self.assertGreater(len(blocks), 2)
        self.assertEqual(' '.join(b['text'] for b in blocks), text)


class ScenarioOneTests(IsolatedAsyncioTestCase):
    async def test_custom_concept_calls_existing_generator_with_verified_grounding(self):
        generator = AsyncMock(return_value={'text': '반도체는 전기의 흐름을 조절하는 물질입니다.\n\n스마트폰에서 사진을 처리하거나 저장하는 칩에 쓰입니다.', 'model': 'test-model'})
        with patch('backend.services.orchestrator.conversation_repo', InMemoryConversationRepository()), \
             patch('backend.services.orchestrator.analysis_result_repo', InMemoryAnalysisResultRepository()), \
             patch('backend.services.orchestrator.generate_groq_response', generator):
            result = await process_chat_message('반도체가 뭐야? 주식을 처음 보는 사람도 이해하게 설명해줘.', session_id='p09-s01')
        generator.assert_awaited_once()
        evidence = generator.call_args.kwargs['evidence']
        self.assertEqual(evidence['answerRequirements']['audience'], 'beginner')
        self.assertTrue(evidence['conceptInfo']['isKnownGlossaryTerm'])
        self.assertEqual(result['message']['intent'], 'concept')
        self.assertFalse(result['message']['canvasAvailable'])
        self.assertEqual(result['message']['companies'], [])
        self.assertTrue(result['message']['readingBlocks'])

    async def test_comparison_then_explore_add_then_regroup_keeps_the_visible_set(self):
        async def evidence(intent, theme_id, ids, **kwargs):
            return {'companies': [deepcopy(COMPANIES[cid]) for cid in ids], 'sources': [], 'news': [], 'liveQuotes': {}, 'financials': [], 'theme': {'id': theme_id, 'name': '반도체'}}
        with patch('backend.services.orchestrator.conversation_repo', InMemoryConversationRepository()), \
             patch('backend.services.orchestrator.analysis_result_repo', InMemoryAnalysisResultRepository()), \
             patch('backend.services.orchestrator.plan_evidence', AsyncMock(side_effect=evidence)) as planner, \
             patch('backend.services.orchestrator.generate_groq_response', AsyncMock(return_value=None)):
            first = await process_chat_message('HBM은 일반 메모리랑 뭐가 달라?', session_id='p09-s01')
            cid = first['conversationId']
            batch = await process_chat_message('그럼 관련 기업도 알려줘.', cid, session_id='p09-s01')
            extra = await process_chat_message('이거 말고 더 없어?', cid, session_id='p09-s01')
            before = planner.await_count
            grouped = await process_chat_message('방금 소개한 기업들을 하는 일에 따라 나눠줘.', cid, session_id='p09-s01')
        self.assertEqual(first['message']['intent'], 'concept')
        self.assertEqual(batch['message']['intent'], 'explore')
        initial_ids = {c['id'] for c in batch['message']['companies']}
        extra_ids = {c['id'] for c in extra['message']['companies']}
        self.assertFalse(initial_ids & extra_ids)
        self.assertEqual(grouped['message']['responseMode'], 'company_roles')
        self.assertEqual({c['id'] for c in grouped['message']['companies']}, extra_ids)
        self.assertEqual(planner.await_count, before)
        self.assertTrue(all(c['name'] in grouped['message']['content'] for c in extra['message']['companies']))

    def test_explanation_is_not_misread_as_deeper_stock_exploration(self):
        ctx = {'intent': 'concept', 'conceptKey': 'semiconductor', 'companyIds': []}
        result = resolve_context('더 쉬운 예로 설명해줘.', ctx)
        self.assertEqual(result['intent'], 'concept')
        self.assertEqual(result['conceptInfo']['conceptKey'], 'semiconductor')
