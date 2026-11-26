"""P07 unit and integration tests for selected-company Canvas switching, resultId binding, and Excel/CSV export."""
from __future__ import annotations

from copy import deepcopy
import unittest
from unittest.mock import MagicMock, Mock, patch

from backend.services.documents.excel_exporter import build_report_rows, export_report_csv, export_report_excel_or_csv
from backend.services.finance.result_data import resolve_company_view
from frontend.components.canvas_panel import CanvasPanelController


def multi_company_result_fixture() -> dict:
    return {
        "resultId": "res-multi-001",
        "intent": "compare",
        "theme": {"id": "semiconductor", "name": "AI 반도체"},
        "companies": [
            {"id": "samsung-elec", "name": "삼성전자", "ticker": "005930", "SelectReason": "메모리·파운드리 선도"},
            {"id": "sk-hynix", "name": "SK하이닉스", "ticker": "000660", "SelectReason": "HBM 메모리 주도"},
            {"id": "hanmi-semi", "name": "한미반도체", "ticker": "042700", "SelectReason": "TC본더 장비 핵심"},
        ],
        "annualFinancials": [
            {"period": "2024", "periodType": "annual", "basis": "CFS", "unit": "조 원", "revenue": 300.87, "revenueFormatted": "300.87조 원", "operatingProfit": 32.73, "operatingProfitFormatted": "32.73조 원", "netIncome": 34.45, "netIncomeFormatted": "34.45조 원", "operatingMargin": 10.9, "basisEvidence": {"status": "confirmed", "sourceId": "src-dart-samsung"}},
        ],
        "quarterlyFinancials": [
            {"period": "2024.4Q", "periodType": "quarter", "basis": "CFS", "unit": "조 원", "revenue": 75.79, "revenueFormatted": "75.79조 원", "operatingProfit": 6.49, "operatingProfitFormatted": "6.49조 원", "netIncome": 7.75, "netIncomeFormatted": "7.75조 원", "operatingMargin": 8.6},
        ],
        "peerFinancials": [
            {"period": "2024", "periodType": "annual", "basis": "CFS", "unit": "조 원", "revenue": 66.19, "revenueFormatted": "66.19조 원", "operatingProfit": 23.47, "operatingProfitFormatted": "23.47조 원", "netIncome": 19.80, "netIncomeFormatted": "19.80조 원", "operatingMargin": 35.5, "basisEvidence": {"status": "confirmed", "sourceId": "src-dart-hynix"}},
        ],
        "primaryNews": [
            {"date": "2026.11.04", "publisher": "한경", "title": "삼성전자 차세대 공정 발표", "summary": "삼성전자 파운드리 로드맵 공개", "sourceId": "src-news-samsung"},
        ],
        "peerNews": [
            {"date": "2026.11.04", "publisher": "매경", "title": "SK하이닉스 HBM3E 공급 확대", "summary": "SK하이닉스 고대역폭 메모리 출하 증가", "sourceId": "src-news-hynix"},
        ],
        "news": [
            {"date": "2026.11.04", "publisher": "한경", "title": "삼성전자 차세대 공정 발표", "summary": "삼성전자 파운드리 로드맵 공개", "sourceId": "src-news-samsung"},
            {"date": "2026.11.04", "publisher": "매경", "title": "SK하이닉스 HBM3E 공급 확대", "summary": "SK하이닉스 고대역폭 메모리 출하 증가", "sourceId": "src-news-hynix"},
        ],
        "liveQuotes": {
            "samsung-elec": {
                "companyName": "삼성전자",
                "ticker": "005930",
                "currentPrice": "58,000",
                "changePrice": "500",
                "changeRate": "+0.87%",
                "quoteAvailable": True,
                "marketCap": "346조 원",
                "per": "14.5배",
                "pbr": "1.1배",
                "roe": "9.0%",
                "debtRatio": "26.1%",
                "foreignRate": "51.0%",
            },
            "sk-hynix": {
                "companyName": "SK하이닉스",
                "ticker": "000660",
                "currentPrice": "195,000",
                "changePrice": "3,000",
                "changeRate": "+1.56%",
                "quoteAvailable": True,
                "marketCap": "141조 원",
                "per": "10.2배",
                "pbr": "2.1배",
                "roe": "21.4%",
                "debtRatio": "54.2%",
                "foreignRate": "54.1%",
                "quarterlyFinancials": [
                    {"period": "2024.4Q", "periodType": "quarter", "basis": "CFS", "unit": "조 원", "revenue": 19.77, "revenueFormatted": "19.77조 원", "operatingProfit": 8.08, "operatingProfitFormatted": "8.08조 원", "netIncome": 8.00, "netIncomeFormatted": "8.00조 원", "operatingMargin": 40.9},
                ],
            },
            "hanmi-semi": {
                "companyName": "한미반도체",
                "ticker": "042700",
                "currentPrice": "92,000",
                "changePrice": "1,200",
                "changeRate": "+1.32%",
                "quoteAvailable": True,
                "marketCap": "8.9조 원",
                "per": "32.0배",
                "pbr": "11.5배",
                "roe": "36.0%",
                "debtRatio": "22.0%",
                "foreignRate": "16.5%",
                "annualFinancials": [
                    {"period": "2024", "periodType": "annual", "basis": "CFS", "unit": "억 원", "revenue": 5589, "revenueFormatted": "5,589억 원", "operatingProfit": 2554, "operatingProfitFormatted": "2,554억 원", "netIncome": 1900, "netIncomeFormatted": "1,900억 원", "operatingMargin": 45.7},
                ],
                "quarterlyFinancials": [],
                "news": [
                    {"date": "2026.11.03", "publisher": "서울경제", "title": "한미반도체 신규 장비 수주", "summary": "TC본더 공급 계약 체결", "sourceId": "src-news-hanmi"},
                ],
            },
        },
        "sources": [
            {"sourceId": "src-dart-samsung", "companyId": "samsung-elec", "companyName": "삼성전자", "type": "financial_statement", "title": "삼성전자 감사보고서", "publisher": "DART", "date": "2025.03"},
            {"sourceId": "src-news-samsung", "companyId": "samsung-elec", "companyName": "삼성전자", "type": "news", "title": "삼성전자 차세대 공정 발표", "publisher": "한경", "date": "2026.11.04"},
            {"sourceId": "src-dart-hynix", "companyId": "sk-hynix", "companyName": "SK하이닉스", "type": "financial_statement", "title": "SK하이닉스 사업보고서", "publisher": "DART", "date": "2025.03"},
            {"sourceId": "src-news-hynix", "companyId": "sk-hynix", "companyName": "SK하이닉스", "type": "news", "title": "SK하이닉스 HBM3E 공급 확대", "publisher": "매경", "date": "2026.11.04"},
            {"sourceId": "src-news-hanmi", "companyId": "hanmi-semi", "companyName": "한미반도체", "type": "news", "title": "한미반도체 신규 장비 수주", "publisher": "서울경제", "date": "2026.11.03"},
        ],
    }


