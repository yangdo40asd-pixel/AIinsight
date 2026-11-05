"""
Right Slide-Over Analysis Canvas Component (`frontend/components/canvas_panel.py`).
Provides:
- Company Switcher Bar when viewing multi-company / comparison results (`UI02`)
- 3 specialized tabs:
  1. `주가 (Price)`: 1M/3M/1Y/All period filter, interactive ECharts area/line chart, PER/PBR/ROE tooltips (`?`), and live valuation cards.
  2. `실적·재무 (Financials)`: Annual vs Quarterly toggle, multi-year period selector, high-contrast ECharts bar chart with direct top labels & zero reference line, and K-IFRS table.
  3. `뉴스·공시 (News)`: Verified news list with clickable external `articleUrl` links and source drawer button.
- 7-section pivoted Excel/CSV export button (`/api/export/{result_id}`).
"""
from __future__ import annotations
from typing import Any, Callable, Dict, List, Optional
from nicegui import ui
from backend.services.result_data import annual_financial_rows
from backend.services.basis_presentation import basis_label, basis_sources_caption

METRIC_TOOLTIPS: Dict[str, str] = {
    "PER": "PER(주가수익비율) = 현재 주가 ÷ 주당순이익(EPS). 기업이 벌어들인 순이익 대비 주가가 몇 배에 거래되는지 나타내며, 일시적 순이익 급감 시에는 왜곡될 수 있으므로 동종 업종 평균 및 영업이익 추이와 함께 비교해야 합니다.",
    "PBR": "PBR(주가순자산비율) = 현재 주가 ÷ 주당순자산(BPS). 기업의 순자산(자본총계) 대비 시가총액이 몇 배인지 나타내며, 1배 미만이면 장부가치보다 낮게 거래됨을 의미합니다.",
    "ROE": "ROE(자기자본이익률) = (당기순이익 ÷ 자기자본) × 100. 기업이 자기자본을 활용해 연간 얼마만큼의 순이익을 창출했는지 보여주는 대표적인 주주 자본 효율성 지표입니다.",
    "부채비율": "부채비율 = (부채총계 ÷ 자본총계) × 100. 기업의 재무 건전성과 타인자본 의존도를 나타내는 안정성 지표입니다.",
}


