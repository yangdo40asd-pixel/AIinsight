"""Narrow layout reserves separate room without changing financial chart data."""
import unittest
from copy import deepcopy
from backend.services.finance.result_data import build_financial_chart_options


class MobileChartReadabilityTests(unittest.TestCase):
    def test_narrow_layout_keeps_all_periods_forecast_and_negative_values(self):
        rows = [dict(period='2024',unit='조 원',revenue=10,operatingProfit=-2),
                dict(period='2025(E)',unit='조 원',revenue=20,operatingProfit=3)]
        original = deepcopy(rows)
        options = build_financial_chart_options(rows)['echartOptions']
        narrow = next(rule['option'] for rule in options['media'] if rule['query']['maxWidth'] == 420)
        self.assertEqual(narrow['legend']['orient'], 'vertical')
        self.assertGreaterEqual(narrow['grid']['bottom'], 140)
        self.assertEqual(narrow['xAxis']['axisLabel']['interval'], 0)
        self.assertFalse(narrow['xAxis']['axisLabel']['hideOverlap'])
        self.assertEqual(options['xAxis']['data'], ['2024','2025(E) 예상'])
        self.assertEqual(options['series'][1]['data'], [-2,None])
        self.assertEqual(options['series'][2]['data'], [None,20])
        self.assertEqual(rows, original)