class SelectedCompanyExportTests(unittest.TestCase):
    def test_export_second_company_matches_selected_company_data_and_does_not_mutate_result(self):
        result = multi_company_result_fixture()
        original = deepcopy(result)

        rows_hynix = build_report_rows(result, company_id="sk-hynix")
        flat_hynix = "\n".join(" | ".join(r) for r in rows_hynix)

        self.assertIn("[3. SK하이닉스 연간 실적 추이]", flat_hynix)
        self.assertIn("66.19조 원", flat_hynix)
        self.assertIn("23.47조 원", flat_hynix)
        self.assertIn("19.77조 원", flat_hynix)
        self.assertIn("195,000원", flat_hynix)
        self.assertIn("SK하이닉스 HBM3E 공급 확대", flat_hynix)
        self.assertNotIn("300.87조 원", flat_hynix)
        self.assertNotIn("삼성전자 차세대 공정 발표", flat_hynix)
        self.assertEqual(result, original)

        csv_bytes, csv_name, _ = export_report_csv(result, company_id="sk-hynix")
        self.assertIn("SK하이닉스", csv_name)
        self.assertIn("66.19조 원", csv_bytes.decode("utf-8-sig"))

        _, out_name, _ = export_report_excel_or_csv(result, prefer_xlsx=False, company_id="sk-hynix")
        self.assertIn("SK하이닉스", out_name)

    def test_export_third_company_in_explore_mode_uses_third_company_snapshot(self):
        result = multi_company_result_fixture()
        rows_hanmi = build_report_rows(result, company_id="hanmi-semi")
        flat_hanmi = "\n".join(" | ".join(r) for r in rows_hanmi)

        self.assertIn("[3. 한미반도체 연간 실적 추이]", flat_hanmi)
        self.assertIn("5,589억 원", flat_hanmi)
        self.assertIn("92,000원", flat_hanmi)
        self.assertIn("한미반도체 신규 장비 수주", flat_hanmi)
        self.assertNotIn("300.87조 원", flat_hanmi)
        self.assertNotIn("66.19조 원", flat_hanmi)

    def test_invalid_company_id_raises_value_error_instead_of_falling_back_to_first_company(self):
        result = multi_company_result_fixture()
        with self.assertRaises(ValueError):
            resolve_company_view(result, company_id="unknown-company")
        with self.assertRaises(ValueError):
            build_report_rows(result, company_id="unknown-company")
        with self.assertRaises(ValueError):
            export_report_excel_or_csv(result, company_id="unknown-company")

    def test_canvas_switcher_updates_export_url_with_selected_company_id(self):
        result = multi_company_result_fixture()
        result["sessionId"] = "sess-export"
        downloads = []
        buttons = []
        fake_ui = MagicMock()
        fake_ui.download.side_effect = lambda url: downloads.append(url)

        def track_btn(*args, **kwargs):
            m = MagicMock()
            label = args[0] if args else None
            buttons.append((label, kwargs))
            m.props.return_value = m
            m.classes.return_value = m
            return m

        fake_ui.button.side_effect = track_btn

        ctrl = CanvasPanelController(Mock())
        ctrl.bind_container(MagicMock())

        with patch("frontend.components.canvas_panel.ui", fake_ui):
            ctrl.open_result(result)
            # Trigger download for initial company (samsung-elec)
            dl_cb_0 = next(kw["on_click"] for lbl, kw in buttons if lbl == "엑셀 다운로드")
            dl_cb_0(None)
            self.assertEqual(
                downloads[-1],
                "/api/export/res-multi-001?format=xlsx&session_id=sess-export&company_id=samsung-elec",
            )

            # Switch to 2nd company (sk-hynix)
            buttons.clear()
            ctrl._set_company_idx(1)
            dl_cb_1 = next(kw["on_click"] for lbl, kw in buttons if lbl == "엑셀 다운로드")
            dl_cb_1(None)
            self.assertEqual(
                downloads[-1],
                "/api/export/res-multi-001?format=xlsx&session_id=sess-export&company_id=sk-hynix",
            )


if __name__ == "__main__":
    unittest.main()
