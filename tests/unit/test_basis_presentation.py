"""Accounting-basis traceability in exported rows and recorded UI output."""
from copy import deepcopy
import unittest
from unittest.mock import MagicMock, Mock, patch

from backend.services.basis_presentation import basis_label, basis_source_label
from backend.services.excel_exporter import build_report_rows
from frontend.components.canvas_panel import CanvasPanelController


def fixture():
    rows = [
        {'period': '2024', 'basis': 'CFS', 'basisEvidence': {'basis': 'CFS', 'status': 'confirmed', 'sourceId': 'dart-a'},
         'revenue': 100, 'operatingProfit': 10, 'netIncome': 8, 'operatingMargin': 10, 'unit': '억 원'},
        {'period': '2025', 'basis': 'OFS', 'revenue': 120, 'operatingProfit': 12, 'netIncome': 9, 'operatingMargin': 10, 'unit': '억 원'},
        {'period': '2026(E)', 'basis': 'UNKNOWN', 'basisEvidence': {'status': 'missing', 'sourceId': 'naver-a'},
         'revenue': 150, 'operatingProfit': 15, 'netIncome': None, 'operatingMargin': 10, 'unit': '억 원'},
    ]
    return {'companies': [{'id': 'a', 'name': 'A'}], 'annualFinancials': rows,
            'quarterlyFinancials': [dict(rows[0], period='2025.1Q', basis='UNKNOWN')],
            'sources': [{'sourceId': 'naver-a'}, {'sourceId': 'dart-a'}]}


class BasisPresentationTests(unittest.TestCase):
    def test_unknown_is_never_promoted_from_a_dangling_source_id(self):
        row = {'basis': 'UNKNOWN', 'basisEvidence': {'status': 'confirmed', 'basis': 'CFS', 'sourceId': 'untrusted'}}
        self.assertEqual(basis_label(row['basis']), '미확인')
        self.assertEqual(basis_source_label(row), '미확인')
        self.assertEqual(basis_label('IFRS'), '미확인')

    def test_legacy_and_conflicting_proof_are_not_called_confirmed_sources(self):
        self.assertEqual(basis_label('CFS'), '연결(CFS)')
        self.assertEqual(basis_source_label({'basis': 'CFS'}), '근거 미기록')
        self.assertEqual(basis_source_label({'basis': 'CFS', 'basisEvidence': {'status': 'conflict', 'sourceId': 'x'}}), '근거 불일치')

    def test_export_keeps_existing_values_and_adds_period_specific_basis_rows(self):
        data = fixture()
        original = deepcopy(data)
        rows = build_report_rows(data)
        basis_rows = [row for row in rows if row and row[0] == '회계 기준']
        sources = [row for row in rows if row and row[0] == '기준 근거 출처']
        self.assertEqual(basis_rows[0], ['회계 기준', '연결(CFS)', '별도(OFS)', '미확인'])
        self.assertEqual(sources[0], ['기준 근거 출처', 'dart-a', '근거 미기록', '미확인'])
        self.assertEqual(basis_rows[1], ['회계 기준', '미확인'])
        self.assertIn(['매출액', '100', '120', '150'], rows)
        self.assertEqual(data, original)
        self.assertTrue(any('dart-a' in row for row in rows))

    def test_missing_data_remains_missing_without_synthetic_basis_rows(self):
        rows = build_report_rows({'companies': [{'name': 'A'}], 'annualFinancials': [], 'quarterlyFinancials': []})
        self.assertIn(['연간 재무 데이터가 없습니다.'], rows)
        self.assertIn(['분기 재무 데이터가 없습니다.'], rows)
        self.assertFalse(any(row and row[0] == '회계 기준' for row in rows))

    def test_comparison_selection_metadata_does_not_shrink_original_history(self):
        data = fixture()
        data['comparison'] = {'company1Name': 'A', 'company2Name': 'B', 'metrics': [],
                              'selection': {'fromPeriod': '2023', 'toPeriod': '2024', 'basis': 'CFS', 'periodType': 'annual', 'currency': 'KRW'}}
        rows = build_report_rows(data)
        self.assertIn(['비교 기준 기간', '2023 → 2024'], rows)
        self.assertIn(['비교 회계 기준', '연결(CFS)'], rows)
        self.assertIn(['비교 자료 종류·통화', '연간 / KRW'], rows)
        self.assertIn(['지표명 \\ 기간', '2024', '2025', '2026(E)'], rows)

    def test_canvas_table_has_per_row_basis_and_period_linked_source_caption(self):
        data, labels = fixture(), []
        fake_ui = MagicMock()
        fake_ui.label.side_effect = lambda text: labels.append(text) or MagicMock()
        canvas = CanvasPanelController(Mock())
        with patch('frontend.components.canvas_panel.ui', fake_ui):
            canvas._render_financials_tab(data['companies'][0], None, data)
        table = fake_ui.table.call_args.kwargs
        self.assertIn({'name': 'basis', 'label': '회계 기준', 'field': 'basis', 'align': 'left'}, table['columns'])
        self.assertEqual([row['basis'] for row in table['rows']], ['연결(CFS)', '별도(OFS)', '미확인'])
        self.assertTrue(any('2024: dart-a' in label and '2025: 근거 미기록' in label and '2026(E): 미확인' in label for label in labels))
        self.assertEqual([row['period'] for row in table['rows']], ['2024', '2025', '2026(E)'])


if __name__ == '__main__':
    unittest.main()
