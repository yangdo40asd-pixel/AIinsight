"""Missing amounts must leave gaps, while measured zero remains zero."""
from copy import deepcopy
import unittest
from unittest.mock import MagicMock, Mock, patch
from backend.services.finance.result_data import build_financial_chart_options, normalize_financial_rows_unit
from frontend.components.canvas_panel import CanvasPanelController


class MissingFinancialTests(unittest.TestCase):
    def test_chart_keeps_missing_zero_and_negative_distinct(self):
        rows = [dict(period='2024', unit='조 원', revenue=None, operatingProfit=None),
                dict(period='2025', unit='조 원', revenue=0, operatingProfit=-2)]
        original = deepcopy(rows)
        normalized, _ = normalize_financial_rows_unit(rows)
        self.assertIsNone(normalized[0]['normalizedRevenue'])
        self.assertIsNone(normalized[0]['normalizedOperatingProfit'])
        chart = build_financial_chart_options(rows)['echartOptions']
        self.assertEqual(chart['series'][0]['data'], [None, 0])
        self.assertEqual(chart['series'][1]['data'], [None, -2])
        self.assertEqual(rows, original)

    def test_canvas_does_not_format_missing_as_zero_or_raise(self):
        fake = MagicMock()
        controller = CanvasPanelController(Mock())
        active = dict(annualFinancials=[dict(period='2024',unit='조 원',revenue=None,operatingProfit=None)],
                      quarterlyFinancials=[],quote=None)
        with patch('frontend.components.canvas_panel.ui', fake):
            controller._render_financials_tab(dict(name='검수 기업'), None, active)
        rendered = fake.table.call_args.kwargs['rows'][0]
        self.assertEqual(rendered['revenue'], '미확인')
        self.assertEqual(rendered['operatingProfit'], '미확인')
