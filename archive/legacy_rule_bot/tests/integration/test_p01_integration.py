"""P01 prompt, calculated answer and snapshot contracts; no external calls."""
import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from backend.llm.groq_engine import build_evidence_prompt
from backend.services.chat.answer_policy import explain_profit_change
from backend.services.finance.financial_service import calculate_financial_summary
from backend.services.chat.orchestrator import process_chat_message, synthesize_dynamic_financial_answer
from db.repositories import InMemoryAnalysisResultRepository, InMemoryConversationRepository


def fixture(source_kind='official', period='2025'):
    rows = [dict(period=str(year), periodType='annual', basis='CFS', unit='억 원',
                 revenue=rev, revenue100M=rev, operatingProfit=profit,
                 operatingProfit100M=profit, operatingMargin=profit / rev * 100)
            for year, rev, profit in [(2024, 1000, 100), (2025, 1200, 180)]]
    cause = dict(text=f'{period}년 삼성전자는 고부가 제품 판매 비중 확대로 영업이익이 증가했습니다.',
                 sourceId='collected-annual', companyId='samsung-elec', companyName='삼성전자',
                 period=period, sourceKind=source_kind)
    return dict(companies=[dict(id='samsung-elec', name='삼성전자', ticker='005930',
                               summary='정적 배경에만 있는 HBM3E 공급 다변화 추진',
                               SelectReason='반도체 제조')],
                financials=rows, annualFinancials=rows,
                financialSummary=calculate_financial_summary(rows),
                causalEvidence=[cause], news=[], sources=[], liveQuotes={})


class P01IntegrationTests(unittest.TestCase):
    def test_analysis_prompt_does_not_inject_volatile_catalogue_description(self):
        data = fixture()
        prompt = build_evidence_prompt('삼성전자 분석해줘', 'analyze', False, data)
        self.assertNotIn('정적 배경에만 있는 HBM3E', prompt)
        self.assertIn('collected-annual', prompt)
        self.assertIn('실적기간=2025', prompt)
        self.assertIn('자료종류=official', prompt)

    def test_exploration_background_remains_available_with_explicit_role(self):
        prompt = build_evidence_prompt('반도체 관련주', 'explore', False, fixture())
        self.assertIn('정적 배경에만 있는 HBM3E', prompt)
        self.assertIn('카탈로그 설명이며 최근 사건·실적 원인의 확인 자료가 아님', prompt)

    def test_theme_market_narrative_cannot_leak_into_company_profit_analysis(self):
        data = fixture()
        data['theme'] = dict(name='반도체', description='메모리 제조와 장비',
                             whyRelevant='정적 테마의 AI 수요 확대와 공정 미세화로 수주 모멘텀이 이어집니다.')
        for intent in ('analyze', 'evaluate', 'explore'):
            with self.subTest(intent=intent):
                prompt = build_evidence_prompt('반도체 기업 분석해줘', intent, False, data)
                self.assertNotIn('정적 테마의 AI 수요', prompt)
                self.assertIn('반도체', prompt)

    def test_calculated_explanation_preserves_verified_business_cause(self):
        answer = explain_profit_change(fixture(), '2024년 대비 2025년 영업이익이 왜 늘었어?')
        self.assertIn('남는 비중', answer)
        self.assertIn('회사 설명에 따르면', answer)
        self.assertIn('고부가 제품 판매 비중 확대', answer)

    def test_news_cause_is_attributed_as_reporting_not_official_disclosure(self):
        answer = explain_profit_change(fixture('news'), '2024년 대비 2025년 영업이익이 왜 늘었어?')
        self.assertIn('관련 보도에 따르면', answer)
        self.assertNotIn('회사 설명에 따르면', answer)

    def test_future_cause_is_not_attached_to_past_financial_change(self):
        answer = explain_profit_change(fixture(period='2026'), '2024년 대비 2025년 영업이익이 왜 늘었어?')
        self.assertNotIn('고부가 제품 판매 비중 확대', answer)
        self.assertIn('남는 비중', answer)

    def test_rejected_mixed_analysis_keeps_financial_explanation_and_news(self):
        data = fixture()
        data['news'] = [dict(sourceId='news-product', companyName='삼성전자', date='2026.11.04',
                             title='새로운 제품 발표', summary='새 제품을 소개했습니다.')]
        answer = synthesize_dynamic_financial_answer('실적 흐름과 최근 소식을 함께 설명해줘',
                                                     'analyze', False, data)
        self.assertIn('남는 비중', answer)
        self.assertIn('새로운 제품 발표', answer)

    def test_verified_cause_snapshot_is_preserved_without_wasted_model_call(self):
        async def run():
            data = fixture()
            model = AsyncMock()
            with patch('backend.services.chat.orchestrator.conversation_repo', InMemoryConversationRepository()), \
                 patch('backend.services.chat.orchestrator.analysis_result_repo', InMemoryAnalysisResultRepository()), \
                 patch('backend.services.chat.orchestrator.plan_evidence', AsyncMock(return_value=data)), \
                 patch('backend.services.chat.orchestrator.generate_response', model):
                result = await process_chat_message('삼성전자 영업이익이 왜 늘었어?')
            model.assert_not_awaited()
            self.assertIn('회사 설명에 따르면', result['message']['content'])
            self.assertEqual(result['message']['generationMeta']['reason'], 'calculated_financial_change')
            self.assertEqual(result['result']['causalEvidence'][0]['sourceId'], 'collected-annual')
            data['causalEvidence'][0]['text'] = 'mutated after generation'
            self.assertNotEqual(result['result']['causalEvidence'][0]['text'], 'mutated after generation')
        asyncio.run(run())


if __name__ == '__main__':
    unittest.main()
