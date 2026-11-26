"""Real saved metric names must obey the same display contract as fixtures."""
from copy import deepcopy
import json
from pathlib import Path
import unittest

from backend.services.chat.answer_presentation import build_comparison_table_view


class SavedComparisonViewTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / 'fixtures/financials/comparison_saved.json'
        self.data = json.loads(path.read_text(encoding='utf-8'))

    def test_real_historical_question_excludes_all_quote_label_variants(self):
        original = deepcopy(self.data)
        view = build_comparison_table_view(self.data['comparison'])
        self.assertEqual(len(view['rows']), 3)
        self.assertFalse(view['quoteCaption'])
        self.assertIn('통화: KRW', view['scopeCaption'])
        self.assertNotIn('단위: KRW', view['scopeCaption'])
        self.assertTrue(all('주가' not in r['metricName'] and 'PER' not in r['metricName'] for r in view['rows']))
        self.assertEqual(self.data, original)

    def test_real_and_new_bundle_formats_split_without_changing_values(self):
        view = build_comparison_table_view(self.data['comparison'], '2024년 실적과 현재 시세 PER 비교',
                                           self.data['liveQuotes'], self.data['companies'])
        names = [r['metricName'] for r in view['rows']]
        for name in ('PER', 'PBR', 'ROE', '시가총액', '외국인 지분율'):
            self.assertIn(name, names)
        self.assertIn('별도', view['quoteCaption'])
        self.assertEqual(next(r['comp1Value'] for r in view['rows'] if r['metricName'] == 'PER'), '9.13배')

    def test_legacy_does_not_invent_official_basis(self):
        comparison = deepcopy(self.data['comparison'])
        comparison.pop('selection')
        view = build_comparison_table_view(comparison)
        self.assertIn('확인 필요', view['scopeCaption'])
        self.assertNotIn('공시 기준', view['scopeCaption'])
