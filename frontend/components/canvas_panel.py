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
from urllib.parse import quote as url_quote
try:
    from nicegui import ui
except ImportError:
    ui = None  # type: ignore[assignment]
from backend.services.finance.result_data import (
    annual_financial_rows,
    build_financial_chart_options,
    is_forecast_row,
    percent_value,
    resolve_company_view,
    select_chart_financial_rows,
    select_price_history,
    source_http_url,
)
from backend.services.finance.basis_presentation import basis_label
from backend.adapters.market_client import quote_change_fields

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
        self.include_forecast: bool = True  # Separate dashed series for (E) forecast; toggleable to confirmed-only
        self.root_box: Optional[ui.column] = None

    def bind_container(self, container: ui.column) -> None:
        self.root_box = container

    def open_result(self, result: Dict[str, Any], preferred_tab: Optional[str] = None) -> None:
        self.current_result = result
        self.selected_company_idx = 0
        self.active_tab = preferred_tab or result.get("preferredCanvasTab") or "financials"
        if result.get("quarterlyResults"):
            self.fin_mode = "quarter"
            self.include_forecast = False
        elif result.get("annualResults"):
            self.fin_mode = "annual"
            self.include_forecast = False
        if result.get("preferredPricePeriod"):
            self.price_period = result["preferredPricePeriod"]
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

    def _toggle_forecast(self) -> None:
        self.include_forecast = not self.include_forecast
        self.render()

    def _resolve_active_company_data(self, res: Dict[str, Any]) -> Dict[str, Any]:
        return resolve_company_view(res, company_idx=self.selected_company_idx)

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
            # Top Header Bar (Pinned at top of canvas on both mobile 390x844 and desktop >=1024px)
            with ui.row().classes(
                "canvas-top-header sticky top-0 z-20 w-full px-4 sm:px-5 py-3.5 bg-slate-900 text-white items-center justify-between border-b border-slate-800 shrink-0 no-wrap gap-2"
            ):
                with ui.column().classes("gap-0.5 min-w-0 flex-1"):
                    with ui.row().classes("items-center gap-2 flex-wrap"):
                        ui.label(target_comp.get("name", "상세 분석 캔버스")).classes("text-base font-bold text-white truncate")
                        if quote and quote.get("ticker"):
                            ui.label(quote["ticker"]).classes(
                                "text-[11px] font-mono px-2 py-0.5 rounded bg-slate-800 text-teal-300 border border-slate-700"
                            )
                    ui.label(target_comp.get("SelectReason", "심층 시각화 및 근거 캔버스")).classes(
                        "text-xs text-slate-400 line-clamp-1"
                    )

                with ui.row().classes("items-center gap-1.5 shrink-0 no-wrap"):
                    if result_id:
                        selected_cid = target_comp.get("id", "")
                        session_q = url_quote(str(res.get("sessionId") or "").strip(), safe="")
                        query = ["format=xlsx"]
                        if session_q:
                            query.append(f"session_id={session_q}")
                        if selected_cid and selected_cid != "-":
                            query.append(f"company_id={url_quote(str(selected_cid), safe='')}")
                        export_url = f"/api/export/{url_quote(str(result_id), safe='')}?{'&'.join(query)}"
                        ui.button(
                            "엑셀 다운로드",
                            icon="download",
                            on_click=lambda _, url=export_url: ui.download(url),
                        ).props("unelevated dense no-caps").classes(
                            "text-xs font-bold bg-[#008e96] hover:bg-[#00747b] text-white px-2.5 sm:px-3 py-1.5 rounded-lg shrink-0"
                        )
                    ui.button(icon="close", on_click=self.close).props(
                        "flat round dense color=white aria-label=캔버스닫기"
                    ).classes("shrink-0")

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
            with ui.row().classes("w-full px-4 sm:px-5 pt-3 bg-white border-b border-slate-200 gap-2 shrink-0 overflow-x-auto no-wrap"):
                tabs = [
                    ("price", "주가 · 밸류에이션", "show_chart"),
                    ("financials", "실적 · 재무 추이", "bar_chart"),
                    ("news", "뉴스 · 공시 근거", "newspaper"),
                ]
                for tid, tlabel, ticon in tabs:
                    is_active = self.active_tab == tid
                    btn_cls = (
                        "px-3 py-2 text-xs font-bold text-[#008e96] border-b-2 border-[#008e96] rounded-none shrink-0"
                        if is_active
                        else "px-3 py-2 text-xs font-medium text-slate-500 hover:text-slate-800 rounded-none shrink-0"
                    )
                    ui.button(
                        tlabel,
                        icon=ticon,
                        on_click=lambda _, t=tid: self._set_tab(t),
                    ).props("flat dense no-caps").classes(btn_cls)

            # Tab Body Scroll Area (Scroll-isolated on mobile and desktop)
            with ui.column().classes(
                "canvas-scroll-body w-full flex-1 min-h-0 overflow-y-auto overscroll-contain p-4 sm:p-5 gap-5 bg-slate-50"
            ):
                if self.active_tab == "price":
                    self._render_price_tab(target_comp, quote, active_data)
                elif self.active_tab == "financials":
                    self._render_financials_tab(target_comp, quote, active_data)
                else:
                    self._render_news_tab(target_comp, active_data)

    def _render_price_tab(
        self,
        company: Dict[str, Any],
        quote: Optional[Dict[str, Any]],
        active_data: Dict[str, Any],
    ) -> None:
        quote_available = bool(
            quote and quote.get("quoteAvailable", quote.get("currentPrice") not in (None, "", "-", "0"))
        )
        with ui.card().classes("w-full p-4 rounded-2xl bg-white border border-slate-200 shadow-none"):
            if quote:
                with ui.row().classes("w-full items-baseline justify-between flex-wrap gap-2"):
                    with ui.row().classes("items-baseline gap-2.5"):
                        if quote_available:
                            if quote.get("quoteLabel"):
                                ui.label(quote["quoteLabel"]).classes("text-xs font-medium text-slate-600")
                            ui.label(f"{quote.get('currentPrice', '-')}원").classes("text-2xl font-extrabold text-slate-900")
                            changes = quote_change_fields(quote)
                            amount_text = f"{changes['changePrice']}원" if changes['changePrice'] is not None else "미확인"
                            rate_text = str(changes['changeRate']) if changes['changeRate'] is not None else "등락률 미확인"
                            direction_color = {1: "text-rose-600", -1: "text-blue-600"}.get(changes['direction'], "text-slate-500")
                            ui.label(f"전일대비 {amount_text} ({rate_text})").classes(f"text-xs font-bold {direction_color}")
                        else:
                            ui.label("현재가 미확인").classes("text-lg font-bold text-slate-700")
                            ui.label("시세 일부 미수집 · 확인된 재무·공시 지표를 함께 제공합니다").classes(
                                "text-xs font-medium text-slate-500"
                            )
                    ui.label(f"조회 시각: {quote.get('fetchedAt', '-')}").classes("text-[11px] text-slate-400")
                if quote.get("perWarning"):
                    ui.label(f"※ {quote['perWarning']}").classes(
                        "text-[11px] font-medium text-amber-800 bg-amber-50 border border-amber-200 rounded-lg px-2.5 py-1.5 mt-2 w-full"
                    )
            else:
                ui.label(f"{company.get('name', '-')} 시세 및 밸류에이션 추이").classes("text-sm font-bold text-slate-800")
                ui.label("현재가 미확인 · 공시된 재무 및 뉴스 탭 데이터를 확인해 주세요.").classes("text-xs text-slate-500 mt-1")

        history: List[Dict[str, Any]] = active_data.get("priceHistory") or []
        sliced = select_price_history(history, self.price_period)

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
                            "name": "일별 주가(원)",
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
        has_any_forecast = any(is_forecast_row(r) for r in raw_list)
        display_list = select_chart_financial_rows(
            raw_list,
            count=self.fin_count,
            include_forecast=self.include_forecast,
        )
        chart_bundle = build_financial_chart_options(display_list)
        unit_label = chart_bundle["unitLabel"]
        norm_rows = chart_bundle["normalizedRows"]

        with ui.card().classes("w-full p-4 rounded-2xl bg-white border border-slate-200 shadow-none"):
            with ui.row().classes("w-full items-center justify-between mb-3 flex-wrap gap-2"):
                ui.label(f"{company.get('name', '-')} 매출액 · 영업이익 추이 (단위: {unit_label})").classes(
                    "text-xs font-bold text-slate-800"
                )
                with ui.row().classes("items-center gap-1.5 flex-wrap"):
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

                    if has_any_forecast:
                        f_cls = (
                            "text-[11px] font-bold px-2 py-1 rounded-md bg-amber-600 text-white"
                            if self.include_forecast
                            else "text-[11px] font-medium px-2 py-1 rounded-md bg-amber-50 text-amber-800 border border-amber-200"
                        )
                        ui.button(
                            "추정치(E) 포함" if self.include_forecast else "확정 실적만 표시",
                            on_click=self._toggle_forecast,
                        ).props("flat dense no-caps").classes(f_cls)

            if norm_rows:
                if chart_bundle["hasForecast"]:
                    ui.label(
                        "※ 점선 테두리 막대는 증권사 컨센서스 추정치((E) 예상)이며 확정 결산 실적이 아닙니다."
                    ).classes("text-[11px] font-medium text-amber-800 bg-amber-50 border border-amber-200 rounded-lg px-2.5 py-1 mb-2 w-full")
                ui.echart(chart_bundle["echartOptions"]).classes("w-full h-[400px] sm:h-80")
            else:
                empty_message = (
                    "확정 실적이 없습니다. 추정치(E) 포함을 선택하면 확인할 수 있습니다."
                    if has_any_forecast and not self.include_forecast
                    else "표시할 재무 추이 데이터가 없습니다."
                )
                ui.label(empty_message).classes("text-xs text-slate-400 py-8 text-center w-full")

        if norm_rows:
            with ui.card().classes("w-full p-4 rounded-2xl bg-white border border-slate-200 shadow-none"):
                bases = {f.get('basis', 'UNKNOWN') for f in norm_rows}
                summary_basis = basis_label(next(iter(bases))) if len(bases) == 1 else '기간별 기준 확인'
                ui.label(f"손익계산서 요약 · {summary_basis} (단위: {unit_label}, %)").classes("text-xs font-bold text-slate-800 mb-2")
                columns = [
                    {"name": "period", "label": "기간", "field": "period", "align": "left"},
                    {"name": "kind", "label": "구분", "field": "kind", "align": "left"},
                    {"name": "basis", "label": "회계 기준", "field": "basis", "align": "left"},
                    {"name": "revenue", "label": f"매출액({unit_label})", "field": "revenue", "align": "right"},
                    {"name": "operatingProfit", "label": f"영업이익({unit_label})", "field": "operatingProfit", "align": "right"},
                    {"name": "netIncome", "label": f"당기순이익({unit_label})", "field": "netIncome", "align": "right"},
                    {"name": "operatingMargin", "label": "영업이익률(%)", "field": "operatingMargin", "align": "right"},
                ]
                rows = [
                    {
                        "period": f.get("period", "-"),
                        "kind": "예상(E)" if f.get("isForecast") else "확정",
                        "basis": basis_label(f.get('basis')),
                        "revenue": "미확인" if f.get('normalizedRevenue') is None else f"{f['normalizedRevenue']:,.2f}",
                        "operatingProfit": "미확인" if f.get('normalizedOperatingProfit') is None else f"{f['normalizedOperatingProfit']:,.2f}",
                        "netIncome": (
                            "미확인"
                            if f.get("normalizedNetIncome") is None
                            else f"{f.get('normalizedNetIncome', 0):,.2f}"
                        ),
                        "operatingMargin": f"{margin:g}%" if (margin := percent_value(f.get('operatingMargin'))) is not None else "미확인",
                    }
                    for f in norm_rows
                ]
                ui.table(columns=columns, rows=rows, row_key="period").props("flat bordered dense").classes("w-full text-xs")

    def _render_news_tab(
        self,
        company: Dict[str, Any],
        active_data: Dict[str, Any],
    ) -> None:
        news_list: List[Dict[str, Any]] = active_data.get("news") or []
        sources_list: List[Dict[str, Any]] = active_data.get("sources") or []
        src_map = {s["sourceId"]: s for s in sources_list if s.get("sourceId")}

        with ui.column().classes("w-full gap-3"):
            ui.label(f"{company.get('name', '-')} 관련 핵심 뉴스 및 공시 근거").classes("text-xs font-bold text-slate-800")
            if not news_list:
                ui.label("이 분석에서 확인된 관련 뉴스가 없습니다.").classes("text-xs text-slate-400")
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

                    if article_url := source_http_url(n.get("articleUrl")):
                        ui.link(
                            f"{n.get('title', '-')} ↗",
                            article_url,
                            new_tab=True,
                        ).classes("text-sm font-bold text-slate-900 hover:text-[#008e96] no-underline leading-snug")
                    else:
                        ui.label(n.get("title", "-")).classes("text-sm font-bold text-slate-900 leading-snug")

                    ui.label(n.get("summary", "-")).classes("text-xs text-slate-600 leading-relaxed")
