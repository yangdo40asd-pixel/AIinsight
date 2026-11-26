"""The selected comparison range reaches generation without latest-period drift."""
from copy import deepcopy
import unittest

from backend.llm.groq_engine import build_evidence_prompt
from backend.services.finance.financial_service import _build_dynamic_comparison, calculate_financial_summary
from backend.services.chat.response_scope import select_response_evidence


def fixture(question):
    def rows(values):
        return [dict(period=str(year), periodType='annual', basis='CFS', unit='억 원', currency='KRW',
                     revenue100M=amount, operatingProfit100M=amount / 10,
                     revenue=amount, operatingProfit=amount / 10, operatingMargin=10,
                     basisEvidence=dict(status='confirmed', sourceId='basis-proof'))
                for year, amount in values]
    a = rows([(2023, 100), (2024, 120), (2025, 400)])
    b = rows([(2023, 200), (2024, 250)])
    companies = [dict(id='a', name='한빛반도체'), dict(id='b', name='새롬메모리')]
    summaries = [calculate_financial_summary(series) for series in (a, b)]
    comparison = _build_dynamic_comparison(dict(company=companies[0], financials=a, sources=[]),
                                          dict(company=companies[1], financials=b, sources=[]),
                                          *summaries, '반도체', question)
    return dict(companies=companies, financials=a, peerFinancials=b,
                financialSummary=summaries[0], peerFinancialSummary=summaries[1],
                comparison=comparison, news=[], sources=[], liveQuotes={})


