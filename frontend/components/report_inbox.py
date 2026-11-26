"""Read-only inbox for automatically published market reports."""
from datetime import datetime
import sqlite3
from json import JSONDecodeError

from nicegui import run, ui

from db.daily_reports import DailyReportStore
from frontend.components.market_cards import render_market_issue, render_market_links


class ReportInbox:
    def __init__(self, store: DailyReportStore) -> None:
        self.store = store
        self.latest_id: str | None = None
        with ui.dialog() as self.dialog:
            with ui.card().classes("w-[48rem] max-w-[95vw] max-h-[85dvh] p-4 sm:p-6 flex-nowrap"):
                with ui.row().classes("w-full items-center justify-between no-wrap"):
                    ui.label("마감 리포트 수신함").classes("text-lg font-bold text-slate-900")
                    ui.button(icon="close", on_click=self.dialog.close).props('flat round dense aria-label="수신함 닫기"')
                self.content = ui.column().classes("w-full max-h-[68dvh] overflow-y-auto overflow-x-hidden pr-2 gap-3")
        ui.timer(30, self.check_delivery)

    async def check_delivery(self) -> None:
        try:
            reports = await run.io_bound(self.store.list_inbox, 1)
        except (sqlite3.Error, OSError, JSONDecodeError):
            return
        newest = reports[0]["id"] if reports else ""
        if newest and self.latest_id is not None and newest != self.latest_id:
            ui.notify("마감 리포트가 수신함에 도착했습니다.", type="info")
        self.latest_id = newest

    async def open(self) -> None:
        self.dialog.open()
        self.content.clear()
        with self.content:
            ui.label("리포트를 불러오는 중입니다.").classes("text-slate-600")
        try:
            reports = await run.io_bound(self.store.list_inbox)
        except (sqlite3.Error, OSError, JSONDecodeError):
            self.content.clear()
            with self.content:
                ui.label("수신함을 불러오지 못했습니다. 잠시 뒤 다시 열어 주세요.").classes("text-slate-600")
            return
        self.latest_id = reports[0]["id"] if reports else ""
        self.content.clear()
        with self.content:
            if not reports:
                ui.label("도착한 리포트가 아직 없습니다.").classes("text-slate-600")
                return
            by_id = {report["id"]: report for report in reports}
            selector = ui.select(
                {key: f"{report['tradingDate']} · {report['title']}" for key, report in by_id.items()},
                value=reports[0]["id"], label="거래일별 리포트",
            ).props("outlined dense").classes("w-full")
            detail = ui.column().classes("w-full gap-3")

            def select(report_id: str) -> None:
                detail.clear()
                with detail:
                    self._render_report(by_id[report_id])

            selector.on_value_change(lambda event: select(event.value))
            select(selector.value)

    @staticmethod
    def _render_report(report: dict) -> None:
        cutoff = datetime.fromisoformat(report["cutoff"]).strftime("%m-%d %H:%M")
        start = datetime.fromisoformat(report["windowStart"]).strftime("%m-%d %H:%M")
        ui.label(report["title"]).classes("text-xl font-bold text-slate-900")
        ui.label(f"기사 수집 범위 {start}~{cutoff} (한국 시각)").classes("text-xs text-slate-600")
        if report["coverage"] == "partial":
            ui.label("일부 시장 자료가 누락되어 확인된 내용만 제공합니다.").classes("text-sm text-amber-800")
        render_market_links([
            {"label": f"{index['name']} {index['change']}", "url": index["url"]} for index in report["indices"]
        ])
        if not report["issues"]:
            scope = report.get("collectionScope")
            subject = f"{scope} 소식을" if scope else "해당 리포트의 이슈를"
            prefix = "수집 범위가 제한되어 " if report["coverage"] == "partial" else "수집한 기사에서 "
            ui.label(f"{prefix}{subject} 확인하지 못했습니다.").classes("text-slate-700")
        for issue in report["issues"]:
            render_market_issue(issue, framed=True)
