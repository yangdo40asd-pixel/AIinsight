"""Question-specific prompt selection while validating against full snapshots."""
import asyncio
from copy import deepcopy
import os
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

try:
    import httpx
except ImportError:
    from backend.llm.groq_engine import httpx  # type: ignore[no-redef]

from backend.llm.groq_engine import build_evidence_prompt, generate_groq_response
from backend.services.finance.financial_service import calculate_financial_summary
from backend.services.chat.response_scope import select_response_evidence


def fixture():
    rows = [dict(period=str(year), periodType='annual', basis='CFS', unit='억 원',
                 revenue=value, revenue100M=value, operatingProfit=value / 10,
                 operatingProfit100M=value / 10, operatingMargin=10)
            for year, value in [(2023, 100), (2024, 120), (2025, 150)]]
    rows.append(dict(period='2026(E)', periodType='annual', basis='CFS', isConsensus='Y', unit='억 원',
                     revenue=200, revenue100M=200, operatingProfit=20, operatingProfit100M=20, operatingMargin=10))
    return dict(companies=[dict(id='a', name='한빛반도체', ticker='000001'), dict(id='b', name='새롬메모리', ticker='000002')],
                financials=rows, annualFinancials=rows, quarterlyFinancials=[],
                financialSummary=calculate_financial_summary(rows), peerFinancials=deepcopy(rows),
                peerFinancialSummary=calculate_financial_summary(rows),
                liveQuotes={'a': dict(companyName='한빛반도체', ticker='000001', fetchedAt='2026-11-05',
                                      currentPrice='25,000', changePrice='100', changeRate='0.4%', marketCap='1조 원',
                                      per='12.5배', pbr='1.2배', eps='2,000', bps='20,000', roe='10%', debtRatio='30%', foreignRate='20%')},
                news=[dict(title='새 제품 발표', summary='제품을 소개했습니다.', companyName='한빛반도체', date='2026.11.05', sourceId='news-1')],
                causalEvidence=[dict(text='2025년 한빛반도체는 자동화 덕분에 영업이익이 증가했습니다.', period='2025', companyId='a', sourceId='cause-1', sourceKind='official')],
                sources=[dict(sourceId='cause-1', type='official')],
                comparison=dict(comparable=False, mismatchReason='회계 기준 미확인', summary='비교 보류', metrics=[]))