class CanvasPanelController:
    def __init__(self, on_open_source: Callable[[Dict[str, Any]], None]) -> None:
        self.on_open_source = on_open_source
        self.current_result: Optional[Dict[str, Any]] = None
        self.selected_company_idx: int = 0
        self.active_tab: str = "financials"
        self.price_period: str = "1Y"  # "1M" | "3M" | "1Y" | "ALL"
        self.fin_mode: str = "annual"  # "annual" | "quarter"
        self.fin_count: int = 4        # 3 or 4 periods
        self.root_box: Optional[ui.column] = None

    def bind_container(self, container: ui.column) -> None:
        self.root_box = container

    def open_result(self, result: Dict[str, Any], preferred_tab: Optional[str] = None) -> None:
        self.current_result = result
        self.selected_company_idx = 0
        self.active_tab = preferred_tab or result.get("preferredCanvasTab") or "financials"
        if self.root_box:
            self.root_box.set_visibility(True)
        self.render()

    def close(self) -> None:
        if self.root_box:
            self.root_box.set_visibility(False)

    def _set_company_idx(self, idx: int) -> None:
        self.selected_company_idx = idx
        self.render()

    def _set_tab(self, tab: str) -> None:
        self.active_tab = tab
        self.render()

    def _set_price_period(self, period: str) -> None:
        self.price_period = period
        self.render()

    def _set_fin_mode(self, mode: str) -> None:
        self.fin_mode = mode
        self.render()

    def _set_fin_count(self, count: int) -> None:
        self.fin_count = count
        self.render()

    def _resolve_active_company_data(self, res: Dict[str, Any]) -> Dict[str, Any]:
        companies = res.get("companies") or []
        idx = self.selected_company_idx if 0 <= self.selected_company_idx < len(companies) else 0
        target_comp = companies[idx] if companies else {"id": "-", "name": "분석 종목", "SelectReason": ""}
        live_quotes = res.get("liveQuotes") or {}
        quote = live_quotes.get(target_comp.get("id", ""))

        if idx == 1:
            peer_snapshot = quote if quote and 'annualFinancials' in quote else {'financials': res.get('peerFinancials', [])}
            fin_annual = annual_financial_rows(peer_snapshot)
            fin_quarter = quote.get("quarterlyFinancials") if (quote and quote.get("quarterlyFinancials")) else []
            price_hist = res.get("peerPriceHistory") or (quote.get("priceHistory") if quote else []) or []
            comp_news = res.get("peerNews") or (quote.get("news") if quote else []) or []
        elif idx >= 1:
            selected = quote or {}
            fin_annual = annual_financial_rows(selected)
            fin_quarter = selected.get("quarterlyFinancials") or []
            price_hist = selected.get("priceHistory") or []
            comp_news = selected.get("news") or []
        else:
            fin_annual = annual_financial_rows(res)
            fin_quarter = res.get("quarterlyFinancials") or []
            price_hist = res.get("priceHistory") or []
            comp_news = (res.get("primaryNews") or (quote or {}).get("news") or []) if len(companies) > 1 else (res.get("news") or [])

        return {
            "company": target_comp,
            "quote": quote,
            "annualFinancials": fin_annual,
            "quarterlyFinancials": fin_quarter,
            "priceHistory": price_hist,
            "news": comp_news,
        }

    def render(self) -> None:
        if not self.root_box:
            return
        self.root_box.clear()
        if not self.current_result:
            return

        res = self.current_result
        companies = res.get("companies") or []
        active_data = self._resolve_active_company_data(res)
        target_comp = active_data["company"]
        quote = active_data["quote"]
        result_id = res.get("resultId", "")

        with self.root_box:
            # Top Header Bar
            with ui.row().classes(
                "w-full px-4 sm:px-5 py-3.5 bg-slate-900 text-white items-center justify-between border-b border-slate-800 shrink-0"
            ):
                with ui.column().classes("gap-0.5"):
                    with ui.row().classes("items-center gap-2"):
                        ui.label(target_comp.get("name", "상세 분석 캔버스")).classes("text-base font-bold text-white")
                        if quote and quote.get("ticker"):
                            ui.label(quote["ticker"]).classes(
                                "text-[11px] font-mono px-2 py-0.5 rounded bg-slate-800 text-teal-300 border border-slate-700"
                            )
                    ui.label(target_comp.get("SelectReason", "심층 시각화 및 근거 캔버스")).classes(
                        "text-xs text-slate-400 line-clamp-1"
                    )

                with ui.row().classes("items-center gap-2"):
                    if result_id:
                        ui.button(
                            "엑셀 다운로드",
                            icon="download",
                            on_click=lambda: ui.download(f"/api/export/{result_id}?format=xlsx"),
                        ).props("unelevated dense no-caps").classes(
                            "text-xs font-bold bg-[#008e96] hover:bg-[#00747b] text-white px-3 py-1.5 rounded-lg"
                        )
                    ui.button(icon="close", on_click=self.close).props("flat round dense color=white")

            # Company Switcher Bar when 2+ companies exist in result (UI02)
            if len(companies) >= 2:
                with ui.row().classes(
                    "w-full px-4 sm:px-5 py-2 bg-slate-100 border-b border-slate-200 items-center gap-1.5 flex-wrap shrink-0"
                ):
                    ui.label("분석 종목 전환:").classes("text-[11px] font-bold text-slate-500 mr-1")
                    for idx, comp in enumerate(companies[:4]):
                        is_sel = idx == self.selected_company_idx
                        c_cls = (
                            "text-xs font-bold px-2.5 py-1 rounded-lg bg-[#008e96] text-white"
                            if is_sel
                            else "text-xs font-medium px-2.5 py-1 rounded-lg bg-white text-slate-700 border border-slate-300 hover:bg-teal-50"
                        )
                        ui.button(
                            comp.get("name", f"종목 {idx + 1}"),
                            on_click=lambda _, i=idx: self._set_company_idx(i),
                        ).props("flat dense no-caps").classes(c_cls)

            # 3-Tab Switcher
            with ui.row().classes("w-full px-4 sm:px-5 pt-3 bg-white border-b border-slate-200 gap-2 shrink-0"):
                tabs = [
                    ("price", "주가 · 밸류에이션", "show_chart"),
                    ("financials", "실적 · 재무 추이", "bar_chart"),
                    ("news", "뉴스 · 공시 근거", "newspaper"),
                ]
                for tid, tlabel, ticon in tabs:
                    is_active = self.active_tab == tid
                    btn_cls = (
                        "px-3 py-2 text-xs font-bold text-[#008e96] border-b-2 border-[#008e96] rounded-none"
                        if is_active
                        else "px-3 py-2 text-xs font-medium text-slate-500 hover:text-slate-800 rounded-none"
                    )
                    ui.button(
                        tlabel,
                        icon=ticon,
                        on_click=lambda _, t=tid: self._set_tab(t),
                    ).props("flat dense no-caps").classes(btn_cls)

            # Tab Body Scroll Area
            with ui.column().classes("w-full flex-1 overflow-y-auto p-4 sm:p-5 gap-5 bg-slate-50"):
                if self.active_tab == "price":
                    self._render_price_tab(target_comp, quote, active_data)
                elif self.active_tab == "financials":
                    self._render_financials_tab(target_comp, quote, active_data)
                else:
                    self._render_news_tab(target_comp, active_data, res)

    def _render_price_tab(
        self,
        company: Dict[str, Any],
        quote: Optional[Dict[str, Any]],
        active_data: Dict[str, Any],
    ) -> None:
        with ui.card().classes("w-full p-4 rounded-2xl bg-white border border-slate-200 shadow-none"):
            if quote:
                with ui.row().classes("w-full items-baseline justify-between flex-wrap gap-2"):
                    with ui.row().classes("items-baseline gap-2.5"):
                        ui.label(f"{quote.get('currentPrice', '-')}원").classes("text-2xl font-extrabold text-slate-900")
                        rate_str = str(quote.get("changeRate", "0%"))
                        is_up = not rate_str.startswith("-") and rate_str != "0%"
                        rate_cls = "text-xs font-bold text-rose-600" if is_up else "text-xs font-bold text-blue-600"
                        ui.label(f"전일대비 {quote.get('changePrice', '0')}원 ({rate_str})").classes(rate_cls)
                    ui.label(f"기준: {quote.get('fetchedAt', '-')}").classes("text-[11px] text-slate-400")
                if quote.get("perWarning"):
                    ui.label(f"※ {quote['perWarning']}").classes(
                        "text-[11px] font-medium text-amber-800 bg-amber-50 border border-amber-200 rounded-lg px-2.5 py-1.5 mt-2 w-full"
                    )
            else:
                ui.label(f"{company.get('name', '-')} 시세 및 밸류에이션 추이").classes("text-sm font-bold text-slate-800")
                ui.label(company.get("financialHighlight", "-")).classes("text-xs text-slate-500 mt-1")

        history: List[Dict[str, Any]] = active_data.get("priceHistory") or []
        slice_map = {"1M": 22, "3M": 65, "1Y": 250, "ALL": 9999}
        sliced = history[-slice_map.get(self.price_period, 250):] if history else []

        with ui.card().classes("w-full p-4 rounded-2xl bg-white border border-slate-200 shadow-none"):
            with ui.row().classes("w-full items-center justify-between mb-3 flex-wrap gap-2"):
                ui.label("일별 주가 추이 (네이버 증권 조회)").classes("text-xs font-bold text-slate-800")
                with ui.row().classes("gap-1"):
                    for p_code, p_label in [("1M", "1개월"), ("3M", "3개월"), ("1Y", "1년"), ("ALL", "전체")]:
                        active = self.price_period == p_code
                        cls = (
                            "text-[11px] font-bold px-2.5 py-1 rounded-md bg-[#008e96] text-white"
                            if active
                            else "text-[11px] font-medium px-2.5 py-1 rounded-md bg-slate-100 text-slate-600 hover:bg-slate-200"
                        )
                        ui.button(
                            p_label,
                            on_click=lambda _, pc=p_code: self._set_price_period(pc),
                        ).props("flat dense no-caps").classes(cls)

            if sliced:
                dates = [p.get("date", "") for p in sliced]
                prices = [p.get("closePrice", 0) for p in sliced]
                min_p = min(prices)
                max_p = max(prices)
                pad = max(round((max_p - min_p) * 0.1), 100)
                ui.echart({
                    "tooltip": {
                        "trigger": "axis",
                        "backgroundColor": "#0f172a",
                        "borderColor": "#334155",
                        "textStyle": {"color": "#f8fafc", "fontSize": 12},
                    },
                    "grid": {"left": "14%", "right": "5%", "top": "10%", "bottom": "15%"},
                    "xAxis": {
                        "type": "category",
                        "data": dates,
                        "axisLabel": {"color": "#64748b", "fontSize": 10},
                    },
                    "yAxis": {
                        "type": "value",
                        "min": max(0, min_p - pad),
                        "max": max_p + pad,
                        "axisLabel": {"color": "#64748b", "fontSize": 10},
                        "splitLine": {"lineStyle": {"color": "#e2e8f0", "type": "dashed"}},
                    },
                    "series": [
                        {
                            "name": "종가(원)",
                            "type": "line",
                            "smooth": True,
                            "symbol": "none",
                            "data": prices,
                            "lineStyle": {"color": "#008e96", "width": 2.5},
                            "areaStyle": {
                                "color": {
                                    "type": "linear",
                                    "x": 0, "y": 0, "x2": 0, "y2": 1,
                                    "colorStops": [
                                        {"offset": 0, "color": "rgba(0, 142, 150, 0.28)"},
                                        {"offset": 1, "color": "rgba(0, 142, 150, 0.02)"},
                                    ],
                                }
                            },
                        }
                    ],
                }).classes("w-full h-64")
            else:
                ui.label("표시할 일별 주가 데이터가 없습니다.").classes("text-xs text-slate-400 py-8 text-center w-full")

        if quote:
            with ui.card().classes("w-full p-4 rounded-2xl bg-white border border-slate-200 shadow-none"):
                ui.label("핵심 투자지표 및 밸류에이션 가이드").classes("text-xs font-bold text-slate-800 mb-2")
                val_items = [
                    ("시가총액", quote.get("marketCap", "-"), None),
                    ("외국인 지분율", quote.get("foreignRate", "-"), None),
                    ("PER (주가수익비율)", quote.get("per", "-"), METRIC_TOOLTIPS["PER"]),
                    ("PBR (주가순자산비율)", quote.get("pbr", "-"), METRIC_TOOLTIPS["PBR"]),
                    ("ROE (자기자본이익률)", quote.get("roe", "-"), METRIC_TOOLTIPS["ROE"]),
                    ("부채비율", quote.get("debtRatio", "-"), METRIC_TOOLTIPS["부채비율"]),
                ]
                with ui.element("div").classes("w-full grid grid-cols-1 sm:grid-cols-2 gap-2.5"):
                    for v_label, v_val, v_tip in val_items:
                        with ui.column().classes("p-3 rounded-xl bg-slate-50 border border-slate-200 gap-1"):
                            with ui.row().classes("items-center justify-between w-full"):
                                ui.label(v_label).classes("text-[11px] font-medium text-slate-500")
                                if v_tip:
                                    with ui.icon("help_outline", size="14px").classes("text-slate-400 cursor-pointer"):
                                        ui.tooltip(v_tip).classes("bg-slate-900 text-white text-xs p-2.5 max-w-xs shadow-lg")
                            ui.label(str(v_val)).classes("text-sm font-bold text-slate-900")

    def _render_financials_tab(
        self,
        company: Dict[str, Any],
        quote: Optional[Dict[str, Any]],
        active_data: Dict[str, Any],
    ) -> None:
        annual_list = active_data.get("annualFinancials") or []
        quarter_list = active_data.get("quarterlyFinancials") or []

        raw_list = quarter_list if self.fin_mode == "quarter" else annual_list
        display_list = raw_list[-self.fin_count:] if raw_list else []
        unit_label = display_list[0].get("unit", "조 원") if display_list else "조 원"

        with ui.card().classes("w-full p-4 rounded-2xl bg-white border border-slate-200 shadow-none"):
            with ui.row().classes("w-full items-center justify-between mb-3 flex-wrap gap-2"):
                ui.label(f"{company.get('name', '-')} 매출액 · 영업이익 추이 (단위: {unit_label})").classes(
                    "text-xs font-bold text-slate-800"
                )
                with ui.row().classes("items-center gap-2"):
                    for m_key, m_label in [("annual", "연간 결산"), ("quarter", "분기 실적")]:
                        is_act = self.fin_mode == m_key
                        cls = (
                            "text-[11px] font-bold px-2.5 py-1 rounded-md bg-[#008e96] text-white"
                            if is_act
                            else "text-[11px] font-medium px-2.5 py-1 rounded-md bg-slate-100 text-slate-600"
                        )
                        ui.button(
                            m_label,
                            on_click=lambda _, mk=m_key: self._set_fin_mode(mk),
                        ).props("flat dense no-caps").classes(cls)

                    for c_num in (3, 4):
                        c_act = self.fin_count == c_num
                        c_cls = (
                            "text-[11px] font-bold px-2 py-1 rounded-md bg-slate-800 text-white"
                            if c_act
                            else "text-[11px] font-medium px-2 py-1 rounded-md bg-slate-100 text-slate-600"
                        )
                        ui.button(
                            f"최근 {c_num}기",
                            on_click=lambda _, cn=c_num: self._set_fin_count(cn),
                        ).props("flat dense no-caps").classes(c_cls)

            if display_list:
                periods = [str(f.get("period", "")) for f in display_list]
                revenues = [float(f.get("revenue", 0)) for f in display_list]
                op_profits = [float(f.get("operatingProfit", 0)) for f in display_list]

                ui.echart({
                    "tooltip": {
                        "trigger": "axis",
                        "axisPointer": {"type": "shadow"},
                        "backgroundColor": "#0f172a",
                        "borderColor": "#334155",
                        "textStyle": {"color": "#f8fafc", "fontSize": 12},
                    },
                    "legend": {
                        "data": [f"매출액({unit_label})", f"영업이익({unit_label})"],
                        "bottom": 0,
                        "textStyle": {"color": "#334155", "fontSize": 11, "fontWeight": "bold"},
                    },
                    "grid": {"left": "12%", "right": "6%", "top": "14%", "bottom": "18%"},
                    "xAxis": {
                        "type": "category",
                        "data": periods,
                        "axisLabel": {"color": "#1e293b", "fontWeight": "bold", "fontSize": 11},
                    },
                    "yAxis": {
                        "type": "value",
                        "axisLabel": {"color": "#475569", "fontSize": 10},
                        "splitLine": {"lineStyle": {"color": "#cbd5e1", "type": "dashed"}},
                    },
                    "series": [
                        {
                            "name": f"매출액({unit_label})",
                            "type": "bar",
                            "data": revenues,
                            "barMaxWidth": 34,
                            "itemStyle": {"color": "#008e96", "borderRadius": [6, 6, 0, 0]},
                            "label": {
                                "show": True,
                                "position": "top",
                                "color": "#0f766e",
                                "fontWeight": "bold",
                                "fontSize": 10,
                            },
                        },
                        {
                            "name": f"영업이익({unit_label})",
                            "type": "bar",
                            "data": op_profits,
                            "barMaxWidth": 34,
                            "itemStyle": {"color": "#1e293b", "borderRadius": [6, 6, 0, 0]},
                            "label": {
                                "show": True,
                                "position": "top",
                                "color": "#0f172a",
                                "fontWeight": "bold",
                                "fontSize": 10,
                            },
                            "markLine": {
                                "silent": True,
                                "symbol": "none",
                                "lineStyle": {"color": "#64748b", "type": "solid", "width": 1},
                                "data": [{"yAxis": 0}],
                            },
                        },
                    ],
                }).classes("w-full h-64")
            else:
                ui.label("표시할 재무 추이 데이터가 없습니다.").classes("text-xs text-slate-400 py-8 text-center w-full")

        if display_list:
            with ui.card().classes("w-full p-4 rounded-2xl bg-white border border-slate-200 shadow-none"):
                bases = {f.get('basis', 'UNKNOWN') for f in display_list}
                summary_basis = basis_label(next(iter(bases))) if len(bases) == 1 else '기간별 기준 확인'
                ui.label(f"손익계산서 요약 · {summary_basis} (단위: {unit_label}, %)").classes("text-xs font-bold text-slate-800 mb-2")
                columns = [
                    {"name": "period", "label": "기간", "field": "period", "align": "left"},
                    {"name": "basis", "label": "회계 기준", "field": "basis", "align": "left"},
                    {"name": "revenue", "label": "매출액", "field": "revenue", "align": "right"},
                    {"name": "operatingProfit", "label": "영업이익", "field": "operatingProfit", "align": "right"},
                    {"name": "netIncome", "label": "당기순이익", "field": "netIncome", "align": "right"},
                    {"name": "operatingMargin", "label": "영업이익률(%)", "field": "operatingMargin", "align": "right"},
                ]
                rows = [
                    {
                        "period": f.get("period", "-"),
                        "basis": basis_label(f.get('basis')),
                        "revenue": f.get("revenueFormatted") or f"{f.get('revenue', 0):,.2f}",
                        "operatingProfit": f.get("operatingProfitFormatted") or f"{f.get('operatingProfit', 0):,.2f}",
                        "netIncome": f.get("netIncomeFormatted")
                        or ("미공시" if f.get("netIncome") is None else f"{f.get('netIncome', 0):,.2f}"),
                        "operatingMargin": f"{f.get('operatingMargin', 0)}%",
                    }
                    for f in display_list
                ]
                ui.table(columns=columns, rows=rows, row_key="period").props("flat bordered dense").classes("w-full text-xs")
                ui.label(basis_sources_caption(display_list)).classes("text-[11px] text-slate-500 leading-relaxed break-all")

    def _render_news_tab(
        self,
        company: Dict[str, Any],
        active_data: Dict[str, Any],
        res: Dict[str, Any],
    ) -> None:
        news_list: List[Dict[str, Any]] = active_data.get("news") or []
        sources_list: List[Dict[str, Any]] = res.get("sources") or []
        src_map = {s["sourceId"]: s for s in sources_list if s.get("sourceId")}

        with ui.column().classes("w-full gap-3"):
            ui.label(f"{company.get('name', '-')} 관련 핵심 뉴스 및 공시 근거").classes("text-xs font-bold text-slate-800")
            if not news_list:
                ui.label("관련 뉴스 데이터가 없습니다.").classes("text-xs text-slate-400")
            for n in news_list:
                with ui.card().classes("w-full p-4 rounded-2xl bg-white border border-slate-200 shadow-none gap-2"):
                    with ui.row().classes("w-full items-center justify-between"):
                        ui.label(f"{n.get('publisher', '뉴스/공시')} · {n.get('date', '-')}").classes(
                            "text-[11px] font-semibold text-[#008e96]"
                        )
                        src_obj = src_map.get(n.get("sourceId", ""))
                        if src_obj:
                            ui.button(
                                "근거 검증",
                                icon="verified",
                                on_click=lambda _, so=src_obj: self.on_open_source(so),
                            ).props("flat dense no-caps").classes("text-[11px] text-slate-600 hover:text-[#008e96]")

                    if n.get("articleUrl"):
                        ui.link(
                            f"{n.get('title', '-')} ↗",
                            n["articleUrl"],
                            new_tab=True,
                        ).classes("text-sm font-bold text-slate-900 hover:text-[#008e96] no-underline leading-snug")
                    else:
                        ui.label(n.get("title", "-")).classes("text-sm font-bold text-slate-900 leading-snug")

                    ui.label(n.get("summary", "-")).classes("text-xs text-slate-600 leading-relaxed")
