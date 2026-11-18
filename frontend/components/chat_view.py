"""
Main Conversational View Component (`frontend/components/chat_view.py`).
Implements the 5-Stage User Flow with Real-Data-First UX:
1. Landing Hero + Quick-Start Theme Chips + Real KRX Stock Direct Buttons
2. Free-form Question Input & Context Pill Bar
3. Async Orchestration & Live Naver Finance / DART / KRX Data Fetch
4. Self-Contained Chat Answer + Role-First Theme Cards + Inline KPI Cards + Comparison Table + Distinct Source Badges
5. Follow-up Suggestion Chips for Multi-turn Loop
"""
from __future__ import annotations
from typing import Any, Callable, Dict, List, Optional
import logging
try:
    from nicegui import ui
except ImportError:
    ui = None  # type: ignore[assignment]
from backend.adapters.catalog import THEMES, COMPANIES_LIST as COMPANIES
from backend.services.answer_presentation import build_comparison_table_view, partition_turn_sources
from backend.services.attachment_service import (
    ATTACHMENT_GROQ_NOTICE,
    MAX_ATTACHMENT_BYTES,
    MAX_ATTACHMENT_COUNT,
    truncation_chip_suffix,
    validate_and_decode_attachment,
)
from backend.services.orchestrator import process_chat_message
from backend.services.market_brief import MARKET_INTENTS, WORLD_BRIEF_PROMPT
from db.repositories import conversation_repo
from uuid import uuid4


def direct_file_input_click_js(uploader_id: object) -> str:
    """Open the uploader's file input in the same browser click, without a server round-trip."""
    if isinstance(uploader_id, int) and not isinstance(uploader_id, bool):
        ref = str(uploader_id)
    else:
        ref = "null"
    return (
        "() => {"
        f" const root = getHtmlElement({ref});"
        " const input = root && root.querySelector('input[type=\"file\"]');"
        " if (input) input.click();"
        " }"
    )


ANSWER_SECTION_TITLES = {
    "financials": "실적 흐름",
    "news": "최근 주요 소식",
    "valuation": "지표 해석",
    "context": "함께 볼 점",
}


def _display_answer_sections(msg: Dict[str, Any]) -> List[Dict[str, str]]:
    """Accept the explicit response contract; older/malformed results keep content.

    The UI does not infer roles from prose. Reject a malformed contract as a
    whole rather than silently hiding the part of an answer it cannot display.
    """
    raw_sections = msg.get("answerSections")
    if not isinstance(raw_sections, list) or not raw_sections:
        return []
    sections = []
    seen_text = set()
    for raw in raw_sections:
        if (not isinstance(raw, dict)
                or raw.get("role") not in {"conclusion", *ANSWER_SECTION_TITLES}
                or not isinstance(raw.get("text"), str)
                or not raw["text"].strip()):
            return []
        text = raw["text"].strip()
        if text in seen_text:
            continue
        seen_text.add(text)
        sections.append({
            "role": raw["role"],
            "title": str(raw.get("title") or ANSWER_SECTION_TITLES.get(raw["role"], "")),
            "text": text,
        })
    return sorted(sections, key=lambda section: section["role"] != "conclusion")


def _reading_blocks(msg: Dict[str, Any]) -> list[dict[str, Any]]:
    """Reject incomplete display contracts so no legacy content disappears."""
    blocks = msg.get('readingBlocks')
    if not isinstance(blocks, list) or not blocks:
        return []
    for block in blocks:
        if not isinstance(block, dict):
            return []
        if block.get('kind') in {'lead', 'paragraph'}:
            if not isinstance(block.get('text'), str) or not block['text'].strip():
                return []
        elif block.get('kind') in {'list', 'comparison'}:
            items = block.get('items')
            if not isinstance(items, list) or not items or not all(isinstance(x, str) and x.strip() for x in items):
                return []
        else:
            return []
    return blocks


