"""Causal scope and paraphrase regressions; all evidence is injected offline."""
from copy import deepcopy
import unittest

from backend.llm.causal_evidence import review_operating_causes, supported_profit_causes
from backend.llm.answer_validation import validate_generated_answer


def fixture():
    return {'companies': [{'id': 'alpha', 'name': '한빛반도체', 'summary': 'HBM3E 공급 다변화를 추진 중입니다.'},
                          {'id': 'beta', 'name': '새롬메모리'}],
            'financials': [{'period': '2024', 'periodType': 'annual'}, {'period': '2025', 'periodType': 'annual'}],
            'financialSummary': {'latestPeriod': '2025'}, 'news': [], 'sources': []}


def official(text=None, **overrides):
    if text is None:
        period = str(overrides.get('period', '2025'))
        label = period + '년' if len(period) == 4 else period
        text = f'{label} 한빛반도체는 고부가 제품 판매 비중 확대로 영업이익이 증가했습니다.'
    return dict({'text': text, 'sourceId': 'official-2025', 'companyId': 'alpha',
                 'companyName': '한빛반도체', 'period': '2025', 'sourceKind': 'official'}, **overrides)


class CausalEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.evidence = fixture()

    def test_saved_hbm_supply_diversification_cannot_become_profit_cause(self):
        claim = '한빛반도체는 지속적인 반도체 수요와 HBM3E 공급 다변화 추진으로 영업이익률이 크게 개선되었습니다.'
        self.assertTrue(review_operating_causes(claim, self.evidence))

    def test_catalogue_and_previous_answer_are_not_causal_roots(self):
        sentence = '2025년 한빛반도체는 자동화 덕분에 영업이익이 증가했습니다.'
        self.evidence['companies'][0]['summary'] = sentence
        self.evidence['previousAnswer'] = sentence
        self.assertTrue(review_operating_causes(sentence, self.evidence))
        self.assertEqual(supported_profit_causes(self.evidence), [])

    def test_official_same_scope_natural_paraphrase_is_accepted(self):
        self.evidence['causalEvidence'] = [official()]
        claim = '2025년 한빛반도체의 영업이익 증가는 고부가가치 제품의 판매 비중 확대 덕분입니다.'
        self.assertEqual(review_operating_causes(claim, self.evidence), [])
        causes = supported_profit_causes(self.evidence, '2024년 대비 2025년 영업이익은 왜 늘었어?')
        self.assertEqual(len(causes), 1)
        self.assertEqual(causes[0]['sourceKind'], 'official')
        self.assertEqual(causes[0]['period'], '2025')
        self.assertEqual(causes[0]['sourceId'], 'official-2025')

    def test_another_company_source_cannot_approve_same_topic(self):
        self.evidence['causalEvidence'] = [official(companyId='beta', companyName='새롬메모리')]
        self.assertTrue(review_operating_causes('2025년 한빛반도체는 고부가 제품 비중 확대로 영업이익이 증가했습니다.', self.evidence))
        self.assertEqual(supported_profit_causes(self.evidence), [])

    def test_company_metadata_cannot_relabel_another_companys_statement(self):
        self.evidence['causalEvidence'] = [official('2025년 새롬메모리는 자동화 덕분에 영업이익이 증가했습니다.')]
        self.assertTrue(review_operating_causes('2025년 한빛반도체는 자동화 덕분에 영업이익이 증가했습니다.', self.evidence))
        self.assertEqual(supported_profit_causes(self.evidence), [])

    def test_period_metadata_cannot_relabel_different_year_in_text(self):
        self.evidence['causalEvidence'] = [official('2024년 한빛반도체는 자동화 덕분에 영업이익이 증가했습니다.', period='2025')]
        self.assertTrue(review_operating_causes('2025년 한빛반도체는 자동화 덕분에 영업이익이 증가했습니다.', self.evidence))
        self.assertEqual(supported_profit_causes(self.evidence), [])

    def test_reversed_product_mix_change_cannot_use_positive_source(self):
        self.evidence['causalEvidence'] = [official()]
        self.assertTrue(review_operating_causes('2025년 한빛반도체는 고부가 제품 판매 비중 축소로 영업이익이 증가했습니다.', self.evidence))

    def test_another_period_does_not_approve_historical_cause(self):
        self.evidence['causalEvidence'] = [official(period='2026')]
        self.assertTrue(review_operating_causes('2025년 한빛반도체는 고부가 제품 비중 확대로 영업이익이 증가했습니다.', self.evidence))
        self.assertEqual(supported_profit_causes(self.evidence, '2025년 이유는?'), [])

    def test_missing_claim_period_uses_active_financial_period(self):
        self.evidence['causalEvidence'] = [official(period='2024')]
        self.assertTrue(review_operating_causes('한빛반도체는 고부가 제품 비중 확대로 영업이익이 증가했습니다.', self.evidence))

    def test_publication_date_is_not_a_performance_period(self):
        self.evidence['news'] = [{'companyName': '한빛반도체', 'sourceId': 'n1', 'date': '2025-12-01',
                                 'summary': '한빛반도체는 자동화 덕분에 영업이익이 증가했습니다.'}]
        self.assertEqual(supported_profit_causes(self.evidence), [])

    def test_future_investment_does_not_approve_past_profit(self):
        self.evidence['causalEvidence'] = [official('2026년 한빛반도체는 신규 생산라인 투자로 영업이익이 개선될 전망입니다.', period='2026')]
        self.assertTrue(review_operating_causes('2025년 한빛반도체는 신규 생산라인 투자 덕분에 영업이익이 증가했습니다.', self.evidence))
        self.assertEqual(supported_profit_causes(self.evidence), [])

    def test_conditional_source_cannot_be_promoted_to_confirmed_cause(self):
        self.evidence['causalEvidence'] = [official('2025년 한빛반도체는 고부가 제품 비중 확대로 영업이익이 증가할 가능성이 있습니다.')]
        self.assertTrue(review_operating_causes('2025년 한빛반도체는 고부가 제품 비중 확대로 영업이익이 증가했습니다.', self.evidence))
        self.assertEqual(review_operating_causes('2025년 한빛반도체는 고부가 제품 비중 확대로 영업이익이 증가할 가능성이 있습니다.', self.evidence), [])
        self.assertEqual(supported_profit_causes(self.evidence), [])

    def test_wrong_financial_metric_cannot_use_a_supported_cause(self):
        self.evidence['causalEvidence'] = [official()]
        self.assertTrue(review_operating_causes('2025년 한빛반도체는 고부가 제품 비중 확대로 매출이 증가했습니다.', self.evidence))

    def test_wrong_effect_direction_is_rejected(self):
        self.evidence['causalEvidence'] = [official()]
        self.assertTrue(review_operating_causes('2025년 한빛반도체는 고부가 제품 비중 확대로 영업이익이 감소했습니다.', self.evidence))

    def test_source_keyword_without_causal_statement_is_not_enough(self):
        self.evidence['news'] = [{'companyName': '한빛반도체', 'period': '2025', 'summary': '자동화 설비를 전시했습니다. 영업이익도 공개했습니다.'}]
        self.assertTrue(review_operating_causes('2025년 한빛반도체는 자동화 덕분에 영업이익이 증가했습니다.', self.evidence))

    def test_news_scope_stays_reported_and_does_not_become_official(self):
        item = official(sourceKind='news')
        self.evidence['causalEvidence'] = [item]
        self.assertEqual(supported_profit_causes(self.evidence)[0]['sourceKind'], 'news')
        self.assertTrue(review_operating_causes('공식 공시에 따르면 2025년 한빛반도체는 고부가 제품 비중 확대로 영업이익이 증가했습니다.', self.evidence))

    def test_bare_source_link_is_not_reviewed_filing_content(self):
        self.evidence['sources'] = [{'companyId': 'alpha', 'period': '2025', 'type': 'official',
                                     'title': '자동화 덕분에 영업이익 증가', 'url': 'https://example.com/report'}]
        self.assertEqual(supported_profit_causes(self.evidence), [])

    def test_untraceable_cause_is_not_attached_to_profit_explanation(self):
        self.evidence['causalEvidence'] = [official(sourceId='')]
        self.assertEqual(supported_profit_causes(self.evidence), [])

    def test_annual_and_quarter_scopes_are_not_interchangeable(self):
        self.evidence['causalEvidence'] = [official(period='2025년 3분기')]
        self.assertEqual(supported_profit_causes(self.evidence, '2025년 영업이익 원인은?'), [])
        self.assertTrue(review_operating_causes('2025년 한빛반도체는 고부가 제품 비중 확대로 영업이익이 증가했습니다.', self.evidence))
        self.assertEqual(supported_profit_causes(self.evidence, '2025년 3분기 영업이익 원인은?')[0]['period'], '2025Q3')

    def test_default_quarterly_snapshot_does_not_use_annual_cause(self):
        self.evidence['financials'] = [{'period': '2025.09', 'periodType': 'quarter'}]
        self.evidence['financialSummary']['latestPeriod'] = '2025.09'
        self.evidence['causalEvidence'] = [official(period='2025')]
        self.assertEqual(supported_profit_causes(self.evidence), [])

    def test_comparison_order_is_preserved(self):
        self.evidence['causalEvidence'] = [official(period='2023')]
        self.assertEqual(supported_profit_causes(self.evidence, '2025년 대비 2023년 영업이익이 달라진 원인은?')[0]['period'], '2023')

    def test_explicit_unknown_and_missing_period_do_not_create_causes(self):
        self.evidence['causalEvidence'] = [official(period='')]
        self.evidence['causalEvidence'][0]['text'] = '한빛반도체는 자동화 덕분에 영업이익이 증가했습니다.'
        self.assertEqual(supported_profit_causes(self.evidence), [])

    def test_supported_cause_collection_does_not_mutate_evidence(self):
        self.evidence['causalEvidence'] = [official()]
        before = deepcopy(self.evidence)
        supported_profit_causes(self.evidence)
        self.assertEqual(self.evidence, before)

    def test_single_debt_ratio_does_not_prove_overall_stability(self):
        self.assertIn('unsupported_balance_sheet_assessment', validate_generated_answer('부채비율이 29.94%로 재무 건전성이 안정적입니다.', self.evidence))

    def test_saved_conditional_cause_then_disclaimer_is_not_exempt(self):
        claim = ('이러한 수치는 반도체 고성능 AI 연산 수요 확대와 메모리 공정 미세화가 수주 모멘텀을 지속시킨 결과로 해석될 수 있으나, '
                 '제공된 자료에서는 구체적인 사업부 원인을 확인할 수 없습니다.')
        self.assertTrue(review_operating_causes(claim, self.evidence))
        self.assertTrue(review_operating_causes(claim.replace('수주 모멘텀', '수주모멘텀'), self.evidence))

    def test_concrete_cause_claim_cannot_be_saved_by_later_deferral(self):
        for claim in (
            '한빛반도체는 자동화 덕분에 영업이익이 증가했지만 원인은 확인이 필요합니다.',
            '한빛반도체는 자동화 덕분에 영업이익이 증가했습니다. 원인 근거는 부족합니다.',
            '한빛반도체는 자동화 덕분에 영업이익이 증가했으며 구체적인 원인은 확인할 수 없습니다.',
            '한빛반도체는 자동화가 영업이익 증가의 원인일 가능성이 있지만 확인이 필요합니다.',
            '한빛반도체의 원인은 확인하기 어렵고 자동화 덕분에 영업이익이 증가했습니다.',
        ):
            with self.subTest(claim=claim):
                self.assertTrue(review_operating_causes(claim, self.evidence))

    def test_pure_cause_and_impact_deferrals_remain_allowed(self):
        for claim in (
            'AI 수요 증가가 실적 개선의 원인인지는 추가 확인이 필요합니다.',
            '공정 미세화가 영업이익 증가에 미친 영향은 확인할 수 없습니다.',
            '이 소식이 실적에 영향을 주지 않았다고 단정할 수 없습니다.',
            '이 소식이 실적에 영향이 없다고 판단하기 어렵습니다.',
        ):
            with self.subTest(claim=claim):
                self.assertEqual(review_operating_causes(claim, self.evidence), [])

    def test_absence_of_impact_requires_evidence_not_absence_of_data(self):
        for claim in (
            '이 소식은 아직 재무 실적에 직접적인 영향을 미치지 않았으며',
            '이 뉴스가 영업이익에 미친 영향은 없습니다.',
            '한빛반도체의 신규 설비 투자는 2025년 영업이익에 영향을 주지 않았습니다.',
        ):
            with self.subTest(claim=claim):
                self.assertIn('unsupported_impact_absence', review_operating_causes(claim, self.evidence))

    def test_supported_negative_impact_is_allowed_with_matching_scope(self):
        self.evidence['causalEvidence'] = [official('2025년 한빛반도체는 신규 설비 투자가 영업이익에 영향을 미치지 않았다고 밝혔습니다.')]
        claim = '2025년 한빛반도체의 신규 설비 투자는 영업이익에 영향을 주지 않았습니다.'
        self.assertEqual(review_operating_causes(claim, self.evidence), [])

    def test_negative_source_does_not_authorize_positive_effect(self):
        self.evidence['causalEvidence'] = [official('2025년 한빛반도체는 자동화가 영업이익에 영향을 미치지 않았다고 밝혔습니다.')]
        self.assertTrue(review_operating_causes('2025년 한빛반도체는 자동화 덕분에 영업이익이 증가했습니다.', self.evidence))

    def test_conditional_cause_without_collected_support_is_not_free_hypothesis(self):
        self.assertTrue(review_operating_causes('한빛반도체는 공정 미세화 덕분에 영업이익이 증가했을 가능성이 있습니다.', self.evidence))

    def test_collected_event_supports_explicit_conditional_future_impact(self):
        self.evidence['news'] = [{'companyName': '한빛반도체', 'summary': '한빛반도체에서 노동조합 설립을 추진하고 있습니다.'}]
        claim = '한빛반도체에서 노동조합 관련 갈등이 장기화할 경우 영업이익에 영향을 줄 가능성이 있습니다.'
        self.assertEqual(review_operating_causes(claim, self.evidence), [])
        self.assertEqual(supported_profit_causes(self.evidence), [])

    def test_conditional_future_impact_does_not_get_uncollected_event_premise(self):
        claim = '한빛반도체에서 노동조합 관련 갈등이 장기화할 경우 영업이익에 영향을 줄 가능성이 있습니다.'
        self.assertTrue(review_operating_causes(claim, self.evidence))


if __name__ == '__main__':
    unittest.main()
