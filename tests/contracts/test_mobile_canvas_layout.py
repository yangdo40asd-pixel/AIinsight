"""P05 unit and layout contract tests for mobile (390x844) and desktop (>=1024px) canvas overlay and scroll isolation."""
from __future__ import annotations

from pathlib import Path
import unittest
from unittest.mock import MagicMock, Mock, patch

from frontend.components.canvas_panel import CanvasPanelController
from frontend.styles import CUSTOM_CSS


class MobileCanvasLayoutTests(unittest.TestCase):
    def test_custom_css_elevates_mobile_canvas_above_quasar_header_and_preserves_desktop_split(self):
        self.assertIn("@media (max-width: 1023.98px)", CUSTOM_CSS)
        self.assertIn("z-index: 2100 !important;", CUSTOM_CSS)
        self.assertIn("height: 100dvh !important;", CUSTOM_CSS)
        self.assertIn("@media (min-width: 1024px)", CUSTOM_CSS)
        self.assertIn("width: 520px !important;", CUSTOM_CSS)
        self.assertIn(".canvas-scroll-body", CUSTOM_CSS)
        self.assertIn("overscroll-behavior: contain !important;", CUSTOM_CSS)

    def test_chat_page_uses_mobile_canvas_overlay_and_min_h_0_scroll_containers(self):
        page_path = Path(__file__).resolve().parents[2] / "frontend" / "pages" / "chat_page.py"
        page_source = page_path.read_text(encoding="utf-8")
        self.assertIn("mobile-canvas-overlay", page_source)
        self.assertIn("z-[2100]", page_source)
        self.assertIn("h-[100dvh]", page_source)
        self.assertIn("lg:static", page_source)
        self.assertIn("lg:w-[520px]", page_source)
        self.assertIn("min-h-0", page_source)
        self.assertIn("overscroll-contain", page_source)

    def test_canvas_panel_header_close_button_and_tab_switching_stay_pinned_with_scroll_body(self):
        row_classes = []
        col_classes = []
        buttons = []
        fake_ui = MagicMock()

        def track_row():
            m = MagicMock()
            m.classes.side_effect = lambda c: row_classes.append(c) or m
            return m

        def track_col():
            m = MagicMock()
            m.classes.side_effect = lambda c: col_classes.append(c) or m
            return m

        def track_btn(*args, **kwargs):
            m = MagicMock()
            label = args[0] if args else None
            buttons.append((label, kwargs))
            m.props.return_value = m
            m.classes.return_value = m
            return m

        fake_ui.row.side_effect = track_row
        fake_ui.column.side_effect = track_col
        fake_ui.button.side_effect = track_btn

        ctrl = CanvasPanelController(Mock())
        root_box = MagicMock()
        ctrl.bind_container(root_box)

        sample_result = {
            "resultId": "res-mobile-test",
            "companies": [
                {"id": "samsung-elec", "name": "삼성전자", "SelectReason": "메모리 반도체 선도"},
                {"id": "sk-hynix", "name": "SK하이닉스", "SelectReason": "HBM 메모리 경쟁력"},
            ],
            "annualFinancials": [
                {"period": "2024", "periodType": "annual", "basis": "CFS", "unit": "조 원", "revenue": 300.87, "operatingProfit": 32.73, "operatingMargin": 10.9}
            ],
            "quarterlyFinancials": [],
            "priceHistory": [],
            "news": [],
            "liveQuotes": {
                "samsung-elec": {"ticker": "005930", "currentPrice": "58,000", "changePrice": "500", "changeRate": "+0.87%", "quoteAvailable": True}
            },
        }

        with patch("frontend.components.canvas_panel.ui", fake_ui):
            ctrl.open_result(sample_result, preferred_tab="financials")
            root_box.set_visibility.assert_called_with(True)

            # Verify pinned header and isolated scroll body classes exist
            self.assertTrue(any("canvas-top-header" in c and "sticky top-0" in c and "shrink-0" in c for c in row_classes))
            self.assertTrue(any("canvas-scroll-body" in c and "min-h-0" in c and "overflow-y-auto" in c and "overscroll-contain" in c for c in col_classes))

            # Verify close button and download button are present in header
            self.assertTrue(any(lbl == "엑셀 다운로드" for lbl, _ in buttons))
            close_btns = [kw for lbl, kw in buttons if kw.get("icon") == "close"]
            self.assertEqual(len(close_btns), 1)

            # Switch across tabs (price -> news -> financials) and verify close button remains accessible
            for tab_id in ("price", "news", "financials"):
                buttons.clear()
                ctrl._set_tab(tab_id)
                self.assertEqual(ctrl.active_tab, tab_id)
                self.assertTrue(any(kw.get("icon") == "close" for _, kw in buttons))

            # Invoke close callback and confirm visibility is set to False
            close_cb = next(kw["on_click"] for _, kw in buttons if kw.get("icon") == "close")
            close_cb()
            root_box.set_visibility.assert_called_with(False)


if __name__ == "__main__":
    unittest.main()
