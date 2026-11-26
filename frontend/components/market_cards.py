"""Shared source links and issue cards for chat answers and saved reports."""
try:
    from nicegui import ui
except ImportError:
    ui = None  # type: ignore[assignment]

from backend.services.market.semiconductor_issues import COMPANY_RELATION_LABELS


def render_market_links(sources: list[dict]) -> None:
    if not sources:
        return
    with ui.row().classes("w-full flex-wrap gap-2 mt-1"):
        for source in sources:
            label = f"{source['label']} · {source['date']}" if source.get("date") else source["label"]
            ui.link(label, source["url"], new_tab=True).classes(
                "text-xs font-medium rounded-full border border-slate-200 px-2.5 py-1 "
                "text-slate-600 no-underline hover:text-teal-800 hover:bg-teal-50"
            )


def render_market_issue(issue: dict, *, framed: bool = False) -> None:
    frame = "border rounded-xl p-3.5 sm:p-4 bg-slate-50/50" if framed else "border-t pt-4"
    with ui.element("section").classes(f"w-full border-slate-200 flex flex-col gap-2 {frame}"):
        ui.label(issue["region"]).classes("text-xs font-bold text-teal-800")
        ui.label(issue["title"]).classes("text-base sm:text-lg font-bold text-slate-900 break-keep")
        if issue["metrics"]:
            ui.label(issue["metrics"]).classes("text-sm font-medium text-slate-700 whitespace-pre-line tabular-nums")
        if issue["analysis"]:
            ui.label(issue["analysis"]).classes("answer-body text-slate-700 break-keep")
        render_market_links(issue["sources"])
        if assessments := issue.get("companyAssessments"):
            with ui.expansion("기업별 연결 근거", icon="fact_check").props("dense").classes("w-full"):
                with ui.column().classes("w-full gap-2 py-2"):
                    for company in assessments:
                        relation = COMPANY_RELATION_LABELS[company["status"]]
                        with ui.column().classes("w-full gap-1 border-l-2 border-slate-200 pl-3"):
                            ui.label(f"{relation} · {company['name']} ({company['ticker']})").classes("text-sm font-semibold text-slate-900")
                            ui.label(company["reason"]).classes("answer-body text-slate-700 break-keep")
                            render_market_links(company["sources"])
