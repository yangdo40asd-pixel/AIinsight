"""
Pipeline Execution Trace Modal (`frontend/components/pipeline_trace_modal.py`).

SRP component that renders:
1. A compact bottom-left floating `(i)` trigger button with a live status dot.
2. An on-demand diagnostic modal showing each turn's code execution flow,
   exact Python module paths, timings, fallback reasons, and failure locations.

Internal diagnostics never appear inside normal chat bubbles; they are shown
only when the user explicitly clicks the `(i)` button.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Callable, Dict, List, Optional

try:
    from nicegui import ui
except ImportError:
    ui = None  # type: ignore[assignment]


_STATUS_STYLES: Dict[str, Dict[str, str]] = {
    "ok": {
        "label": "정상",
        "icon": "check_circle",
        "icon_cls": "text-emerald-600",
        "badge_cls": "bg-emerald-50 text-emerald-700 border-emerald-200",
        "card_cls": "border-slate-200 bg-white",
        "dot_cls": "bg-emerald-500",
    },
    "warning": {
        "label": "주의 · 대체",
        "icon": "warning",
        "icon_cls": "text-amber-500",
        "badge_cls": "bg-amber-50 text-amber-800 border-amber-200",
        "card_cls": "border-amber-300 bg-amber-50/40",
        "dot_cls": "bg-amber-500",
    },
    "error": {
        "label": "오류",
        "icon": "error",
        "icon_cls": "text-rose-600",
        "badge_cls": "bg-rose-50 text-rose-700 border-rose-200",
        "card_cls": "border-rose-300 bg-rose-50/50",
        "dot_cls": "bg-rose-500",
    },
    "skipped": {
        "label": "건너뜀",
        "icon": "skip_next",
        "icon_cls": "text-slate-400",
        "badge_cls": "bg-slate-100 text-slate-600 border-slate-200",
        "card_cls": "border-slate-200 bg-slate-50/70",
        "dot_cls": "bg-slate-400",
    },
    "idle": {
        "label": "대기",
        "icon": "info_outline",
        "icon_cls": "text-slate-400",
        "badge_cls": "bg-slate-100 text-slate-600 border-slate-200",
        "card_cls": "border-slate-200 bg-white",
        "dot_cls": "bg-slate-300",
    },
}


_FAILURE_CATEGORY_STYLES: Dict[str, tuple[str, str]] = {
    "ok": ("정상 완료", "bg-emerald-50 text-emerald-700 border-emerald-200"),
    "valid_empty": ("정상 0건", "bg-slate-100 text-slate-700 border-slate-200"),
    "partial_filing_missing": ("공시 일부 미수신", "bg-amber-50 text-amber-800 border-amber-200"),
    "filing_unavailable": ("공시 미수신", "bg-rose-50 text-rose-700 border-rose-200"),
    "krx_unavailable": ("KRX 조회 실패", "bg-rose-50 text-rose-700 border-rose-200"),
    "news_unavailable": ("뉴스 조회 실패", "bg-rose-50 text-rose-700 border-rose-200"),
    "generation_failed": ("생성 장애", "bg-rose-50 text-rose-700 border-rose-200"),
    "routing_failed": ("의도 해석 실패", "bg-rose-50 text-rose-700 border-rose-200"),
}


def failure_category_visual(category: str) -> Optional[tuple[str, str]]:
    """Return `(label, badge_classes)` for a structured discovery failure category."""
    key = str(category or "").strip()
    return _FAILURE_CATEGORY_STYLES.get(key)


def status_visual(status: str) -> Dict[str, str]:
    """Return consistent visual tokens for a trace status."""
    return _STATUS_STYLES.get(str(status or "idle"), _STATUS_STYLES["idle"])


def extract_traced_turns(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Extract assistant turns that carry an `executionTrace` payload."""
    turns: List[Dict[str, Any]] = []
    turn_number = 0
    for msg in messages or []:
        if msg.get("role") != "assistant":
            continue
        trace = msg.get("executionTrace")
        if not isinstance(trace, dict) or not isinstance(trace.get("steps"), list):
            continue
        turn_number += 1
        turns.append({
            "turnNumber": turn_number,
            "messageId": str(msg.get("id") or f"turn-{turn_number}"),
            "question": str(msg.get("originalQuestion") or msg.get("question") or ""),
            "trace": trace,
        })
    return turns


def latest_trace_status(messages: List[Dict[str, Any]]) -> str:
    """Return overall status of the most recent traced turn, or `idle`."""
    turns = extract_traced_turns(messages)
    if not turns:
        return "idle"
    return str(turns[-1]["trace"].get("overallStatus") or "ok")