class ChatViewController:
    def __init__(
        self,
        on_open_canvas: Callable[[Dict[str, Any], Optional[str]], None],
        on_open_source: Callable[[Dict[str, Any]], None],
        is_canvas_visible: Optional[Callable[[], bool]] = None,
        *,
        session_id: Optional[str] = None,
        on_close_canvas: Optional[Callable[[], None]] = None,
        on_close_history: Optional[Callable[[], None]] = None,
    ) -> None:
        self.on_open_canvas = on_open_canvas
        self.on_open_source = on_open_source
        self.is_canvas_visible = is_canvas_visible
        self.on_close_canvas = on_close_canvas
        self.on_close_history = on_close_history
        self.session_id: str = (session_id or f"sess-{uuid4().hex[:12]}").strip()
        self.conversation_id: Optional[str] = None
        self.context: Dict[str, Any] = {"companyIds": [], "intent": "explore"}
        self.messages: List[Dict[str, Any]] = []
        self.results_by_id: Dict[str, Dict[str, Any]] = {}
        self.pending_attachments: List[Dict[str, Any]] = []
        self.attachment_notice: str = ""
        self._landing_draft: str = ""
        self.is_uploading: bool = False
        self.is_loading: bool = False
        self._conversation_generation = 0

        self.context_bar: Optional[ui.row] = None
        self.stream_box: Optional[ui.column] = None
        self.input_field: Optional[ui.input] = None
        self.bottom_input_bar: Optional[Any] = None
        self.bottom_attachment_bar: Optional[Any] = None
        self.landing_input_field: Optional[ui.input] = None
        self.file_uploader: Optional[Any] = None

    def reset_chat(self) -> None:
        self._conversation_generation += 1
        self.conversation_id = None
        self.context = {"companyIds": [], "intent": "explore"}
        self.messages.clear()
        self.results_by_id.clear()
        self.pending_attachments.clear()
        self.attachment_notice = ""
        self.is_uploading = False
        self.is_loading = False
        if self.input_field:
            self.input_field.value = ""
        if self.landing_input_field:
            self.landing_input_field.value = ""
        if self.on_close_canvas:
            self.on_close_canvas()
        if self.on_close_history:
            self.on_close_history()
        self.render_context_bar()
        self.render_bottom_attachment_bar()
        self.render_stream()

    def restore_conversation(self, conv_id: str) -> bool:
        if self.is_loading:
            self.attachment_notice = "이전 질문의 답변을 생성하고 있습니다. 완료된 후 대화를 전환해 주세요."
            self.render_bottom_attachment_bar()
            self.render_stream()
            return False
        restored = conversation_repo.restore_conversation_for_session(conv_id, self.session_id)
        if not restored:
            return False
        self._conversation_generation += 1
        self.conversation_id = restored["id"]
        self.context = restored["context"]
        self.messages = list(restored["messages"])
        self.results_by_id = dict(restored.get("resultsById") or {})
        self.pending_attachments.clear()
        self.attachment_notice = ""
        self.is_uploading = False
        self.is_loading = False
        if self.input_field:
            self.input_field.value = ""
        if self.landing_input_field:
            self.landing_input_field.value = ""
        if self.on_close_canvas:
            self.on_close_canvas()
        if self.on_close_history:
            self.on_close_history()
        self.render_context_bar()
        self.render_bottom_attachment_bar()
        self.render_stream()
        return True

    def add_uploaded_attachment(self, filename: str, raw_bytes: bytes) -> Dict[str, Any]:
        current_chars = sum(int(a.get("charCount") or 0) for a in self.pending_attachments)
        res = validate_and_decode_attachment(
            filename=filename,
            raw_bytes=raw_bytes,
            current_count=len(self.pending_attachments),
            current_total_chars=current_chars,
        )
        if not res.get("ok"):
            self.attachment_notice = str(res.get("error") or "첨부 파일을 추가할 수 없습니다.")
            self.render_bottom_attachment_bar()
            self.render_stream()
            return res
        att = res["attachment"]
        self.pending_attachments.append(att)
        self.attachment_notice = str(att.get("scopeNotice") or "")
        self.render_bottom_attachment_bar()
        self.render_stream()
        return res

    def remove_pending_attachment(self, index: int) -> None:
        if 0 <= index < len(self.pending_attachments):
            self.pending_attachments.pop(index)
        if not self.pending_attachments:
            self.attachment_notice = ""
        self.render_bottom_attachment_bar()
        self.render_stream()

    def clear_pending_attachments(self) -> None:
        self.pending_attachments.clear()
        self.attachment_notice = ""
        self.is_uploading = False
        self.render_bottom_attachment_bar()
        self.render_stream()

    def note_upload_rejected(self) -> None:
        kb = MAX_ATTACHMENT_BYTES // 1024
        self.attachment_notice = (
            f"파일은 한 번에 최대 {MAX_ATTACHMENT_COUNT}개, 각 {kb}KB까지만 업로드됩니다. "
            "한도를 넘는 파일은 전송 전에 제외되었습니다."
        )
        self.render_bottom_attachment_bar()
        self.render_stream()

    def trigger_file_picker(self) -> None:
        """Programmatic opener. Buttons should use `direct_file_input_click_js` in the click itself."""
        uploader = self.file_uploader
        if uploader is None:
            return
        script = direct_file_input_click_js(getattr(uploader, "id", None))
        client = getattr(uploader, "client", None)
        runner = getattr(client, "run_javascript", None)
        if callable(runner):
            runner(script)

    def _bind_direct_file_picker(self, button: Any) -> Any:
        uploader = self.file_uploader
        uploader_id = getattr(uploader, "id", None) if uploader is not None else None
        if uploader_id is None or not hasattr(button, "on"):
            return button
        button.on("click", js_handler=direct_file_input_click_js(uploader_id))
        return button

    def _capture_landing_draft(self) -> None:
        field = self.landing_input_field
        if field is None:
            return
        self._landing_draft = str(getattr(field, "value", "") or "")

    def bind_containers(
        self,
        context_bar: ui.row,
        stream_box: ui.column,
        input_field: ui.input,
        bottom_input_bar: Optional[Any] = None,
        bottom_attachment_bar: Optional[Any] = None,
        file_uploader: Optional[Any] = None,
    ) -> None:
        self.context_bar = context_bar
        self.stream_box = stream_box
        self.input_field = input_field
        self.bottom_input_bar = bottom_input_bar
        self.bottom_attachment_bar = bottom_attachment_bar
        self.file_uploader = file_uploader
        self.render_context_bar()
        self.render_bottom_attachment_bar()
        self.render_stream()

    def render_bottom_attachment_bar(self) -> None:
        if self.bottom_attachment_bar is None or ui is None:
            return
        self.bottom_attachment_bar.clear()
        if not self.pending_attachments and not self.attachment_notice:
            self.bottom_attachment_bar.set_visibility(False)
            return
        self.bottom_attachment_bar.set_visibility(True)
        with self.bottom_attachment_bar:
            self._render_attachment_chips_block()

    def _render_attachment_chips_block(self) -> None:
        if ui is None:
            return
        if not self.pending_attachments and not self.attachment_notice:
            return
        with ui.column().classes("w-full gap-1.5 pt-1 text-left"):
            if self.pending_attachments:
                with ui.row().classes("w-full items-center gap-1.5 flex-wrap"):
                    for idx, att in enumerate(self.pending_attachments):
                        kb_str = f"{max(1, round(int(att.get('sizeBytes', 0)) / 1024))}KB"
                        trunc_tag = truncation_chip_suffix(att)
                        with ui.row().classes(
                            "items-center gap-1.5 px-2.5 py-1 rounded-lg bg-teal-50 border border-teal-200 text-xs text-slate-700"
                        ):
                            ui.icon("description", size="14px").classes("text-[#008e96]")
                            ui.label(f"{att.get('filename', '문서')} ({kb_str}{trunc_tag})").classes(
                                "text-[11px] font-semibold text-slate-800"
                            )
                            ui.button(
                                icon="close",
                                on_click=lambda _, i=idx: self.remove_pending_attachment(i),
                            ).props("flat round dense size=xs").classes("text-slate-400 hover:text-slate-700")
                ui.label(ATTACHMENT_GROQ_NOTICE).classes("text-[11px] text-slate-500")
            if self.attachment_notice:
                ui.label(self.attachment_notice).classes("text-[11px] font-medium text-[#008e96]")

    async def send_prompt(self, text: Optional[str] = None) -> None:
        if self.is_loading or self.is_uploading:
            return
        prompt = (text if text is not None else (self.input_field.value if self.input_field else "")).strip()
        if not prompt and self.pending_attachments:
            prompt = "첨부한 문서를 요약해줘"
        if not prompt:
            return
        if self.input_field and text is None:
            self.input_field.value = ""
        if self.landing_input_field:
            self.landing_input_field.value = ""

        turn_attachments_payload = [
            {
                "filename": a["filename"],
                "contentBytes": a["text"].encode("utf-8"),
            }
            for a in self.pending_attachments
        ]
        user_attachment_meta = [
            {
                "filename": a["filename"],
                "sizeBytes": a["sizeBytes"],
                "truncated": bool(a.get("truncated")),
                "scopeNotice": a.get("scopeNotice", ""),
            }
            for a in self.pending_attachments
        ]
        self.pending_attachments.clear()
        self.attachment_notice = ""
        self.render_bottom_attachment_bar()

        self.is_loading = True
        generation = self._conversation_generation
        user_msg_entry: Dict[str, Any] = {
            "role": "user",
            "content": prompt,
        }
        if user_attachment_meta:
            user_msg_entry["attachments"] = user_attachment_meta
        self.messages.append(user_msg_entry)
        self.render_stream()
        self._scroll_to_latest()

        try:
            resp = await process_chat_message(
                message=prompt,
                conversation_id=self.conversation_id,
                client_context=self.context,
                session_id=self.session_id,
                attachments=turn_attachments_payload if turn_attachments_payload else None,
            )
            if generation != self._conversation_generation:
                return
            if resp.get("error"):
                self.messages.append({
                    "role": "assistant",
                    "content": str(resp["error"]),
                    "intent": "general",
                })
                self.render_stream()
                return
            self.conversation_id = resp["conversationId"]
            self.context = resp["context"]
            ai_msg = resp["message"]
            result_obj = resp.get("result")
            if result_obj and result_obj.get("resultId"):
                self.results_by_id[result_obj["resultId"]] = result_obj

            self.messages.append(ai_msg)
            self.render_context_bar()
            self.render_stream()

            # Open canvas automatically ONLY if explicitly requested ("차트", "캔버스") or if canvas is already open
            canvas_already_open = bool(self.is_canvas_visible and self.is_canvas_visible())
            if (result_obj and ai_msg.get("intent") not in MARKET_INTENTS
                    and (ai_msg.get("openCanvasByDefault") or canvas_already_open)):
                self.on_open_canvas(result_obj, ai_msg.get("preferredCanvasTab"))
        except Exception:
            logging.getLogger(__name__).exception("Chat request failed")
            if generation == self._conversation_generation:
                self.messages.append({"role": "assistant", "content": "자료를 처리하는 중 문제가 발생했습니다. 입력한 질문은 대화에 남아 있으니 잠시 후 다시 시도해 주세요.", "intent": "error"})
        finally:
            if generation == self._conversation_generation:
                self.is_loading = False
                self.render_stream()
                self._scroll_to_latest()

    def _scroll_to_latest(self) -> None:
        """Move only the chat container after sending or completing a turn.

        NiceGUI's documented client.run_javascript/getHtmlElement API targets
        the bound column. A frame lets its rebuilt children finish layout.
        Generic re-renders and source/canvas actions never request this move.
        """
        if not self.stream_box:
            return
        latest = self.messages[-1] if self.messages else {}
        latest_is_brief = bool(latest.get("marketBrief") or latest.get("marketSummary", {}).get("issues"))
        self.stream_box.client.run_javascript(
            "requestAnimationFrame(() => {"
            f"const stream = getHtmlElement({self.stream_box.id});"
            "if (!stream) return;"
            + (
                "const briefs = stream.querySelectorAll('.market-brief-card');"
                "const card = briefs[briefs.length - 1];"
                "if (card) {"
                "stream.scrollTop += card.getBoundingClientRect().top - stream.getBoundingClientRect().top - 8;"
                "return;"
                "}"
                if latest_is_brief else ""
            )
            + "stream.scrollTop = stream.scrollHeight;"
            "});"
        )

    def render_context_bar(self) -> None:
        if not self.context_bar:
            return
        self.context_bar.clear()
        theme_id = self.context.get("themeId")
        comp_ids = self.context.get("companyIds") or []
        if not theme_id and not comp_ids:
            self.context_bar.set_visibility(False)
            return

        self.context_bar.set_visibility(True)
        theme_name = next((t["name"] for t in THEMES if t["id"] == theme_id), "개별 상장종목")
        comp_names = [
            c["name"] for c in COMPANIES if c["id"] in comp_ids and not c.get("isVirtual")
        ][:3]

        with self.context_bar:
            ui.icon("bookmark", size="15px").classes("text-[#008e96]")
            ui.label(f"현재 분석 문맥: {theme_name}").classes("text-xs font-bold text-slate-700")
            if comp_names:
                ui.label(f"· 관심 상장사: {', '.join(comp_names)}").classes("text-xs text-slate-500")
            ui.label("조회 자료의 출처 확인").classes(
                "ml-auto text-[11px] font-bold px-2 py-0.5 rounded bg-emerald-50 text-emerald-700 border border-emerald-200"
            )

    def render_stream(self) -> None:
        self._capture_landing_draft()
        if not self.stream_box:
            return
        self.stream_box.clear()

        with self.stream_box:
            if not self.messages:
                if self.bottom_input_bar is not None:
                    self.bottom_input_bar.set_visibility(False)
                self._render_landing_hero()
                return

            if self.bottom_input_bar is not None:
                self.bottom_input_bar.set_visibility(True)

            for msg in self.messages:
                if msg.get("role") == "user":
                    with ui.row().classes("w-full justify-end my-2"):
                        with ui.card().classes(
                            "max-w-xl bg-[#008e96] text-white px-4 py-3 rounded-2xl rounded-tr-sm shadow-sm gap-1.5"
                        ):
                            ui.label(msg.get("content", "")).classes("text-sm font-medium leading-relaxed")
                            for att in msg.get("attachments") or []:
                                ui.label(f"첨부 문서: {att.get('filename', '문서')}").classes(
                                    "text-[11px] text-teal-100 font-normal"
                                )
                else:
                    self._render_assistant_card(msg)

            if self.is_loading:
                with ui.row().classes("items-center gap-2.5 p-4 rounded-2xl bg-white border border-slate-200 my-2"):
                    ui.spinner(size="sm", color="teal")
                    ui.label("질문에 필요한 시세·재무·뉴스 자료를 확인하고 있습니다...").classes(
                        "text-xs font-medium text-slate-600"
                    )

    def _render_landing_hero(self) -> None:
        quick_queries = [
            "요즘 주목받는 AI 반도체 대표주 알려줘",
            "HD현대일렉트릭 요즘 투자 매력도 어때?",
            "삼성전자와 SK하이닉스 실적을 비교해줘",
            "주식할 때 보는 PER·PBR이 뭐야?",
        ]
        with ui.column().classes("w-full max-w-2xl mx-auto pt-12 sm:pt-20 pb-10 px-4 items-center text-center gap-0"):
            ui.icon("auto_awesome", size="34px").classes("text-[#14b8a6] mb-3")
            ui.label("주식 정보, 궁금한 것부터 물어보세요").classes(
                "text-2xl sm:text-[32px] font-extrabold text-slate-900 tracking-tight leading-tight mb-2.5"
            )
            ui.label(
                "테마 탐색부터 기업 분석과 금융 용어까지, 질문에 맞춰 설명합니다."
            ).classes("text-sm sm:text-[15px] text-slate-500 font-medium mb-8")

            # Central Rounded Teal Input Card (Matches Landing UI Design)
            with ui.column().classes(
                "w-full rounded-[22px] bg-white border-[1.5px] border-[#2dd4bf] focus-within:border-[#008e96] px-5 pt-3.5 pb-3 shadow-sm gap-2"
            ):
                hero_input = (
                    ui.input(placeholder="예: 반도체 관련 기업들은 어떤 차이가 있어?")
                    .props("borderless")
                    .classes("w-full text-sm sm:text-[15px] text-slate-800")
                )
                self.landing_input_field = hero_input
                if self._landing_draft:
                    hero_input.value = self._landing_draft
                hero_input.on("keydown.enter", lambda: self.send_prompt(hero_input.value))
                self._render_attachment_chips_block()
                with ui.row().classes("w-full items-center justify-between pt-1"):
                    self._bind_direct_file_picker(
                        ui.button(icon="add").props("flat round dense").classes(
                            "w-8 h-8 rounded-full border border-slate-200 text-slate-500 hover:text-[#008e96] hover:bg-teal-50"
                        )
                    )
                    ui.button(
                        icon="send",
                        on_click=lambda: self.send_prompt(hero_input.value),
                    ).props("unelevated round dense").classes(
                        "w-8 h-8 rounded-full bg-[#008e96] hover:bg-[#00747b] text-white shadow-sm"
                    )

            with ui.row().classes("w-full justify-end mt-1.5 mb-7 px-1"):
                ui.label("Enter 전송 · Shift+Enter 줄바꿈").classes("text-[11px] text-slate-400")

            # Section Header & 2x2 Quick-Start Question Grid (Recommendation Set A)
            with ui.row().classes("w-full items-baseline gap-2 mb-3 px-0.5"):
                ui.label("이렇게 물어보세요").classes("text-xs sm:text-[13px] font-extrabold text-slate-800")
                ui.label("예시 질문을 누르면 바로 대화가 시작됩니다").classes("text-[11px] sm:text-xs text-slate-400")

            with ui.element("div").classes("w-full grid grid-cols-1 sm:grid-cols-2 gap-3"):
                for q in quick_queries:
                    with ui.card().classes(
                        "w-full px-5 py-4 rounded-2xl bg-white border border-slate-200/90 hover:border-[#008e96] hover:bg-teal-50/30 cursor-pointer shadow-none text-left transition-all"
                    ).on("click", lambda _, prompt=q: self.send_prompt(prompt)):
                        ui.label(q).classes("text-xs sm:text-[13.5px] font-semibold text-slate-700")

    def _render_assistant_card(self, msg: Dict[str, Any]) -> None:
        intent = msg.get("intent", "analyze")
        result_id = msg.get("resultId", "")
        saved_result = self.results_by_id.get(result_id, {})
        market_summary = msg.get("marketSummary") or saved_result.get("marketSummary")
        if market_summary:
            self._render_market_summary(market_summary)
            return
        market_brief = msg.get("marketBrief") or saved_result.get("marketBrief")
        if market_brief:
            self._render_market_brief(market_brief)
            return
        canvas_available = bool(msg.get("canvasAvailable") and result_id)
        result_obj = self.results_by_id.get(result_id, msg) if canvas_available else None
        companies = msg.get("companies") or []
        comparison = msg.get("comparison")
        sources = msg.get("sources") or []
        suggestions = msg.get("suggestions") or []
        live_quotes = msg.get("liveQuotes") or {}
        fin_summary = msg.get("financialSummary")
        answer_sections = _display_answer_sections(msg)
        reading_blocks = _reading_blocks(msg)
        has_section_financial_details = any(
            section["role"] in {"financials", "valuation"}
            and any(character.isdigit() for character in section["text"])
            for section in answer_sections
        )

        intent_badge_map = {
            "general": ("금융 어시스턴트", "bg-teal-50 text-[#008e96] border-teal-200"),
            "concept": ("용어 해설", "bg-sky-50 text-sky-700 border-sky-200"),
            "broad_theme": ("사업 분야별 테마 소개", "bg-emerald-50 text-emerald-700 border-emerald-200"),
            "explore": ("테마 대표 상장주 탐색", "bg-emerald-50 text-emerald-700 border-emerald-200"),
            "analyze": ("기업 실적 · 주요 소식", "bg-teal-50 text-[#008e96] border-teal-200"),
            "compare": ("기업 실적 비교", "bg-indigo-50 text-indigo-700 border-indigo-200"),
            "evaluate": ("종합 투자 매력도 평가", "bg-amber-50 text-amber-800 border-amber-200"),
            "summary": ("핵심 요약", "bg-purple-50 text-purple-700 border-purple-200"),
            "clarify": ("분석 대상 기업 확인", "bg-slate-100 text-slate-700 border-slate-300"),
        }
        b_label, b_cls = intent_badge_map.get(intent, ("AI 금융 분석", "bg-slate-100 text-slate-700"))
        if msg.get('responseMode') == 'company_roles':
            b_label = '기업별 사업 역할'

        with ui.card().classes(
            "w-full p-4 sm:p-5 rounded-2xl bg-white border border-slate-200 shadow-none my-2 flex flex-col gap-4"
        ):
            # Card Header: Intent Badge + Live Status Badge + Open Canvas Button
            with ui.row().classes("w-full items-center justify-between flex-wrap gap-2"):
                with ui.row().classes("items-center gap-2"):
                    ui.label(b_label).classes(f"text-[11px] font-bold px-2.5 py-0.5 rounded-md border {b_cls}")
                    if live_quotes:
                        live_badge_text = "기업 사업개요 · 실시간 시세 연동" if intent == "explore" else "네이버 증권 조회 자료"
                        ui.label(live_badge_text).classes(
                            "text-[11px] font-bold px-2 py-0.5 rounded-md bg-emerald-50 text-emerald-700 border border-emerald-200"
                        )
                if canvas_available and result_obj and intent != "explore":
                    ui.button(
                        "상세 캔버스 열기",
                        icon="analytics",
                        on_click=lambda _, ro=result_obj, tab=msg.get("preferredCanvasTab"): self.on_open_canvas(ro, tab),
                    ).props("outline dense no-caps").classes(
                        "text-xs font-bold text-[#008e96] border-teal-300 hover:bg-teal-50 px-3 py-1 rounded-lg"
                    )

            # Sections are already grounded by the service. Keep legacy text
            # rendering only when the optional contract is absent or invalid.
            if reading_blocks:
                with ui.column().classes('answer-reading w-full gap-4'):
                    for block in reading_blocks:
                        kind = block['kind']
                        if kind in {'lead', 'paragraph'}:
                            weight = 'font-semibold text-slate-900' if kind == 'lead' else 'font-normal text-slate-800'
                            ui.label(block['text']).classes(f'answer-body {weight} whitespace-pre-line')
                        elif kind == 'comparison':
                            with ui.element('div').classes('w-full grid grid-cols-1 sm:grid-cols-2 gap-3'):
                                for item in block['items']:
                                    with ui.column().classes('w-full rounded-xl bg-slate-50 p-4 gap-1'):
                                        title, sep, body = item.partition(':')
                                        if sep:
                                            ui.label(title).classes('answer-body font-semibold text-slate-900')
                                            ui.label(body.strip()).classes('answer-body text-slate-800')
                                        else:
                                            ui.label(item).classes('answer-body text-slate-800')
                        else:
                            with ui.column().classes('w-full gap-2'):
                                for item in block['items']:
                                    ui.label('• ' + item).classes('answer-body text-slate-800 whitespace-pre-line')
            elif answer_sections:
                for section in answer_sections:
                    if section["role"] == "conclusion":
                        ui.label(section["text"]).classes(
                            "text-base sm:text-lg font-semibold text-slate-900 leading-relaxed whitespace-pre-line"
                        )
                    else:
                        with ui.column().classes(
                            "w-full p-3 sm:p-4 rounded-xl bg-slate-50/60 border border-slate-200 gap-2"
                        ):
                            ui.label(section["title"]).classes("text-xs font-bold text-slate-700")
                            ui.label(section["text"]).classes(
                                "answer-body text-slate-800 whitespace-pre-line"
                            )
            else:
                for paragraph in str(msg.get("content", "")).split("\n\n"):
                    if paragraph.strip():
                        ui.label(paragraph.strip()).classes(
                            "answer-body text-slate-800 whitespace-pre-line"
                        )

            # Single-Company Analyze / Evaluate: Compact Inline KPI Strip (계획02 P02-04 & 계획03 P03-03)
            if (intent in ("analyze", "evaluate") and len(companies) == 1
                    and (msg.get("generationMeta") or {}).get("reason") != "calculated_financial_change"
                    and (bool(live_quotes) or intent == "evaluate" or not has_section_financial_details)):
                c0 = companies[0]
                q0 = live_quotes.get(c0["id"])
                if q0 or (fin_summary and fin_summary.get("latestPeriod") != "-"):
                    with ui.element("div").classes("w-full grid grid-cols-1 sm:grid-cols-3 gap-2.5 pt-1"):
                        if q0:
                            q0_avail = bool(q0.get("quoteAvailable", q0.get("currentPrice") not in (None, "", "-", "0")))
                            per_kpi_str = q0.get("perDisplay") or q0.get("per", "-")
                            with ui.column().classes("p-3 rounded-xl bg-slate-50 border border-slate-200 gap-0.5"):
                                ui.label(f"{c0['name']} ({q0.get('ticker', '-')}) 현재가").classes("text-[11px] text-slate-500")
                                ui.label(
                                    f"{q0['currentPrice']}원 ({q0.get('changeRate', '-')})" if q0_avail else "현재가 미확인"
                                ).classes("text-xs font-bold text-slate-900")
                                ui.label(f"시총 {q0.get('marketCap', '-')} · 외인 {q0.get('foreignRate', '-')}").classes("text-[11px] text-slate-500")
                            with ui.column().classes("p-3 rounded-xl bg-slate-50 border border-slate-200 gap-0.5"):
                                ui.label("조회된 투자 지표").classes("text-[11px] text-slate-500")
                                ui.label(f"PER {per_kpi_str} · PBR {q0.get('pbr', '-')}").classes("text-xs font-bold text-slate-900")
                                ui.label(f"ROE {q0.get('roe', '-')} · 부채비율 {q0.get('debtRatio', '-')}").classes("text-[11px] text-slate-500")
                        if fin_summary and fin_summary.get("latestPeriod") != "-":
                            rev_gr = fin_summary.get("revenueGrowthRate")
                            rev_gr_str = (
                                f" ({'+' if rev_gr > 0 else ''}{rev_gr}%)"
                                if fin_summary.get("revenueGrowthAvailable") and rev_gr is not None
                                else ""
                            )
                            with ui.column().classes("p-3 rounded-xl bg-slate-50 border border-slate-200 gap-0.5"):
                                ui.label(f"최근 결산 실적 ({fin_summary['latestPeriod']})").classes("text-[11px] text-slate-500")
                                ui.label(f"매출 {fin_summary.get('latestRevenueFormatted', '-')}{rev_gr_str}").classes("text-xs font-bold text-slate-900")
                                ui.label(
                                    f"영업익 {fin_summary.get('latestOperatingProfitFormatted', '-')} ({fin_summary.get('opProfitStatusText', '-')})"
                                ).classes("text-[11px] font-semibold text-[#008e96]")

            # Explore Mode: Business-Role & Theme-Relevance First Cards (UI01 / L02 / 계획05 P05-02)
            if intent == "explore" and companies:
                with ui.element("div").classes("w-full grid grid-cols-1 md:grid-cols-2 gap-2.5"):
                    for c in companies[:4]:
                        q = live_quotes.get(c["id"])
                        with ui.card().classes(
                            "p-3.5 rounded-xl bg-slate-50 border border-slate-200 hover:border-[#008e96] cursor-pointer shadow-none gap-1.5"
                        ).on("click", lambda _, cname=c["name"]: self.send_prompt(f"{cname} 현재 주가와 실적 분석해줘")):
                            with ui.row().classes("w-full items-center justify-between"):
                                with ui.row().classes("items-center gap-1.5 flex-wrap"):
                                    ui.label(c["name"]).classes("text-xs font-bold text-slate-900")
                                    if c.get("ticker"):
                                        ui.label(c["ticker"]).classes("text-[10px] font-mono text-slate-400")
                                    if c.get("roleTag"):
                                        ui.label(c["roleTag"]).classes(
                                            "text-[10px] font-semibold px-1.5 py-0.5 rounded bg-teal-50 text-[#008e96]"
                                        )
                                ui.label("상세 분석 →").classes("text-[11px] font-bold text-[#008e96]")
                            card_desc = c.get("summary") or c.get("SelectReason") or c.get("description", "")
                            ui.label(card_desc).classes(
                                "text-[11px] text-slate-700 font-medium leading-snug"
                            )
                            if q:
                                q_avail = bool(q.get("quoteAvailable", q.get("currentPrice") not in (None, "", "-", "0")))
                                price_txt = f"{q['currentPrice']}원 ({q.get('changeRate', '-')})" if q_avail else "현재가 미확인"
                                ui.label(
                                    f"실시간 시세: {price_txt} · 시총 {q.get('marketCap', '-')}"
                                ).classes("text-[11px] font-semibold text-[#008e96] pt-0.5")

            # Compare Mode: 3-Column Comparison Metrics Table (P03-UI1 ~ P03-UI4)
            table_view = (
                build_comparison_table_view(
                    comparison,
                    message=str((result_obj or {}).get("question") or msg.get("question") or ""),
                    live_quotes=live_quotes,
                    companies=companies,
                )
                if intent == "compare" and comparison
                else None
            )
            if table_view and table_view.get("rows"):
                with ui.column().classes("w-full p-3.5 rounded-xl bg-slate-50 border border-slate-200 gap-2"):
                    with ui.row().classes("w-full items-center justify-between gap-2 flex-wrap"):
                        ui.label(table_view["title"]).classes("text-xs font-bold text-slate-900")
                        ui.label(table_view["scopeCaption"]).classes(
                            "text-[11px] font-medium text-slate-600 bg-white border border-slate-200 px-2 py-0.5 rounded-md"
                        )
                    if table_view.get("basisCaption"):
                        ui.label(table_view["basisCaption"]).classes("text-[11px] text-slate-500")
                    if table_view.get("quoteCaption"):
                        ui.label(table_view["quoteCaption"]).classes("text-xs text-slate-600")

                    with ui.element("div").classes(
                        "w-full grid grid-cols-12 items-center py-1.5 px-2 bg-slate-100 rounded-md border-b border-slate-200 text-[11px] font-bold text-slate-700 gap-2"
                    ):
                        ui.label(table_view["columns"][0]).classes("col-span-4 text-left text-slate-600")
                        ui.label(table_view["columns"][1]).classes("col-span-4 text-right min-w-0 break-words")
                        ui.label(table_view["columns"][2]).classes("col-span-4 text-right min-w-0 break-words")

                    for r in table_view["rows"]:
                        with ui.element("div").classes(
                            "w-full grid grid-cols-12 items-center py-1.5 px-2 border-b border-slate-200/70 last:border-0 text-xs gap-2"
                        ):
                            ui.label(r.get("metricName", "-")).classes(
                                "col-span-4 text-left text-slate-600 font-medium break-keep"
                            )
                            ui.label(str(r.get("comp1Value", "-"))).classes(
                                "col-span-4 text-right min-w-0 break-all font-semibold text-slate-900 tabular-nums"
                            )
                            ui.label(str(r.get("comp2Value", "-"))).classes(
                                "col-span-4 text-right min-w-0 break-all font-semibold text-slate-900 tabular-nums"
                            )

            # Sources Bar with Distinct Per-Company/Document Labels & Turn-Scope Distinction (UI01 / P08-V5)
            if sources:
                used_sources, extra_sources = partition_turn_sources({
                    "sources": sources,
                    "content": msg.get("content", ""),
                    "question": (result_obj or {}).get("question") or msg.get("question") or "",
                    "answerSections": msg.get("answerSections") or [],
                    "comparison": comparison,
                })
                with ui.row().classes("w-full items-center gap-1.5 pt-2 border-t border-slate-100 flex-wrap"):
                    ui.label("근거 출처:").classes("text-[11px] font-bold text-slate-400 mr-1")
                    seen_labels = set()
                    for s in used_sources[:4]:
                        badge_label = (
                            s.get("shortLabel")
                            or f"{s.get('companyName', '') + ' · ' if s.get('companyName') else ''}{s.get('title', s.get('publisher', '출처'))} ({s.get('date', '-')})"
                        )
                        if badge_label in seen_labels:
                            continue
                        seen_labels.add(badge_label)
                        ui.button(
                            badge_label,
                            icon="verified_user",
                            on_click=lambda _, so=s: self.on_open_source(so),
                        ).props("flat dense no-caps").classes(
                            "text-[11px] font-medium px-2 py-0.5 rounded bg-slate-100 hover:bg-teal-50 text-slate-600 hover:text-[#008e96]"
                        )
                    if extra_sources:
                        ui.label(f"스냅샷 참고 출처 +{len(extra_sources)}건").classes(
                            "text-[11px] text-slate-400 px-1.5 py-0.5"
                        )

            # Follow-up Suggestions (Multi-Turn Exploration Loop)
            if suggestions:
                with ui.row().classes("w-full flex-wrap gap-1.5 pt-1"):
                    for sug in suggestions:
                        ui.button(
                            sug.get("text", ""),
                            icon="chat_bubble_outline",
                            on_click=lambda _, stext=sug.get("text", ""): self.send_prompt(stext),
                        ).props("outline dense no-caps").classes(
                            "text-xs font-medium text-[#008e96] border-teal-200 hover:bg-teal-50 px-3 py-1 rounded-full"
                        )

    def _render_market_summary(self, summary: Dict[str, Any]) -> None:
        with ui.card().classes("market-brief-card w-full p-4 sm:p-6 rounded-2xl bg-white border border-slate-200 shadow-none my-2 gap-3"):
            ui.label("국내 증시 주요 이슈").classes("text-xl font-bold text-slate-900")
            if summary.get("metrics"):
                ui.label(summary["metrics"]).classes(
                    "text-sm font-medium text-slate-600 whitespace-pre-line tabular-nums"
                )
            for line in summary.get("lines", []):  # Earlier saved summaries.
                ui.label(line).classes("answer-body text-slate-800 break-keep")
            self._render_market_links(summary["sources"])
            if summary.get("lead"):
                ui.label(summary["lead"]).classes("answer-body text-slate-600")
            for issue in summary.get("issues", []):
                self._render_market_issue(issue, framed=True)
            with ui.row().classes("w-full items-center flex-wrap gap-2 pt-3 border-t border-slate-100"):
                ui.label("세계 증시 브리핑도 알려드릴까요?").classes("text-sm text-slate-600")
                ui.button(
                    "세계 증시 브리핑 보기",
                    icon="chat_bubble_outline",
                    on_click=lambda: self.send_prompt(WORLD_BRIEF_PROMPT),
                ).props("outline dense no-caps").classes(
                    "text-xs rounded-full px-3 py-1 text-teal-700 hover:bg-teal-50"
                )

    @staticmethod
    def _render_market_links(sources: List[Dict[str, str]]) -> None:
        if sources:
            with ui.row().classes("w-full flex-wrap gap-2 mt-1"):
                for source in sources:
                    ui.link(source["label"], source["url"], new_tab=True).classes(
                        "text-xs font-medium rounded-full border border-slate-200 px-2.5 py-1 "
                        "text-slate-600 no-underline hover:text-teal-800 hover:bg-teal-50"
                    )

    def _render_market_brief(self, brief: Dict[str, Any]) -> None:
        with ui.card().classes("market-brief-card w-full p-4 sm:p-6 rounded-2xl bg-white border border-slate-200 shadow-none my-2 gap-4"):
            ui.label("세계 증시 브리핑").classes("text-xl font-bold text-slate-900")
            if brief["lead"]:
                ui.label(brief["lead"]).classes("answer-body text-slate-600")
            for issue in brief["issues"]:
                self._render_market_issue(issue)

    def _render_market_issue(self, issue: Dict[str, Any], *, framed: bool = False) -> None:
        frame = "border rounded-xl p-3.5 sm:p-4 bg-slate-50/50" if framed else "border-t pt-4"
        with ui.element("section").classes(f"w-full border-slate-200 flex flex-col gap-2 {frame}"):
            ui.label(issue["region"]).classes("text-xs font-bold text-teal-800")
            ui.label(issue["title"]).classes("text-base sm:text-lg font-bold text-slate-900 break-keep")
            if issue["metrics"]:
                ui.label(issue["metrics"]).classes(
                    "text-sm font-medium leading-relaxed text-slate-700 whitespace-pre-line tabular-nums"
                )
            if issue["analysis"]:
                ui.label(issue["analysis"]).classes("answer-body text-slate-700 break-keep")
            self._render_market_links(issue["sources"])