class ResponseScopeTests(unittest.TestCase):
    def setUp(self):
        self.data = fixture()

    def test_default_analysis_selects_latest_two_confirmed_periods(self):
        view = select_response_evidence('한빛반도체 분석해줘', 'analyze', self.data)
        self.assertEqual([r['period'] for r in view['financials']], ['2024', '2025'])
        self.assertEqual(len(view['financialSummary']['periodTransitions']), 1)
        self.assertIsNone(view['financialSummary']['multiYearTransition'])
        self.assertEqual(view['financialSummary']['prevPeriod'], '2024')
        self.assertEqual(view['liveQuotes'], {})

    def test_latest_two_respect_accounting_compatibility(self):
        self.data['financials'][1]['basis'] = 'OFS'
        view = select_response_evidence('분석해줘', 'analyze', self.data)
        self.assertEqual([r['period'] for r in view['financials']], ['2023', '2025'])
        self.assertEqual({r['basis'] for r in view['financials']}, {'CFS'})

    def test_selected_view_is_deepcopy_and_original_unchanged(self):
        original = deepcopy(self.data)
        view = select_response_evidence('분석해줘', 'analyze', self.data)
        view['financials'][0]['revenue'] = 999
        view['causalEvidence'][0]['text'] = 'changed'
        view['sources'][0]['type'] = 'changed'
        self.assertEqual(self.data, original)

    def test_explicit_multi_year_comparison_uses_requested_pair(self):
        view = select_response_evidence('2023년 대비 2025년 실적 분석해줘', 'analyze', self.data)
        self.assertEqual([r['period'] for r in view['financials']], ['2023', '2025'])
        transition = view['financialSummary']['periodTransitions'][0]
        self.assertEqual((transition['fromPeriod'], transition['toPeriod']), ('2023', '2025'))
        self.assertEqual(transition['revenueGrowthRate'], 50)

    def test_reversed_requested_comparison_does_not_sort_user_direction(self):
        view = select_response_evidence('2025년 대비 2023년 실적 분석해줘', 'analyze', self.data)
        transition = view['financialSummary']['periodTransitions'][0]
        self.assertEqual((transition['fromPeriod'], transition['toPeriod']), ('2025', '2023'))
        self.assertAlmostEqual(transition['revenueGrowthRate'], -33.3)
        self.assertEqual(view['financialSummary']['latestRevenue'], 100)

    def test_single_requested_year_does_not_add_unrequested_comparison(self):
        view = select_response_evidence('2024년 실적 설명해줘', 'analyze', self.data)
        self.assertEqual([r['period'] for r in view['financials']], ['2024'])
        self.assertEqual(view['financialSummary']['periodTransitions'], [])

    def test_unavailable_requested_period_does_not_silently_use_latest(self):
        view = select_response_evidence('2020년 실적 설명해줘', 'analyze', self.data)
        self.assertEqual(view['financials'], [])
        self.assertIsNone(view['financialSummary'])

    def test_detailed_request_preserves_all_confirmed_history(self):
        view = select_response_evidence('연도별 자세히 설명해줘', 'analyze', self.data)
        self.assertEqual([r['period'] for r in view['financials']], ['2023', '2024', '2025'])
        self.assertEqual(len(view['financialSummary']['periodTransitions']), 2)

    def test_requested_detailed_range_includes_intervening_year(self):
        view = select_response_evidence('2023년부터 2025년까지 연도별 자세히 설명해줘', 'analyze', self.data)
        self.assertEqual([r['period'] for r in view['financials']], ['2023', '2024', '2025'])

    def test_explicit_forecast_request_keeps_forecast_with_labels(self):
        view = select_response_evidence('2026년 예상 실적 설명해줘', 'analyze', self.data)
        self.assertEqual(view['financials'][0]['period'], '2026(E)')
        self.assertEqual(view['financials'][0]['isConsensus'], 'Y')
        self.assertEqual(view['financialSummary']['trendSummary'], '확정 재무 자료 없음')

    def test_forecast_flag_is_explicit_in_prompt_without_e_suffix(self):
        self.data['financials'][-1]['period'] = '2026'
        view = select_response_evidence('2026년 예상 실적 설명해줘', 'analyze', self.data)
        prompt = build_evidence_prompt('2026년 예상 실적 설명해줘', 'analyze', False, view)
        self.assertIn('2026 (CFS) [예상·추정]', prompt)

    def test_news_only_suppresses_financials_and_quotes_not_original(self):
        view = select_response_evidence('최근 소식만 알려줘', 'analyze', self.data)
        self.assertEqual(view['financials'], [])
        self.assertEqual(view['liveQuotes'], {})
        self.assertEqual(len(view['news']), 1)
        prompt = build_evidence_prompt('최근 소식만 알려줘', 'analyze', False, view)
        self.assertNotIn('결산 실적 원천 표', prompt)
        self.assertNotIn('사업상 원인이 확인되지 않았습니다', prompt)
        self.assertIn('새 제품 발표', prompt)
        self.assertEqual(len(self.data['financials']), 4)

    def test_financial_only_suppresses_news_but_keeps_collected_cause(self):
        view = select_response_evidence('재무 실적만 설명해줘', 'analyze', self.data)
        self.assertEqual(view['news'], [])
        self.assertEqual(len(view['financials']), 2)
        self.assertEqual(view['causalEvidence'], self.data['causalEvidence'])

    def test_mixed_question_keeps_both_roles(self):
        view = select_response_evidence('실적 흐름과 최근 소식을 함께 설명해줘', 'analyze', self.data)
        self.assertTrue(view['financials'])
        self.assertTrue(view['news'])

    def test_quote_and_news_mixed_question_does_not_drop_requested_quote(self):
        view = select_response_evidence('현재 주가와 최근 뉴스를 알려줘', 'analyze', self.data)
        self.assertTrue(view['liveQuotes'])
        self.assertTrue(view['news'])
        self.assertFalse(view['_responseScope']['newsOnly'])

    def test_quote_only_prompt_has_no_unrequested_ratio_or_financial_table(self):
        view = select_response_evidence('현재 주가 얼마야?', 'analyze', self.data)
        prompt = build_evidence_prompt('현재 주가 얼마야?', 'analyze', False, view)
        self.assertIn('현재가 25,000원', prompt)
        self.assertNotIn('PER 12.5배', prompt)
        self.assertNotIn('BPS 20,000원', prompt)
        self.assertNotIn('새 제품 발표', prompt)
        self.assertEqual(view['financials'], [])

    def test_requested_per_does_not_expand_to_all_valuation_fields(self):
        view = select_response_evidence('이 회사 PER을 설명해줘', 'analyze', self.data)
        prompt = build_evidence_prompt('이 회사 PER을 설명해줘', 'analyze', False, view)
        self.assertIn('PER 12.5배', prompt)
        self.assertNotIn('PBR 1.2배', prompt)
        self.assertNotIn('외국인소진율 20%', prompt)

    def test_comparison_approval_and_sources_are_preserved(self):
        view = select_response_evidence('두 기업 실적 비교해줘', 'compare', self.data)
        self.assertEqual(view['comparison'], self.data['comparison'])
        self.assertEqual(view['companies'], self.data['companies'])
        self.assertEqual(view['sources'], self.data['sources'])
        self.assertEqual(view['causalEvidence'], self.data['causalEvidence'])
        self.assertEqual(len(view['peerFinancials']), 2)

    def test_explicit_period_does_not_repeat_original_comparison_growth_interval(self):
        self.data['comparison'].update(comparable=True, summary='old-latest-interval-summary',
                                       metrics=[dict(metricName='old-growth-2024-2025', comp1Value='25%', comp2Value='25%')])
        view = select_response_evidence('2023년 대비 2025년 두 기업 실적 비교', 'compare', self.data)
        prompt = build_evidence_prompt('2023년 대비 2025년 두 기업 실적 비교', 'compare', False, view)
        self.assertEqual(view['comparison'], self.data['comparison'])
        self.assertNotIn('old-latest-interval-summary', prompt)
        self.assertNotIn('old-growth-2024-2025', prompt)
        self.assertIn('비교가능여부=True', prompt)

    def test_financial_comparison_does_not_dump_unrequested_market_metrics(self):
        self.data['comparison'].update(comparable=True, summary='same-period-financial-comparison',
                                       company1Name='한빛반도체', company2Name='새롬메모리',
                                       metrics=[dict(metricName='현재 주가 (등락률)', comp1Value='12345원', comp2Value='98765원')])
        view = select_response_evidence('두 기업 실적 비교', 'compare', self.data)
        prompt = build_evidence_prompt('두 기업 실적 비교', 'compare', False, view)
        self.assertNotIn('12345원', prompt)
        self.assertNotIn('98765원', prompt)

    def test_quarterly_period_request_does_not_pick_whole_year(self):
        rows = deepcopy(self.data['financials'][:2])
        for row, period in zip(rows, ('2025.03', '2025.09')):
            row.update(period=period, periodType='quarter')
        self.data['financials'] = rows
        view = select_response_evidence('2025년 3분기 실적만 설명해줘', 'analyze', self.data)
        self.assertEqual([r['period'] for r in view['financials']], ['2025.09'])