def build_trace_export_json(trace: Dict[str, Any]) -> str:
    """Serialize a sanitized turn trace to indented UTF-8 JSON for clipboard copy."""
    fields = ("intent", "responseMode", "overallStatus", "totalMs", "issues", "steps")
    return json.dumps({key: trace[key] for key in fields if key in trace}, ensure_ascii=False, indent=2)


class PipelineTraceModalController:
    """Floating bottom-left `(i)` trigger + on-demand code execution flow inspector."""

    def __init__(self, get_messages: Callable[[], List[Dict[str, Any]]]) -> None:
        self.get_messages = get_messages
        self.selected_index: int = -1
        self.trigger_box: Optional[Any] = None
        self.dialog: Optional[Any] = None
        self.body_box: Optional[Any] = None

        if ui is not None:
            try:
                self.dialog = ui.dialog()
            except RuntimeError:
                self.dialog = None
            if self.dialog is not None:
                with self.dialog, ui.card().classes(
                    "w-[94vw] max-w-3xl h-[84dvh] max-h-[84dvh] p-0 gap-0 flex flex-col flex-nowrap no-wrap bg-slate-50 rounded-2xl overflow-hidden"
                ):
                    with ui.row().classes(
                        "w-full px-5 py-3.5 bg-slate-900 text-white items-center justify-between border-b border-slate-800 shrink-0 no-wrap"
                    ):
                        with ui.row().classes("items-center gap-2.5 no-wrap"):
                            ui.icon("account_tree", size="20px").classes("text-teal-400")
                            ui.label("실행 흐름 · 오류 진단").classes("text-sm sm:text-base font-bold")
                        ui.button("닫기", icon="close", on_click=self.dialog.close).props(
                            "flat dense no-caps color=white"
                        )
                    self.body_box = ui.column().classes(
                        "w-full flex-1 min-h-0 flex-nowrap overflow-y-auto overflow-x-hidden p-4 sm:p-5 gap-3 bg-slate-50"
                    )

    def render_floating_trigger(self) -> None:
        """Render the bottom-left `(i)` button inside the relative chat column."""
        if ui is None:
            return
        self.trigger_box = ui.element("div").classes("absolute left-4 bottom-20 z-30")
        self.refresh_trigger()

    def refresh_trigger(self) -> None:
        """Update the `(i)` button indicator dot to reflect the latest turn's health."""
        if ui is None or self.trigger_box is None:
            return
        status = latest_trace_status(self.get_messages())
        visual = status_visual(status)
        self.trigger_box.clear()
        with self.trigger_box:
            with ui.element("div").classes("relative inline-flex"):
                btn = ui.button(
                    icon="info_outline",
                    on_click=self.open_modal,
                ).props('flat round aria-label="실행 흐름과 오류 진단"').classes(
                    "w-10 h-10 rounded-full bg-white/95 border border-slate-300 shadow-md "
                    "text-slate-600 hover:text-[#008e96] hover:border-[#008e96] hover:bg-teal-50/70 transition-all"
                )
                with btn:
                    ui.tooltip(f"실행 흐름 · 오류 진단 보기 ({visual['label']})")
                if status != "idle":
                    ui.element("span").classes(
                        f"pointer-events-none absolute -top-0.5 -right-0.5 w-3 h-3 rounded-full "
                        f"border-2 border-white {visual['dot_cls']}"
                    )

    def open_modal(self) -> None:
        if ui is None or self.dialog is None:
            return
        turns = extract_traced_turns(self.get_messages())
        self.selected_index = len(turns) - 1 if turns else -1
        self._render_body(turns)
        self.dialog.open()

    def _select_turn(self, index: int) -> None:
        turns = extract_traced_turns(self.get_messages())
        if 0 <= index < len(turns):
            self.selected_index = index
        self._render_body(turns)

    async def _copy_trace_json(self, trace: Dict[str, Any]) -> None:
        if ui is None:
            return
        payload = json.dumps(build_trace_export_json(trace))
        try:
            copied = await ui.run_javascript(
                f"navigator.clipboard ? navigator.clipboard.writeText({payload}).then(() => true, () => false) : false",
                timeout=3,
            )
        except TimeoutError:
            copied = False
        if copied:
            ui.notify("실행 흐름 진단 JSON을 복사했어요.", type="positive")
        else:
            ui.notify("브라우저에서 클립보드 복사가 허용되지 않았어요.", type="warning")

    def _render_body(self, turns: List[Dict[str, Any]]) -> None:
        if ui is None or self.body_box is None:
            return
        self.body_box.clear()
        try:
            self._render_body_content(turns)
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            logging.getLogger(__name__).warning("Unable to render execution trace: %s", type(exc).__name__)
            self.body_box.clear()
            with self.body_box:
                ui.label("실행 흐름을 표시하지 못했어요. 다른 질문의 진단을 다시 열어 보세요.").classes(
                    "w-full p-4 rounded-xl bg-rose-50 border border-rose-200 text-sm text-rose-800"
                )

    def _render_body_content(self, turns: List[Dict[str, Any]]) -> None:
        with self.body_box:
            if not turns:
                with ui.column().classes(
                    "w-full items-center justify-center py-12 px-4 gap-2 text-center bg-white rounded-xl border border-slate-200"
                ):
                    ui.icon("info_outline", size="32px").classes("text-slate-300")
                    ui.label("아직 실행된 질문 흐름이 없어요.").classes("text-sm font-bold text-slate-700")
                    ui.label(
                        "질문을 보내면 경로 라우팅 → KRX · 뉴스 · 공시(DART) · LLM 호출 순서와 오류 지점을 여기서 바로 확인할 수 있어요."
                    ).classes("text-xs text-slate-500 max-w-md")
                return

            if not (0 <= self.selected_index < len(turns)):
                self.selected_index = len(turns) - 1
            active_turn = turns[self.selected_index]
            trace = active_turn["trace"]
            overall_status = str(trace.get("overallStatus") or "ok")
            overall_visual = status_visual(overall_status)

            # Turn selector bar
            if len(turns) > 1:
                with ui.row().classes("w-full items-center gap-1.5 flex-wrap"):
                    for idx, turn in enumerate(turns):
                        t_status = str(turn["trace"].get("overallStatus") or "ok")
                        t_vis = status_visual(t_status)
                        short_q = turn["question"][:18] + ("…" if len(turn["question"]) > 18 else "")
                        is_active = idx == self.selected_index
                        cls = (
                            "px-3 py-1 rounded-lg text-xs font-bold bg-[#008e96] text-white"
                            if is_active
                            else "px-3 py-1 rounded-lg text-xs font-medium bg-white text-slate-700 border border-slate-200 hover:bg-slate-100"
                        )
                        with ui.button(
                            f"턴 {turn['turnNumber']} · {short_q or '질문'}",
                            on_click=lambda _, i=idx: self._select_turn(i),
                        ).props("flat dense no-caps").classes(cls):
                            if not is_active:
                                ui.element("span").classes(f"w-2 h-2 rounded-full ml-1.5 {t_vis['dot_cls']}")

            # Summary header card
            with ui.column().classes("w-full p-4 rounded-xl bg-white border border-slate-200 gap-2"):
                with ui.row().classes("w-full items-center justify-between flex-wrap gap-2"):
                    with ui.row().classes("items-center gap-2 flex-wrap"):
                        ui.label(overall_visual["label"]).classes(
                            f"text-[11px] font-bold px-2.5 py-0.5 rounded-md border {overall_visual['badge_cls']}"
                        )
                        ui.label(f"총 {trace.get('totalMs', 0)} ms").classes(
                            "text-[11px] font-mono font-semibold text-slate-500"
                        )
                        if trace.get("intent"):
                            ui.label(f"intent: {trace['intent']}").classes(
                                "text-[11px] font-mono px-2 py-0.5 rounded bg-slate-100 text-slate-700"
                            )
                        if trace.get("responseMode"):
                            ui.label(f"mode: {trace['responseMode']}").classes(
                                "text-[11px] font-mono px-2 py-0.5 rounded bg-slate-100 text-slate-700"
                            )
                    ui.button(
                        "진단 JSON 복사",
                        icon="content_copy",
                        on_click=lambda _, tr=trace: self._copy_trace_json(tr),
                    ).props("outline dense no-caps").classes(
                        "text-xs font-semibold text-slate-700 border-slate-300 hover:bg-slate-100 px-2.5 py-1 rounded-lg"
                    )

                if active_turn["question"]:
                    ui.label(f"입력 질문: {active_turn['question']}").classes("text-xs font-bold text-slate-800")

            # Highlighted issue list
            issues = trace.get("issues") or []
            if issues:
                is_err = overall_status == "error"
                box_cls = (
                    "w-full p-3.5 rounded-xl bg-rose-50 border border-rose-200 gap-1"
                    if is_err
                    else "w-full p-3.5 rounded-xl bg-amber-50 border border-amber-200 gap-1"
                )
                title_cls = "text-xs font-bold text-rose-800" if is_err else "text-xs font-bold text-amber-800"
                item_cls = "text-xs text-rose-700 font-medium" if is_err else "text-xs text-amber-800 font-medium"
                with ui.column().classes(box_cls):
                    ui.label(f"감지된 이슈 ({len(issues)}건)").classes(title_cls)
                    for issue in issues:
                        ui.label(f"• {issue}").classes(item_cls)

            # Vertical code-flow pipeline diagram
            steps = trace.get("steps") or []
            ui.label(f"코드 실행 흐름 ({len(steps)}단계)").classes("text-xs font-bold text-slate-500 mt-1")
            with ui.column().classes("w-full gap-0"):
                for idx, step in enumerate(steps):
                    s_status = str(step.get("status") or "ok")
                    s_vis = status_visual(s_status)
                    with ui.column().classes(f"w-full p-3.5 rounded-xl border gap-1.5 {s_vis['card_cls']}"):
                        with ui.row().classes("w-full items-center justify-between gap-2 flex-wrap"):
                            with ui.row().classes("items-center gap-2"):
                                ui.icon(s_vis["icon"], size="18px").classes(s_vis["icon_cls"])
                                ui.label(f"{idx + 1}. {step.get('title') or step.get('stage')}").classes(
                                    "text-xs sm:text-[13px] font-bold text-slate-900"
                                )
                            with ui.row().classes("items-center gap-1.5"):
                                ui.label(s_vis["label"]).classes(
                                    f"text-[10px] font-bold px-2 py-0.5 rounded border {s_vis['badge_cls']}"
                                )
                                if step.get("durationMs") is not None:
                                    ui.label(f"{step['durationMs']} ms").classes(
                                        "text-[11px] font-mono text-slate-500"
                                    )

                        if step.get("module"):
                            ui.label(str(step["module"])).classes(
                                "text-[11px] font-mono text-slate-500 bg-slate-100/90 px-2 py-0.5 rounded self-start break-all"
                            )

                        if step.get("summary"):
                            ui.label(str(step["summary"])).classes("text-xs text-slate-800 leading-relaxed")

                        if step.get("error"):
                            ui.label(f"오류/사유: {step['error']}").classes(
                                "w-full text-[11px] font-mono text-rose-700 bg-rose-100/70 border border-rose-200 px-2.5 py-1.5 rounded-lg break-all"
                            )

                        detail = step.get("detail")
                        if isinstance(detail, dict) and detail:
                            fc_vis = failure_category_visual(str(detail.get("failureCategory") or ""))
                            if fc_vis:
                                fc_label, fc_cls = fc_vis
                                ui.label(f"판정 분류: {fc_label}").classes(
                                    f"text-[11px] font-bold px-2 py-0.5 rounded border self-start {fc_cls}"
                                )
                            domain_audit = detail.get("domainAudit")
                            if isinstance(domain_audit, list) and domain_audit:
                                with ui.column().classes(
                                    "w-full p-2.5 rounded-lg bg-slate-50 border border-slate-200 gap-1"
                                ):
                                    ui.label("도메인별 후보·공시 배분 요약").classes(
                                        "text-[11px] font-bold text-slate-700"
                                    )
                                    for d_row in domain_audit:
                                        if not isinstance(d_row, dict):
                                            continue
                                        d_topic = str(d_row.get("topic") or "-")
                                        sel = d_row.get("selected") or []
                                        sel_txt = ", ".join(sel) if sel else "선별 0곳"
                                        ui.label(
                                            f"• {d_topic}: KRX {d_row.get('krxMatched', 0)} · 시드 {d_row.get('seedVerified', 0)} · "
                                            f"공시 {d_row.get('dartRead', 0)}/{d_row.get('dartRequested', 0)} · "
                                            f"근거 {d_row.get('evidenceReady', 0)} → {sel_txt}"
                                        ).classes("text-[11px] text-slate-700 leading-snug break-words")
                            with ui.expansion("상세 데이터 보기").props("dense").classes(
                                "w-full text-[11px] text-slate-600 bg-slate-50/80 rounded-lg border border-slate-200/80"
                            ):
                                ui.label(json.dumps(detail, ensure_ascii=False, indent=2)).classes(
                                    "w-full whitespace-pre-wrap break-all rounded-lg bg-slate-900 p-3 "
                                    "font-mono text-[11px] text-slate-100"
                                )

                    if idx < len(steps) - 1:
                        with ui.row().classes("w-full justify-center py-1"):
                            ui.icon("arrow_downward", size="16px").classes("text-slate-300")
