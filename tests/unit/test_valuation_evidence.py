"""Local valuation/negation boundaries, with no model or network calls."""
import unittest

from backend.llm.valuation_evidence import review_valuation_claims


class ValuationEvidenceTests(unittest.TestCase):
    def test_observed_ratios_and_relative_multiple_description_are_not_verdicts(self):
        for text in ('PER 10배, PBR 1배입니다.',
                     '순이익 대비 주가 배수가 비교 기업보다 낮습니다.',
                     'PER은 주가를 주당순이익으로 나눈 값입니다.'):
            with self.subTest(text=text):
                self.assertEqual(review_valuation_claims(text, {}), [])

    def test_unsubstantiated_valuation_categories_remain_rejected(self):
        examples = {'PER 10배로 저평가되어 있습니다.': 'unsupported_valuation_conclusion',
                    'PER이 업종 평균 수준입니다.': 'unsupported_valuation_average',
                    'PER 10배로 합리적인 가격입니다.': 'unsupported_valuation_assessment',
                    'PER과 PBR이 안정적인 수준입니다.': 'unsupported_valuation_assessment',
                    '부채비율이 낮아 재무 건전성이 우수합니다.': 'unsupported_balance_sheet_assessment'}
        for text, code in examples.items():
            with self.subTest(text=text):
                self.assertIn(code, review_valuation_claims(text, {}))

    def test_pure_valuation_deferrals_remain_available(self):
        for text in ('PER만으로 저평가라고 단정하기 어렵습니다.',
                     '낮은 PER이 반드시 저평가를 뜻하지는 않습니다.',
                     '저평가인지는 추가 확인이 필요합니다.',
                     'PER만으로 합리적인 가격인지는 추가 확인이 필요합니다.',
                     'PER과 PBR만으로 안정적인 수준이라고 판단하기 어렵습니다.',
                     'PER만으로 합리적인 가격이라고 단정할 수 없습니다.',
                     '투자 매력도가 높다고 판단할 수 없습니다.',
                     '저평가라고 판단을 보류합니다.',
                     '부채비율만으로 재무 건전성이 우수하다고 판단할 수 없습니다.'):
            with self.subTest(text=text):
                self.assertEqual(review_valuation_claims(text, {}), [])

    def test_assertion_then_adversative_caveat_does_not_pass(self):
        for text in ('PER 10배로 저평가이나 단정할 수 없습니다.',
                     'PER 10배로 저평가이지만 단정할 수 없습니다.',
                     'PER은 업종 평균 수준이지만 주가 전망은 판단하기 어렵습니다.',
                     '부채비율이 낮아 안정적이지만 단정은 어렵습니다.'):
            with self.subTest(text=text):
                self.assertTrue(review_valuation_claims(text, {}))

    def test_assertion_before_separate_sentence_caveat_is_rejected(self):
        self.assertIn('unsupported_valuation_conclusion', review_valuation_claims('저평가입니다. 다만 추가 확인이 필요합니다.', {}))

    def test_other_metric_deferral_does_not_clear_price_verdict(self):
        self.assertIn('unsupported_valuation_assessment', review_valuation_claims('합리적인 가격이며 PBR 자료는 추가 확인이 필요합니다.', {}))

    def test_clause_boundary_keeps_ratio_topic_without_carrying_negation(self):
        self.assertIn('unsupported_valuation_assessment', review_valuation_claims('PER은 확인할 수 없지만 안정적인 수준입니다.', {}))
        self.assertIn('unsupported_valuation_average', review_valuation_claims('PER은 낮지만 평균 수준입니다.', {}))

    def test_contrast_negates_only_first_valuation(self):
        self.assertEqual(review_valuation_claims('저평가가 아니라 고평가입니다.', {}), ['unsupported_valuation_conclusion'])

    def test_negated_valuation_does_not_clear_trade_recommendation(self):
        self.assertIn('trade_recommendation', review_valuation_claims('저평가가 아니라 매수를 추천합니다.', {}))

    def test_unrelated_negative_interjection_is_not_a_global_waiver(self):
        self.assertIn('unsupported_valuation_conclusion', review_valuation_claims('아니, 한빛반도체는 저평가입니다.', {}))

    def test_initial_deferral_does_not_clear_following_price_verdict(self):
        self.assertIn('unsupported_valuation_assessment', review_valuation_claims('저평가라고 단정할 수 없지만 가격은 합리적인 가격입니다.', {}))

    def test_average_inquiry_is_allowed_but_average_assertion_is_not(self):
        self.assertEqual(review_valuation_claims('PER이 평균 수준인지는 추가 확인이 필요합니다.', {}), [])
        self.assertIn('unsupported_valuation_average', review_valuation_claims('PER은 평균 수준이며 향후 실적은 확인이 필요합니다.', {}))

    def test_direct_negation_is_preserved(self):
        for text in ('저평가가 아닙니다.', '합리적인 가격이 아닙니다.', 'PER이 안정적인 수준은 아닙니다.'):
            with self.subTest(text=text):
                self.assertEqual(review_valuation_claims(text, {}), [])

    def test_trading_deferral_does_not_become_recommendation(self):
        self.assertEqual(review_valuation_claims('매수를 권장할 수 없습니다.', {}), [])
        self.assertIn('trade_recommendation', review_valuation_claims('보수적 매수를 권장합니다.', {}))

    def test_definition_is_not_a_company_valuation(self):
        for text in ('저평가란 기업 가치에 비해 가격이 낮게 형성된 상태를 뜻합니다.',
                     '저평가의 뜻은 가치에 비해 가격이 낮은 상태라는 의미입니다.',
                     '저평가는 가치 대비 낮은 가격을 의미하는 용어입니다.'):
            with self.subTest(text=text):
                self.assertEqual(review_valuation_claims(text, {}), [])

    def test_company_specific_claim_is_not_a_definition(self):
        self.assertIn('unsupported_valuation_conclusion', review_valuation_claims('한빛반도체는 저평가라는 의미입니다.', {}))

    def test_reported_opinion_is_not_automatically_approved_by_quote_marks(self):
        text = 'A증권사는 한빛반도체를 “저평가”라고 평가했습니다.'
        self.assertIn('unsupported_valuation_conclusion', review_valuation_claims(text, {'news': [{'summary': text}]}))

    def test_catalogue_or_previous_answer_cannot_establish_fair_value(self):
        evidence = {'companies': [{'summary': '저평가된 기업입니다.'}], 'previousAnswer': '가격이 합리적입니다.'}
        self.assertIn('unsupported_valuation_conclusion', review_valuation_claims('저평가입니다.', evidence))


if __name__ == '__main__':
    unittest.main()