class ComparisonPromptTests(unittest.TestCase):
    def test_direct_prompt_uses_common_period_and_retains_snapshot(self):
        data = fixture('실적 비교해줘')
        old = deepcopy(data)
        prompt = build_evidence_prompt('실적 비교해줘', 'compare', False, data)
        self.assertIn('기간=2023 → 2024', prompt)
        self.assertIn('회계 기준=CFS', prompt)
        self.assertNotIn('2025', prompt)
        self.assertEqual(data, old)

    def test_explicit_single_period_keeps_approved_comparison_not_latest(self):
        data = fixture('2024년 실적 비교해줘')
        prompt = build_evidence_prompt('2024년 실적 비교해줘', 'compare', False, data)
        self.assertIn('기간=2024', prompt)
        self.assertIn(data['comparison']['summary'], prompt)
        self.assertIn('단일 기간의 수준 비교', prompt)
        self.assertNotIn('2023', prompt)
        self.assertNotIn('2025', prompt)
        self.assertIn('기준 확인 근거: basis-proof', prompt)

    def test_unknown_basis_instruction_does_not_assert_consolidation(self):
        data = fixture('2024년 실적 비교해줘')
        data['companies'] = data['companies'][:1]
        data['comparison'] = None
        data['financials'] = [dict(data['financials'][0], basis='UNKNOWN', basisEvidence={})]
        data['financialSummary'] = calculate_financial_summary(data['financials'])
        data['peerFinancials'] = []
        prompt = build_evidence_prompt('실적 설명해줘', 'analyze', False, data)
        self.assertIn('(UNKNOWN)', prompt)
        self.assertIn('연결/별도를 추정하지 마세요', prompt)
        self.assertNotIn('기준 확인 근거:', prompt)

    def test_historical_financial_comparison_does_not_add_current_news(self):
        data = fixture('2024년 실적 비교해줘')
        data['news'] = [dict(id='news-current', title='2026년 신규 생산라인 투자',
                             summary='2026년 투자 계획을 발표했습니다.',
                             date='2026-11-05', companyIds=['a'])]
        original = deepcopy(data)
        prompt = build_evidence_prompt('2024년 실적 비교해줘', 'compare', False, data)
        self.assertNotIn('신규 생산라인', prompt)
        self.assertNotIn('2026', prompt)
        self.assertEqual(data, original)

    def test_explicit_recent_news_request_is_preserved(self):
        data = fixture('2024년 실적과 최근 소식을 비교해줘')
        data['news'] = [dict(id='news-current', title='2026년 신규 생산라인 투자',
                             summary='2026년 투자 계획을 발표했습니다.',
                             date='2026-11-05', companyIds=['a'])]
        prompt = build_evidence_prompt('2024년 실적과 최근 소식을 비교해줘', 'compare', False, data)
        self.assertIn('신규 생산라인', prompt)

    def test_identical_rows_from_two_sources_do_not_become_two_periods(self):
        for question in ('2024년 실적 비교해줘', '실적 비교해줘'):
            with self.subTest(question=question):
                data = fixture(question)
                data['financials'] += [dict(data['financials'][1], sourceId='second-source')]
                data['peerFinancials'] += [dict(data['peerFinancials'][1], sourceId='second-source')]
                original = deepcopy(data)
                view = select_response_evidence(question, 'compare', data)
                expected = ['2024'] if '2024' in question else ['2023', '2024']
                self.assertEqual([row['period'] for row in view['financials']], expected)
                self.assertEqual([row['period'] for row in view['peerFinancials']], expected)
                self.assertEqual(view['financialSummary']['latestPeriod'], '2024')
                self.assertEqual(data, original)
                if len(expected) == 1:
                    self.assertFalse(view['financialSummary']['revenueGrowthAvailable'])
                else:
                    self.assertEqual(view['financialSummary']['revenueGrowthRate'], 20)

    def test_comparison_prompt_forbids_unapproved_multiples_and_boilerplate(self):
        data = fixture('2024년 실적 비교해줘')
        prompt = build_evidence_prompt('2024년 실적 비교해줘', 'compare', False, data)
        self.assertIn('프롬프트에 없는 배수', prompt)
        self.assertIn('단순 실적 비교 질문에서 사용자가 원인을 묻지 않았다면', prompt)

    def test_p03_v2_unapproved_multiple_draft_rejected_and_approved_draft_accepted(self):
        from backend.llm.answer_validation import validate_generated_answer

        a = [dict(
            period='2024', periodType='annual', basis='CFS', unit='조 원', currency='KRW',
            revenue=300.87, operatingProfit=32.73, operatingMargin=10.9,
            revenue100M=3008709, operatingProfit100M=327260,
            revenueFormatted='300.87조 원', operatingProfitFormatted='32.73조 원',
            basisEvidence=dict(status='confirmed', sourceId='src-fin-samsung-elec'),
        )]
        b = [dict(
            period='2024', periodType='annual', basis='CFS', unit='조 원', currency='KRW',
            revenue=66.19, operatingProfit=23.47, operatingMargin=35.5,
            revenue100M=661930, operatingProfit100M=234673,
            revenueFormatted='66.19조 원', operatingProfitFormatted='23.47조 원',
            basisEvidence=dict(status='confirmed', sourceId='src-fin-sk-hynix'),
        )]
        companies = [dict(id='samsung-elec', name='삼성전자'), dict(id='sk-hynix', name='SK하이닉스')]
        summaries = [calculate_financial_summary(series) for series in (a, b)]
        comp = _build_dynamic_comparison(
            dict(company=companies[0], financials=a, sources=[]),
            dict(company=companies[1], financials=b, sources=[]),
            *summaries, '반도체', '삼성전자와 SK하이닉스 2024년 실적 비교해줘',
        )
        ev = dict(
            companies=companies, financials=a, peerFinancials=b,
            financialSummary=summaries[0], peerFinancialSummary=summaries[1],
            comparison=comp, news=[], sources=[], liveQuotes={},
        )
        prompt_view = select_response_evidence('삼성전자와 SK하이닉스 2024년 실적 비교해줘', 'compare', ev)

        bad_draft = (
            "2024년 연간 실적에서 삼성전자는 매출 규모가 크고, SK하이닉스는 수익성 지표가 높게 나타났습니다.\n\n"
            "실적 흐름: 삼성전자의 매출액은 300.87조 원으로 SK하이닉스(66.19조 원)보다 약 4.5배 많습니다."
        )
        # An old snapshot without derived evidence must still reject self-
        # calculated quantities, even when the arithmetic seems plausible.
        legacy_view = deepcopy(prompt_view)
        legacy_view['comparison'].pop('derivedFacts', None)
        bad_reasons = validate_generated_answer(bad_draft, legacy_view)
        self.assertIn('unsupported_quantity:4.5배', bad_reasons)

        good_draft = (
            "2024년 연결(CFS) 기준 삼성전자는 매출과 영업이익 절대 규모에서 앞서며, SK하이닉스는 영업이익률에서 더 높은 수익성을 기록했습니다.\n\n"
            "실적 흐름: 2024년 삼성전자는 매출액 300.87조 원, 영업이익 32.73조 원, 영업이익률 10.9%를 기록했고, "
            "SK하이닉스는 매출액 66.19조 원, 영업이익 23.47조 원, 영업이익률 35.5%를 기록했습니다. "
            "외형 규모는 삼성전자가 크지만 매출 대비 영업이익 비중은 SK하이닉스가 높습니다."
        )
        good_reasons = validate_generated_answer(good_draft, prompt_view)
        self.assertEqual(good_reasons, [])


if __name__ == '__main__':
    unittest.main()