class NewsSelectionTests(unittest.TestCase):
    def setUp(self):
        self.primary = dict(id='samsung-elec', name='삼성전자', ticker='005930')
        self.peer = dict(id='sk-hynix', name='SK하이닉스', ticker='000660')
        self.news = [
            dict(sourceId='title-only', title='고수는 삼성전자 팔고 삼성전기·한국콜마 매수',
                 summary='삼성전기, 한국콜마, LS ELECTRIC 순매수 순위가 집계됐다.'),
            dict(sourceId='cooperation', title='KT 공동 기술 실증', summary='KT가 삼성전자와 철도 통신 기술을 개발했다.'),
            dict(sourceId='other-company', title='삼성전기 신규 제품', summary='삼성전기가 신규 제품을 출시했다.', companyName='삼성전자'),
            dict(sourceId='market', title='반도체 시장 하락', summary='삼성전자와 SK하이닉스 등 반도체 관련주가 하락했다.'),
            dict(sourceId='subscription', title='AI 구독 연장', summary='삼성전자는 AI 구독 행사를 연장했다.'),
        ]
        self.data = dict(companies=[self.primary], news=deepcopy(self.news), primaryNews=deepcopy(self.news), peerNews=[])

    def test_general_analysis_prefers_direct_summary_coverage_in_original_order(self):
        original = deepcopy(self.data)
        view = select_response_evidence('삼성전자 분석해줘. 실적 흐름과 최근 소식을 함께 설명해줘.', 'analyze', self.data)
        self.assertEqual([item['sourceId'] for item in view['news']], ['cooperation', 'market'])
        self.assertEqual(view['primaryNews'], view['news'])
        self.assertEqual(self.data, original)
        self.assertEqual(len(self.data['news']), 5)

    def test_similar_company_name_and_route_label_are_not_target_mentions(self):
        self.data['news'] = [self.news[2], dict(sourceId='longer-name', title='삼성전자공업 제품', summary='삼성전자공업이 출시했다.'),
                             self.news[1], self.news[3]]
        view = select_response_evidence('삼성전자 분석해줘', 'analyze', self.data)
        self.assertEqual([item['sourceId'] for item in view['news']], ['cooperation', 'market'])
        self.assertEqual(len(self.data['news']), 4)

    def test_title_only_story_is_retained_when_no_stronger_coverage_exists(self):
        self.data['news'] = [self.news[0]]
        view = select_response_evidence('삼성전자 분석해줘', 'analyze', self.data)
        self.assertEqual(view['news'], [self.news[0]])
        self.assertEqual(self.data['news'], [self.news[0]])

    def test_explicit_news_only_count_or_detail_is_not_limited_to_two(self):
        for question in ('최근 소식만 알려줘', '실적과 뉴스 세 가지 알려줘',
                         '실적과 뉴스 4개 알려줘', '실적과 최근 뉴스를 자세히 설명해줘',
                         '실적과 전체 뉴스를 함께 설명해줘'):
            with self.subTest(question=question):
                view = select_response_evidence(question, 'analyze', self.data)
                self.assertEqual(view['news'], self.data['news'])

    def test_comparison_scope_keeps_peer_cooperation_and_market_articles(self):
        self.data['companies'] = [self.primary, self.peer]
        peer_story = dict(sourceId='peer', title='SK하이닉스 공급 계약', summary='SK하이닉스가 공급 계약을 체결했다.')
        self.data['news'].append(peer_story)
        self.data['peerNews'] = [peer_story]
        view = select_response_evidence('두 기업 실적과 최근 소식을 비교해줘', 'compare', self.data)
        self.assertEqual(view['news'], self.data['news'])
        self.assertEqual(view['peerNews'], [peer_story])

    def test_concise_multi_company_view_synchronises_only_selected_news(self):
        self.data['companies'] = [self.primary, self.peer]
        peer_story = dict(sourceId='peer', title='신제품 공급', summary='SK하이닉스는 신제품을 공급했다.')
        self.data['news'] = [self.news[0], peer_story, self.news[1], self.news[3]]
        self.data['peerNews'] = [peer_story]
        self.data['primaryNews'] = [self.news[0], self.news[1], self.news[3]]
        view = select_response_evidence('두 기업 실적과 최근 소식 설명해줘', 'analyze', self.data)
        self.assertEqual([item['sourceId'] for item in view['news']], ['peer', 'cooperation'])
        self.assertEqual(view['peerNews'], [peer_story])
        self.assertEqual(view['primaryNews'], [self.news[1]])

    def test_full_latin_name_and_stock_code_are_matched_without_prefix_alias(self):
        self.data['companies'] = [dict(id='ls', name='LS ELECTRIC', ticker='010120')]
        self.data['news'] = [
            dict(sourceId='different', title='LS 투자', summary='LSELECTRICITY 발표'),
            dict(sourceId='name', title='공동 개발', summary='LS ELECTRIC이 다른 회사와 협력했다.'),
            dict(sourceId='ticker', title='시장 보도', summary='010120 종목의 거래가 늘었다.'),
        ]
        view = select_response_evidence('LS ELECTRIC 분석해줘', 'analyze', self.data)
        self.assertEqual([item['sourceId'] for item in view['news']], ['name', 'ticker'])


class ProviderScopeBoundaryTests(unittest.TestCase):
    def test_prompt_is_scoped_but_validator_receives_original_snapshot(self):
        evidence = fixture()
        response = httpx.Response(200, json={'choices': [{'message': {'content': '실적 흐름을 설명합니다.'}}]})
        client = MagicMock()
        client.post = AsyncMock(return_value=response)
        manager = MagicMock()
        manager.__aenter__ = AsyncMock(return_value=client)
        manager.__aexit__ = AsyncMock(return_value=False)
        with patch.dict(os.environ, {'GROQ_API_KEY': 'unit-test-only'}), \
             patch('backend.llm.groq_engine.HAS_HTTPX', True), \
             patch('backend.llm.groq_engine.httpx.AsyncClient', return_value=manager), \
             patch('backend.llm.groq_engine.validate_generated_answer', return_value=[]) as validate:
            output = asyncio.run(generate_groq_response('실적과 최근 소식을 설명해줘', 'analyze', False, evidence))
        self.assertEqual(output['mode'], 'groq')
        self.assertIs(validate.call_args.args[1], evidence)
        self.assertEqual(len(evidence['financials']), 4)
        request_prompt = client.post.call_args.kwargs['json']['messages'][-1]['content']
        self.assertNotIn('2023 (CFS)', request_prompt)
        self.assertIn('2024 (CFS)', request_prompt)
        self.assertIn('2025 (CFS)', request_prompt)
        self.assertNotIn('PER 12.5배', request_prompt)
        self.assertEqual(client.post.await_count, 1)


if __name__ == '__main__':
    unittest.main()
