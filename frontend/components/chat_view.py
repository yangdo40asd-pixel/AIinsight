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
from html import escape
from typing import Any, Callable, Dict, List, Optional
import logging
import re
try:
    from nicegui import ui
except ImportError:
    ui = None  # type: ignore[assignment]
from backend.adapters.catalog import THEMES, COMPANIES_LIST as COMPANIES
from backend.services.chat.industry_context import INDUSTRY_FOCUS
from backend.services.chat.answer_presentation import build_comparison_table_view, partition_turn_sources
from backend.services.chat.answer_requirements import extract_answer_requirements, news_answer_layout
from backend.services.documents.attachment_service import (
    DEFAULT_EMPTY_PROMPT_WITH_ATTACHMENT,
    ATTACHMENT_PROVIDER_NOTICE,
    MAX_ATTACHMENT_BYTES,
    MAX_ATTACHMENT_COUNT,
    truncation_chip_suffix,
    validate_and_decode_attachment,
)
from backend.services.chat.orchestrator import process_chat_message
from backend.services.market.market_brief import MARKET_INTENTS, WORLD_BRIEF_PROMPT
from backend.services.chat.question_scope import WEATHER_FORECAST_URL
from frontend.components.market_cards import render_market_issue, render_market_links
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


def _linked_news_cards(cards: Any, sources: list[dict]) -> list[tuple[str, dict]]:
    """Resolve one verified source for each card, including stories from the same outlet."""
    if not isinstance(cards, list) or not cards:
        return []
    by_id = {source["sourceId"]: source for source in sources if source.get("sourceId") and source.get("type") == "news"}
    linked = []
    for card in cards:
        if not isinstance(card, dict) or not isinstance(card.get("sourceId"), str):
            return []
        source = by_id.get(card["sourceId"])
        summary = card.get("summary")
        if not source or not isinstance(summary, str) or not summary.strip():
            return []
        linked.append((summary, source))
    return linked


def _linked_industry_presentation(
    presentation: Any, sources: list[dict],
) -> tuple[str, list[tuple[str, str, list[dict], dict]], str] | None:
    """Keep each discovery claim with its sources or fall back to the saved text."""
    if not isinstance(presentation, dict):
        return None
    overview = presentation.get("overview", "")
    limitation = presentation.get("limitation", "")
    raw_items = presentation.get("items")
    if not isinstance(overview, str) or not isinstance(limitation, str) or not isinstance(raw_items, list):
        return None

    by_id = {source["sourceId"]: source for source in sources if source.get("sourceId")}
    items = []
    for item in raw_items:
        if not isinstance(item, dict):
            return None
        company, explanation, source_ids = item.get("company"), item.get("text"), item.get("sourceIds")
        if (not isinstance(company, str) or not company.strip()
                or not isinstance(explanation, str) or not explanation.strip()
                or not isinstance(source_ids, list) or not source_ids
                or not all(isinstance(source_id, str) and source_id in by_id for source_id in source_ids)):
            return None
        # One document may supply the business description AND a production table.
        # Group its button per company while retaining the individual cited passages.
        groups = {}
        for source_id in dict.fromkeys(source_ids):
            source = by_id[source_id]
            groups.setdefault(source.get("url") or source_id, []).append(source)
        linked = []
        for group in groups.values():
            excerpts = []
            seen_passages = set()
            for s in group:
                snippet = (s.get("snippet") or "").strip()
                if not snippet or snippet in seen_passages:
                    continue
                seen_passages.add(snippet)
                label = str(s.get("productLabel") or s.get("shortLabel") or s.get("title") or "").strip()
                excerpts.append({"label": label, "text": snippet})
            passages = [entry["text"] for entry in excerpts]
            if len(passages) > 1:
                linked.append({**group[0], "snippet": "\n\n".join(passages), "excerpts": excerpts})
            else:
                linked.append(group[0])
        listing = item.get("listing")
        if not (isinstance(listing, dict) and isinstance(listing.get("name"), str) and listing["name"].strip()
                and isinstance(listing.get("activity"), str) and listing["activity"].strip()
                and isinstance(listing.get("ticker"), str) and re.fullmatch(r"\d{6}", listing["ticker"])
                and company in (listing["name"], f"{listing['name']} ({listing['ticker']})")):
            listing = {}
        elif isinstance(item.get("domainTopic"), str) and item["domainTopic"].strip():
            listing = {**listing, "domainTopic": item["domainTopic"].strip()}
        items.append((company.strip(), explanation.strip(), linked, listing))

    if not (overview.strip() or items or limitation.strip()):
        return None
    return overview.strip(), items, limitation.strip()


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
        on_traces_updated: Optional[Callable[[], None]] = None,
    ) -> None:
        self.on_open_canvas = on_open_canvas
        self.on_open_source = on_open_source
        self.is_canvas_visible = is_canvas_visible
        self.on_close_canvas = on_close_canvas
        self.on_close_history = on_close_history
        self.on_traces_updated = on_traces_updated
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
        self._messages_box: Optional[Any] = None
        self._loading_box: Optional[Any] = None
        self._stream_mode: str = "empty"
        self._rendered_msg_count: int = 0
        self.input_field: Optional[ui.input] = None
        self.bottom_input_bar: Optional[Any] = None
        self.bottom_attachment_bar: Optional[Any] = None
        self.landing_input_field: Optional[ui.input] = None
        self.file_uploader: Optional[Any] = None

    def _invalidate_stream(self) -> None:
        self._stream_mode = "empty"
        self._rendered_msg_count = 0
        self._messages_box = None
        self._loading_box = None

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
        self._invalidate_stream()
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
        self.render_stream(force_rebuild=True)
        if self.on_traces_updated:
            self.on_traces_updated()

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
        self._invalidate_stream()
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
        self.render_stream(force_rebuild=True)
        if self.on_traces_updated:
            self.on_traces_updated()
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
            f"첨부하지 못한 파일이 있습니다. TXT·MD 형식과 최대 {MAX_ATTACHMENT_COUNT}개, "
            f"파일당 {kb}KB 제한을 확인해 주세요."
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
                ui.label(ATTACHMENT_PROVIDER_NOTICE).classes("text-[11px] text-slate-500")
            if self.attachment_notice:
                ui.label(self.attachment_notice).classes("text-[11px] font-medium text-[#008e96]")

    async def send_prompt(self, text: Optional[str] = None) -> None:
        if self.is_loading or self.is_uploading:
            return
        prompt = (text if text is not None else (self.input_field.value if self.input_field else "")).strip()
        if not prompt and self.pending_attachments:
            prompt = DEFAULT_EMPTY_PROMPT_WITH_ATTACHMENT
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
                    "executionTrace": resp.get("executionTrace"),
                })
                return
            self.conversation_id = resp["conversationId"]
            self.context = resp["context"]
            ai_msg = resp["message"]
            result_obj = resp.get("result")
            if result_obj and result_obj.get("resultId"):
                self.results_by_id[result_obj["resultId"]] = result_obj

            self.messages.append(ai_msg)
            self.render_context_bar()

            # Open canvas automatically ONLY if explicitly requested ("차트", "캔버스") or if canvas is already open
            canvas_already_open = bool(self.is_canvas_visible and self.is_canvas_visible())
            if (result_obj and ai_msg.get("intent") not in MARKET_INTENTS
                    and (ai_msg.get("openCanvasByDefault") or canvas_already_open)):
                self.on_open_canvas(result_obj, ai_msg.get("preferredCanvasTab"))
        except Exception as exc:
            logging.getLogger(__name__).exception("Chat request failed")
            if generation == self._conversation_generation:
                self.messages.append({
                    "role": "assistant",
                    "content": "자료를 처리하는 중 문제가 발생했습니다. 입력한 질문은 대화에 남아 있으니 잠시 후 다시 시도해 주세요.",
                    "intent": "error",
                    "executionTrace": {
                        "question": prompt,
                        "overallStatus": "error",
                        "totalMs": 0,
                        "issues": [f"예외 발생: {type(exc).__name__}"],
                        "steps": [{
                            "stage": "context",
                            "module": "frontend.components.chat_view.send_prompt",
                            "title": "요청 처리 중 예외 발생",
                            "status": "error",
                            "summary": f"{type(exc).__name__} 오류로 응답 생성이 중단되었습니다.",
                            "detail": {"errorType": type(exc).__name__},
                            "error": type(exc).__name__,
                            "durationMs": 0,
                        }],
                    },
                })
        finally:
            if generation == self._conversation_generation:
                self.is_loading = False
                self.render_stream()
                self._scroll_to_latest()
                if self.on_traces_updated:
                    self.on_traces_updated()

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
        industry = self.context.get(INDUSTRY_FOCUS) or {}
        if industry.get("request"):
            topic = industry["request"]["topic"]
            self.context_bar.set_visibility(True)
            with self.context_bar:
                ui.icon("bookmark", size="15px").classes("text-[#008e96]")
                ui.label(f"현재 탐색 주제: {topic}").classes("text-xs font-bold text-slate-700 break-words")
            return
        theme_id = self.context.get("themeId")
        comp_ids = self.context.get("companyIds") or []
        active_names = list(self.context.get("activeCompanyNames") or [])
        if not active_names:
            mem = self.context.get("agentMemory") if isinstance(self.context.get("agentMemory"), dict) else {}
            active_names = [
                str(item.get("name") or "")
                for item in (mem.get("activeCompanies") or [])
                if item.get("name")
            ][:3]
        if not theme_id and not comp_ids and not active_names:
            self.context_bar.set_visibility(False)
            return

        self.context_bar.set_visibility(True)
        theme_name = next((t["name"] for t in THEMES if t["id"] == theme_id), "개별 상장종목")
        comp_names = active_names[:3] or [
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

    def _render_single_message(self, msg: Dict[str, Any]) -> None:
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

    def render_stream(self, *, force_rebuild: bool = False) -> None:
        self._capture_landing_draft()
        if not self.stream_box:
            return

        if not self.messages:
            self._invalidate_stream()
            self.stream_box.clear()
            with self.stream_box:
                if self.bottom_input_bar is not None:
                    self.bottom_input_bar.set_visibility(False)
                self._render_landing_hero()
            return

        if self.bottom_input_bar is not None:
            self.bottom_input_bar.set_visibility(True)

        needs_rebuild = (
            force_rebuild
            or self._stream_mode != "chat"
            or self._messages_box is None
            or self._loading_box is None
            or len(self.messages) < self._rendered_msg_count
        )
        if needs_rebuild:
            self.stream_box.clear()
            with self.stream_box:
                self._messages_box = ui.column().classes("w-full gap-0")
                self._loading_box = ui.column().classes("w-full gap-0")
            self._stream_mode = "chat"
            self._rendered_msg_count = 0

        if self._rendered_msg_count < len(self.messages):
            with self._messages_box:
                for msg in self.messages[self._rendered_msg_count:]:
                    self._render_single_message(msg)
            self._rendered_msg_count = len(self.messages)

        self._loading_box.clear()
        if self.is_loading:
            with self._loading_box:
                with ui.row().classes("items-center gap-2.5 p-4 rounded-2xl bg-white border border-slate-200 my-2"):
                    ui.spinner(size="sm", color="teal")
                    ui.label("답변을 준비하고 있습니다…").classes(
                        "text-xs font-medium text-slate-600"
                    )

    def _render_landing_hero(self) -> None:
        quick_queries = [
            "K-방산 대표 상장사들은 각각 어떤 분야가 강해?",
            "한화에어로스페이스 최근 실적 흐름 정리해줘",
            "셀트리온이랑 삼성바이오로직스 어떤 차이가 있어?",
            "영업이익률이랑 ROE는 같이 어떻게 보면 좋아?",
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
                ui.label("Enter로 전송").classes("text-[11px] text-slate-400")

            # Section Header & 2x2 Quick-Start Question Grid (Recommendation Set A)
            with ui.row().classes("w-full items-baseline gap-2 mb-3 px-0.5"):
                ui.label("이렇게 물어보세요").classes("text-xs sm:text-[13px] font-extrabold text-slate-800")
                ui.label("예시 질문을 누르면 바로 대화가 시작됩니다").classes("text-[11px] sm:text-xs text-slate-400")

            with ui.element("div").classes("w-full grid grid-cols-1 sm:grid-cols-2 gap-3"):
                for q in quick_queries:
                    with ui.card().classes(
                        "w-full px-5 py-4 rounded-2xl bg-white border border-[#d4e2e7] shadow-[0_1px_4px_rgba(15,23,42,0.04)] hover:border-[#008e96] hover:bg-[#edf7f8] cursor-pointer text-left transition-all"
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
        response_mode = msg.get('responseMode') or saved_result.get('responseMode') or ''
        if response_mode == "industry_discovery" and (not self.messages or self.messages[-1] is not msg):
            suggestions = []
        industry_presentation = (
            _linked_industry_presentation(msg.get("industryPresentation"), sources)
            if response_mode == "industry_discovery" else None
        )
        performance_key = {"annual_results": "annualResults", "quarterly_results": "quarterlyResults"}.get(response_mode)
        performance = (msg.get(performance_key) or saved_result.get(performance_key)) if performance_key else None
        is_company_news = response_mode in {"company_news", "news_refresh", "news_direct", "news_facts", "news_original"}
        news_items = msg.get("newsCards") or saved_result.get("newsCards")
        news_cards = _linked_news_cards(news_items, sources) if is_company_news else []
        news_fact_groups = (msg.get("newsFactGroups") or saved_result.get("newsFactGroups") or []) if response_mode == "news_facts" else []
        if response_mode == 'company_roles':
            b_label = '기업별 사업 역할'
        elif is_company_news:
            b_label = '기업 소식'
        elif response_mode in {"profitability", "profitability_cause"}:
            b_label = '수익성 비교'
        elif response_mode == "business_roles":
            b_label = '기업 사업 소개'
        elif response_mode == "industry_discovery":
            b_label = "기업 탐색"
        elif response_mode == "casual":
            b_label = "테마주 인사이트"
        elif response_mode == "out_of_scope":
            b_label = "이용 범위 안내"
        elif response_mode == "conversational_compare":
            b_label = "기업 비교 분석"
        elif response_mode == "conversational_research" and intent == "analyze":
            b_label = "기업 분석"
        elif response_mode == "conversational_research":
            b_label = "금융 리서치"
        elif response_mode == "document_summary":
            b_label = "첨부 문서 요약"
        elif response_mode == "valuation_reading":
            b_label = '기업 지표 해석'
        elif response_mode == "quote_lookup":
            b_label = "시세·지표 조회"
        elif response_mode == "price_trend":
            b_label = '주가 흐름'
        elif response_mode == "industry_impact":
            b_label = '산업 영향'
        elif performance_key:
            b_label = '분기 실적' if response_mode == "quarterly_results" else '연간 실적'

        with ui.card().classes(
            "w-full p-5 sm:p-6 rounded-2xl bg-white border border-[#d6e2e7] shadow-[0_2px_10px_rgba(15,23,42,0.05)] my-2 flex flex-col gap-4"
        ):
            if industry_presentation is None:
                # Card Header: Intent Badge + Live Status Badge + Open Canvas Button
                with ui.row().classes("w-full items-center justify-between flex-wrap gap-2 pb-1 border-b border-slate-100"):
                    with ui.row().classes("items-center gap-2"):
                        ui.label(b_label).classes(f"text-[11px] font-bold px-2.5 py-0.5 rounded-md border {b_cls}")
                        if live_quotes and not performance_key:
                            live_badge_text = "네이버 증권 조회 자료"
                            ui.label(live_badge_text).classes(
                                "text-[11px] font-bold px-2 py-0.5 rounded-md bg-emerald-50 text-emerald-700 border border-emerald-200"
                            )
                    if (canvas_available and result_obj and intent != "explore" and response_mode != "news_original"
                            and (performance is None or performance.get("rows"))):
                        ui.button(
                            "재무 차트 보기" if performance else "상세 캔버스 열기",
                            icon="analytics",
                            on_click=lambda _, ro=result_obj, tab=msg.get("preferredCanvasTab"): self.on_open_canvas(ro, tab),
                        ).props("outline dense no-caps").classes(
                            "text-xs font-bold text-[#008e96] border-teal-300 hover:bg-teal-50 px-3 py-1 rounded-lg"
                        )

            # Sections are already grounded by the service. Keep legacy text
            # rendering only when the optional contract is absent or invalid.
            if performance:
                self._render_performance(performance, label=b_label)
            elif news_fact_groups:
                with ui.column().classes("w-full min-w-0 gap-3"):
                    for group in news_fact_groups:
                        with ui.column().classes("w-full min-w-0 gap-1.5"):
                            ui.label(group["title"]).classes("text-sm font-semibold text-slate-900")
                            for item in group["items"]:
                                ui.label(item).classes("answer-body text-slate-800 whitespace-pre-line")
            elif news_cards:
                layout = msg.get("newsLayout") or saved_result.get("newsLayout")
                if layout not in {"prose", "list", "cards"}:
                    question = msg.get("question") or saved_result.get("question") or ""
                    layout = news_answer_layout(extract_answer_requirements(question), len(news_cards))
                headings = {item["sourceId"]: item["heading"] for item in news_items if isinstance(item.get("heading"), str)}
                self._render_company_news(news_cards, headings, layout,
                                          msg.get("newsCoverageNote") or saved_result.get("newsCoverageNote") or "")
            elif industry_presentation is not None:
                self._render_industry_answer(*industry_presentation)
            elif reading_blocks:
                with ui.column().classes('answer-reading w-full gap-4'):
                    for block in reading_blocks:
                        kind = block['kind']
                        if kind in {'lead', 'paragraph'}:
                            weight = 'font-semibold text-slate-900' if kind == 'lead' else 'font-normal text-slate-800'
                            ui.label(block['text']).classes(f'answer-body {weight} whitespace-pre-line')
                        elif kind == 'comparison':
                            with ui.element('div').classes('w-full grid grid-cols-1 sm:grid-cols-2 gap-3'):
                                for item in block['items']:
                                    with ui.column().classes('w-full rounded-xl bg-[#f3f8fa] border border-[#d5e4e9] p-4 gap-1'):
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
                            "w-full p-3.5 sm:p-4 rounded-xl bg-[#f3f8fa] border border-[#d5e4e9] gap-2"
                        ):
                            ui.label(section["title"]).classes(
                                "text-xs font-bold text-[#0c5d63] border-l-[3px] border-[#008e96] pl-2"
                            )
                            ui.label(section["text"]).classes(
                                "answer-body text-slate-800 whitespace-pre-line"
                            )
            else:
                self._render_structured_prose(str(msg.get("content", "")))

            # Single-Company Analyze / Evaluate: Compact Inline KPI Strip (계획02 P02-04 & 계획03 P03-03)
            if (intent in ("analyze", "evaluate") and len(companies) == 1 and not is_company_news
                    and not performance_key and response_mode not in {"business_roles", "valuation_reading", "price_trend", "quote_lookup"}
                    and (msg.get("generationMeta") or {}).get("reason") != "calculated_financial_change"
                    and (bool(live_quotes) or intent == "evaluate" or not has_section_financial_details)):
                c0 = companies[0]
                q0 = live_quotes.get(c0["id"])
                if q0 or (fin_summary and fin_summary.get("latestPeriod") != "-"):
                    with ui.element("div").classes("w-full grid grid-cols-1 sm:grid-cols-3 gap-2.5 pt-1"):
                        if q0:
                            q0_avail = bool(q0.get("quoteAvailable", q0.get("currentPrice") not in (None, "", "-", "0")))
                            per_kpi_str = q0.get("perDisplay") or q0.get("per", "-")
                            with ui.column().classes("p-3.5 rounded-xl bg-[#eef7f8] border border-[#c8e1e6] gap-1"):
                                quote_label = q0.get("quoteLabel") or "조회 시세"
                                ui.label(f"{c0['name']} ({q0.get('ticker', '-')}) · {quote_label}").classes("text-[11px] font-medium text-[#2c666e]")
                                ui.label(
                                    f"{q0['currentPrice']}원 ({q0.get('changeRate', '-')})" if q0_avail else "현재가 미확인"
                                ).classes("text-[13px] font-bold text-slate-900 tabular-nums")
                                ui.label(f"시총 {q0.get('marketCap', '-')} · 외인 {q0.get('foreignRate', '-')}").classes("text-[11px] text-slate-600")
                            with ui.column().classes("p-3.5 rounded-xl bg-[#f2f5fb] border border-[#d3ddf0] gap-1"):
                                ui.label("조회된 투자 지표").classes("text-[11px] font-medium text-[#3f537a]")
                                ui.label(f"PER {per_kpi_str} · PBR {q0.get('pbr', '-')}").classes("text-[13px] font-bold text-slate-900 tabular-nums")
                                ui.label(f"ROE {q0.get('roe', '-')} · 부채비율 {q0.get('debtRatio', '-')}").classes("text-[11px] text-slate-600")
                        if fin_summary and fin_summary.get("latestPeriod") != "-":
                            rev_gr = fin_summary.get("revenueGrowthRate")
                            rev_gr_str = (
                                f" ({'+' if rev_gr > 0 else ''}{rev_gr}%)"
                                if fin_summary.get("revenueGrowthAvailable") and rev_gr is not None
                                else ""
                            )
                            with ui.column().classes("p-3.5 rounded-xl bg-[#eef7f3] border border-[#c6e2d5] gap-1"):
                                ui.label(f"최근 결산 실적 ({fin_summary['latestPeriod']})").classes("text-[11px] font-medium text-[#28634d]")
                                ui.label(f"매출 {fin_summary.get('latestRevenueFormatted', '-')}{rev_gr_str}").classes("text-[13px] font-bold text-slate-900 tabular-nums")
                                ui.label(
                                    f"영업익 {fin_summary.get('latestOperatingProfitFormatted', '-')} ({fin_summary.get('opProfitStatusText', '-')})"
                                ).classes("text-[11px] font-semibold text-[#007a81]")

            # Explore Mode: Business-Role & Theme-Relevance First Cards (UI01 / L02 / 계획05 P05-02)
            if intent == "explore" and companies:
                with ui.element("div").classes("w-full grid grid-cols-1 md:grid-cols-2 gap-2.5"):
                    for c in companies[:4]:
                        q = live_quotes.get(c["id"])
                        with ui.card().classes(
                            "p-3.5 rounded-xl bg-[#f2f8f9] border border-[#cfe2e7] hover:border-[#008e96] hover:bg-[#e7f4f6] cursor-pointer shadow-none gap-1.5 transition-colors"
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
                            business_source = next((source for source in sources
                                                    if c.get("businessSourceId")
                                                    and c["businessSourceId"] == source.get("sourceId")), None)
                            if business_source:
                                ui.button("사업 근거", icon="verified_user").props("flat dense no-caps").classes(
                                    "text-[11px] text-teal-700"
                                ).on("click.stop", lambda _, so=business_source: self.on_open_source(so))
                            if q:
                                q_avail = bool(q.get("quoteAvailable", q.get("currentPrice") not in (None, "", "-", "0")))
                                price_txt = f"{q['currentPrice']}원 ({q.get('changeRate', '-')})" if q_avail else "현재가 미확인"
                                ui.label(
                                    f"{q.get('quoteLabel') or '조회 시세'} · {price_txt} · 시총 {q.get('marketCap', '-')}"
                                ).classes("text-[11px] font-semibold text-[#008e96] pt-0.5")

            # Compare Mode: 3-Column Comparison Metrics Table (P03-UI1 ~ P03-UI4)
            table_view = (
                build_comparison_table_view(
                    comparison,
                    message=str((result_obj or {}).get("question") or msg.get("question") or ""),
                    live_quotes=live_quotes,
                    companies=companies,
                )
                if intent == "compare" and comparison and not is_company_news and response_mode not in {"profitability", "profitability_cause", "business_roles"}
                else None
            )
            if table_view and table_view.get("rows"):
                with ui.column().classes("w-full p-3.5 rounded-xl bg-[#f3f8fa] border border-[#d5e4e9] gap-2"):
                    with ui.row().classes("w-full items-center justify-between gap-2 flex-wrap"):
                        ui.label(table_view["title"]).classes("text-xs font-bold text-slate-900")
                        ui.label(table_view["scopeCaption"]).classes(
                            "text-[11px] font-medium text-[#2c666e] bg-white border border-[#cfe2e7] px-2 py-0.5 rounded-md"
                        )
                    if table_view.get("quoteCaption"):
                        ui.label(table_view["quoteCaption"]).classes("text-xs text-slate-600")

                    with ui.element("div").classes(
                        "w-full grid grid-cols-12 items-center py-1.5 px-2.5 bg-[#e3eff2] rounded-lg border-b border-[#cde0e5] text-[11px] font-bold text-[#0f4c52] gap-2"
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
            if performance:
                source_ids = performance.get("sourceIds") or []
                sources = [source for source in sources if source.get("sourceId") in source_ids]

            if sources and not news_cards and industry_presentation is None:
                used_sources, extra_sources = partition_turn_sources({
                    "sources": sources,
                    "content": msg.get("content", ""),
                    "question": (result_obj or {}).get("question") or msg.get("question") or "",
                    "answerSections": msg.get("answerSections") or [],
                    "comparison": comparison,
                    "newsSourceIds": msg.get("newsSourceIds", saved_result.get("newsSourceIds")),
                })
                with ui.row().classes("w-full items-center gap-1.5 pt-2.5 border-t border-slate-200/75 flex-wrap"):
                    ui.label("근거 출처:").classes("text-[11px] font-bold text-slate-500 mr-1")
                    seen_sources = set()
                    for s in used_sources if response_mode == "industry_discovery" else used_sources[:4]:
                        badge_label = (
                            {"financial_statement": "네이버 증권 재무 자료", "official": "OpenDART 사업보고서"}.get(s.get("type"))
                            if performance else None
                        ) or (
                            s.get("shortLabel")
                            or f"{s.get('companyName', '') + ' · ' if s.get('companyName') else ''}{s.get('title', s.get('publisher', '출처'))} ({s.get('date', '-')})"
                        )
                        if s.get("type") == "news" and s.get("title") and response_mode != "industry_discovery":
                            badge_label = s["title"]
                        source_key = s.get("sourceId") or s.get("url") or badge_label
                        if source_key in seen_sources:
                            continue
                        seen_sources.add(source_key)
                        ui.button(
                            badge_label,
                            icon="verified_user",
                            on_click=lambda _, so=s: self.on_open_source(so),
                        ).props("flat dense no-caps").classes(
                            "text-[11px] font-medium px-2.5 py-0.5 rounded-md bg-[#edf5f7] hover:bg-[#def0f3] border border-[#d4e4e8] text-slate-700 hover:text-[#008e96] transition-colors"
                        )
                    if extra_sources:
                        ui.label(f"스냅샷 참고 출처 +{len(extra_sources)}건").classes(
                            "text-[11px] text-slate-400 px-1.5 py-0.5"
                        )

            # Follow-up Suggestions (Multi-Turn Exploration Loop)
            if suggestions:
                with ui.row().classes("w-full flex-wrap gap-2 pt-3 border-t border-slate-200/75"):
                    for sug in suggestions:
                        if response_mode == "out_of_scope" and sug.get("url") == WEATHER_FORECAST_URL:
                            ui.link(sug["label"], WEATHER_FORECAST_URL, new_tab=True).classes(
                                "inline-flex items-center text-xs font-medium text-[#008e96] "
                                "rounded-lg border border-[#cfe1e6] hover:border-[#008e96]/60 hover:bg-[#e5f4f6] px-3 py-1.5 transition-colors"
                            )
                            continue
                        ui.button(
                            sug.get("label") or sug.get("text", ""),
                            icon="subdirectory_arrow_right",
                            on_click=lambda _, stext=sug.get("text", ""): self.send_prompt(stext),
                        ).props("flat dense no-caps color=teal-8").classes(
                            "followup-action-btn text-xs font-medium text-slate-700 hover:text-[#008e96] "
                            "bg-[#f2f7f8] hover:bg-[#e4f3f5] border border-[#cfe1e6] hover:border-[#008e96]/55 "
                            "px-3 py-1.5 rounded-lg transition-colors whitespace-nowrap"
                        )

    def _render_structured_prose(self, raw_text: str) -> None:
        """Render conversational prose with clear typographic hierarchy, tinted section cards, and scannable bullets."""
        text = str(raw_text or "").strip()
        if not text:
            return

        def _is_bullet(line: str) -> bool:
            return bool(re.match(r"^(?:[•▪‣\-*]|\d+\.)\s+", line.strip()))

        def _strip_bullet(line: str) -> str:
            return re.sub(r"^(?:[•▪‣\-*]|\d+\.)\s+", "", line.strip())

        def _is_heading(line: str) -> bool:
            s = line.strip()
            if not s or len(s) > 36 or _is_bullet(s):
                return False
            if s.endswith((".", "!", "?", "요", "다", "까", "죠")):
                return False
            return True

        def _render_bullet_row(item_text: str) -> None:
            clean = _strip_bullet(item_text)
            with ui.row().classes("w-full items-start gap-2.5 flex-nowrap"):
                ui.element("span").classes("w-1.5 h-1.5 rounded-full bg-[#008e96] mt-[10px] shrink-0")
                colon_idx = clean.find(":")
                if 1 <= colon_idx <= 28:
                    head = escape(clean[:colon_idx].strip())
                    tail = escape(clean[colon_idx + 1:].strip())
                    ui.html(
                        f'<span class="font-semibold text-slate-900">{head}</span>'
                        f'<span class="text-slate-400 mx-1">:</span>'
                        f'<span class="text-slate-700">{tail}</span>',
                        tag="div",
                    ).classes("answer-body flex-1 min-w-0 break-keep")
                else:
                    ui.label(clean).classes("answer-body text-slate-700 flex-1 min-w-0 break-keep")

        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
        lead_rendered = False

        with ui.column().classes("w-full min-w-0 gap-3.5"):
            for para in paragraphs:
                lines = [ln.strip() for ln in para.splitlines() if ln.strip()]
                if not lines:
                    continue

                # Notice / fallback banner (gentle amber callout)
                if len(lines) == 1 and (
                    lines[0].startswith("지금 AI 문장 생성이")
                    or lines[0].startswith("지금 AI 응답 연결이")
                    or lines[0].startswith("참고:")
                ):
                    with ui.row().classes(
                        "w-full items-start gap-2 rounded-xl bg-amber-50/85 border border-amber-200/80 px-3.5 py-2.5"
                    ):
                        ui.icon("info_outline", size="16px").classes("text-amber-700 mt-0.5 shrink-0")
                        ui.label(lines[0]).classes(
                            "text-[13px] font-medium text-amber-950 leading-relaxed flex-1 min-w-0 break-keep"
                        )
                    continue

                # Section block: concise heading + bullets or detail lines -> subtle tinted sub-card
                if len(lines) >= 2 and _is_heading(lines[0]):
                    heading = lines[0].rstrip(":：")
                    body_lines = lines[1:]
                    with ui.column().classes(
                        "w-full min-w-0 rounded-xl bg-[#f3f8fa] border border-[#d6e5ea] px-4 py-3.5 gap-2"
                    ):
                        ui.label(heading).classes(
                            "text-[13px] font-bold text-[#0c5d63] border-l-[3px] border-[#008e96] pl-2.5 leading-snug"
                        )
                        for bline in body_lines:
                            if _is_bullet(bline):
                                _render_bullet_row(bline)
                            else:
                                ui.label(bline).classes(
                                    "answer-body text-slate-700 whitespace-pre-line break-keep"
                                )
                    continue

                # Standalone bullet block -> subtle tinted bullet card
                if all(_is_bullet(ln) for ln in lines):
                    with ui.column().classes(
                        "w-full min-w-0 rounded-xl bg-[#f4f8fa] border border-[#d8e5ea] px-4 py-3 gap-2"
                    ):
                        for bline in lines:
                            _render_bullet_row(bline)
                    continue

                # Mixed prose + bullets in one paragraph -> separate cleanly
                if any(_is_bullet(ln) for ln in lines):
                    with ui.column().classes("w-full min-w-0 gap-2"):
                        for ln in lines:
                            if _is_bullet(ln):
                                _render_bullet_row(ln)
                            else:
                                ui.label(ln).classes(
                                    "answer-body text-slate-800 whitespace-pre-line break-keep"
                                )
                    continue

                # Standard prose paragraph (first one acts as crisp lead summary)
                if not lead_rendered:
                    lead_rendered = True
                    ui.label(para).classes(
                        "text-[15.5px] font-semibold text-slate-900 leading-[1.78] whitespace-pre-line break-keep"
                    )
                else:
                    ui.label(para).classes(
                        "answer-body text-slate-700 whitespace-pre-line break-keep"
                    )

    def _render_industry_answer(
        self, overview: str, items: list[tuple[str, str, list[dict], dict]], limitation: str,
    ) -> None:
        body_classes = "answer-body w-full min-w-0 text-slate-700 whitespace-pre-line break-keep"
        if overview:
            ui.label(overview).classes(
                "answer-body w-full min-w-0 text-slate-900 font-semibold whitespace-pre-line break-keep"
            )
        valid_items = [
            (company, explanation, sources, listing)
            for company, explanation, sources, listing in items
            if company and explanation
        ]
        if valid_items:
            has_listing = any(listing for _, _, _, listing in valid_items)
            distinct_domains = {
                listing.get("domainTopic", "")
                for _, _, _, listing in valid_items
                if isinstance(listing, dict) and listing.get("domainTopic")
            }
            show_domain_badge = len(distinct_domains) >= 2
            if has_listing:
                # Subtly tinted item cards so each discovered company separates clearly inside the main card
                with ui.column().classes("w-full min-w-0 gap-2.5 pt-1"):
                    for company, explanation, sources, listing in valid_items:
                        with ui.column().classes(
                            "w-full min-w-0 rounded-xl bg-[#f3f8fa] border border-[#d5e4e9] "
                            "hover:border-[#008e96]/60 hover:bg-[#eaf5f7] px-4 py-3.5 gap-2 transition-colors"
                        ):
                            with ui.row().classes("w-full min-w-0 items-center justify-between gap-2 flex-wrap"):
                                with ui.row().classes("items-baseline gap-2 flex-wrap min-w-0"):
                                    if listing:
                                        ui.label(listing["name"]).classes(
                                            "text-[15px] font-bold text-slate-900 tracking-tight break-keep"
                                        )
                                        ui.label(listing["ticker"]).classes(
                                            "text-xs font-mono tabular-nums text-slate-500"
                                        )
                                        if show_domain_badge and listing.get("domainTopic"):
                                            ui.label("·").classes("text-xs text-slate-300 select-none")
                                            ui.label(listing["domainTopic"]).classes(
                                                "text-xs font-semibold text-[#008e96]"
                                            )
                                        ui.label("·").classes("text-xs text-slate-300 select-none")
                                        ui.label(listing["activity"]).classes("text-xs text-slate-600")
                                    else:
                                        ui.label(company).classes(
                                            "text-[15px] font-bold text-slate-900 tracking-tight break-keep"
                                        )
                                        ui.label("·").classes("text-xs text-slate-300 select-none")
                                        ui.label("확인 기업").classes("text-xs text-slate-500")
                                if listing:
                                    ui.button(
                                        "상세 분석",
                                        on_click=lambda _, code=listing["ticker"]: self.send_prompt(
                                            f"{code} 현재 주가와 실적 분석해줘"
                                        ),
                                    ).props("flat dense no-caps color=teal-8").classes(
                                        "shrink-0 whitespace-nowrap text-xs font-semibold text-[#008e96] "
                                        "bg-white/80 hover:bg-teal-50 border border-[#cfe2e7] px-2.5 py-1 rounded-lg transition-colors"
                                    )
                            display_body = explanation
                            if listing and listing.get("name") and listing.get("ticker"):
                                dup_prefix = f"{listing['name']} ({listing['ticker']})"
                                if display_body.startswith(dup_prefix):
                                    display_body = f"{listing['name']}{display_body[len(dup_prefix):]}"
                            ui.label(display_body).classes(body_classes)
                            self._render_industry_item_sources(sources)
            else:
                with ui.element("ul").classes("w-full min-w-0 list-disc pl-5 space-y-2"):
                    for company, explanation, sources, _ in valid_items:
                        with ui.element("li").classes("w-full min-w-0"):
                            line = explanation if company in explanation else f"{company} · {explanation}"
                            ui.label(line).classes(body_classes)
                            self._render_industry_item_sources(sources)
        if limitation and limitation != overview:
            ui.label(limitation).classes("answer-body w-full min-w-0 text-slate-500 text-sm whitespace-pre-line break-keep")

    def _render_industry_item_sources(self, sources: list[dict]) -> None:
        with ui.row().classes("w-full min-w-0 flex-wrap gap-x-2 gap-y-1 pt-0.5"):
            for source in sources:
                title = str(source.get("title") or "").strip()
                publisher = str(source.get("publisher") or "").strip()
                label = " · ".join(dict.fromkeys(value for value in (publisher, title) if value))
                button = ui.button(
                    label or "근거 자료", icon="link",
                    on_click=lambda _, value=source: self.on_open_source(value),
                )
                button.props("flat dense no-caps align=left color=grey-7").classes(
                    "discovery-source-btn max-w-full text-left text-xs font-medium text-slate-600 "
                    "hover:text-[#008e96] hover:bg-white/80 px-2 py-0.5 rounded-md transition-colors"
                ).style("white-space: normal; overflow-wrap: break-word")

    def _render_company_news(self, items: list[tuple[str, dict]], headings: dict[str, str], layout: str, coverage_note: str) -> None:
        companies = {source.get("companyName") for _, source in items if source.get("companyName")}
        container = ui.element("ol").classes("news-summary-list w-full min-w-0 list-decimal pl-5 space-y-2") if layout == "list" else ui.column().classes("w-full min-w-0 gap-3")
        with container:
            for summary, source in items:
                if layout == "cards":
                    with ui.card().classes("news-issue-card w-full min-w-0 p-3.5 sm:p-4 rounded-xl bg-[#f3f8fa] border border-[#d5e4e9] shadow-none gap-2"):
                        heading = headings.get(source.get("sourceId")) or source.get("title")
                        if heading:
                            ui.label(heading).classes("text-sm font-semibold text-slate-900 break-words")
                        ui.label(summary).classes("answer-body text-slate-900 whitespace-pre-line break-words w-full min-w-0")
                        self._render_news_source_link(source)
                else:
                    with ui.element("li" if layout == "list" else "p").classes("answer-body news-summary-item text-slate-900 min-w-0 break-words"):
                        name = source.get("companyName")
                        if len(companies) > 1 and name and name not in summary:
                            ui.html(escape(f"{name} · "), tag="strong").classes("font-semibold")
                        ui.html(escape(summary), tag="span")
                        self._render_news_source_link(source)
        if coverage_note:
            ui.label(coverage_note).classes("answer-body text-slate-600 break-words w-full")

    def _render_news_source_link(self, source: dict) -> None:
        publisher = str(source.get("publisher") or "기사 출처").removesuffix(" (뉴스 요약)")
        date = source.get("date")
        source_label = f"{publisher} · {date}" if date else publisher
        source_button = ui.button(source_label, icon="link", on_click=lambda _, value=source: self.on_open_source(value))
        source_button.props("flat dense no-caps").classes("text-xs font-medium text-teal-800 px-1 ml-1 align-baseline")
        if source.get("title"):
            source_button.tooltip(source["title"])

    def _render_performance(self, results: Dict[str, Any], *, label: str) -> None:
        with ui.column().classes("annual-results w-full min-w-0 gap-3"):
            if context := results.get("context"):
                ui.label(context).classes("text-xs font-medium text-slate-600")
            ui.label(results["headline"]).classes("text-base sm:text-lg font-semibold text-slate-900 leading-relaxed")
            if rows := results.get("rows"):
                columns = results["columns"]
                with ui.element("div").classes("w-full min-w-0 overflow-x-auto rounded-xl border border-slate-200"):
                    table = ui.element("table").classes(
                        "w-full table-fixed border-collapse text-xs sm:text-sm"
                    ).props(f'aria-label="{label} 비교"')
                    if len(columns) > 4:
                        table.style(f"min-width: {len(columns) * 94}px")
                    with table:
                        with ui.element("thead").classes("bg-slate-50 text-slate-600"):
                            with ui.element("tr"):
                                for i, label in enumerate(columns):
                                    align = "text-left" if i == 0 else "text-right"
                                    with ui.element("th").props("scope=col").classes(
                                        f"px-2 sm:px-4 py-3 align-middle font-medium {align}"
                                    ):
                                        ui.label(label).classes("block break-keep")
                        with ui.element("tbody"):
                            for row in rows:
                                with ui.element("tr").classes("border-t border-slate-100"):
                                    with ui.element("th").props("scope=row").classes(
                                        "text-left px-2 sm:px-4 py-3 font-medium text-slate-700"
                                    ):
                                        ui.label(row[0]).classes("block break-keep")
                                    for value in row[1:]:
                                        with ui.element("td").classes(
                                            "text-right px-2 sm:px-4 py-3 text-slate-900 tabular-nums"
                                        ):
                                            ui.label(value).classes("block break-keep [overflow-wrap:anywhere]")
            if explanation := results.get("interpretation"):
                ui.label(explanation).classes("text-sm text-slate-800 leading-relaxed")
            if note := results.get("basisNote"):
                ui.label(note).classes("text-xs text-slate-600 leading-relaxed")
            if missing := results.get("missingNote"):
                ui.label(missing).classes("text-sm text-slate-700 leading-relaxed")

    def _render_market_summary(self, summary: Dict[str, Any]) -> None:
        with ui.card().classes("market-brief-card w-full p-4 sm:p-6 rounded-2xl bg-white border border-slate-200 shadow-none my-2 gap-3"):
            ui.label(summary.get("title", "국내 증시 주요 이슈")).classes("text-xl font-bold text-slate-900")
            if (compact_lines := summary.get("compactLines")) is not None:
                for line in compact_lines:
                    ui.label(line).classes("answer-body text-slate-800 break-keep")
                render_market_links(summary.get("compactSources", summary["sources"]))
            else:
                if summary.get("metrics"):
                    ui.label(summary["metrics"]).classes(
                        "text-sm font-medium text-slate-600 whitespace-pre-line tabular-nums"
                    )
                for line in summary.get("lines", []):  # Earlier saved summaries.
                    ui.label(line).classes("answer-body text-slate-800 break-keep")
                render_market_links(summary["sources"])
                if summary.get("lead"):
                    ui.label(summary["lead"]).classes("answer-body text-slate-600")
                if not summary.get("compactRepeat"):
                    for issue in summary.get("issues", []):
                        render_market_issue(issue, framed=True)
            if summary.get("sourcesOnly"):
                return
            with ui.row().classes("w-full items-center flex-wrap gap-2 pt-3 border-t border-slate-100"):
                ui.label("세계 증시 브리핑도 알려드릴까요?").classes("text-sm text-slate-600")
                ui.button(
                    "세계 증시 브리핑 보기",
                    icon="chat_bubble_outline",
                    on_click=lambda: self.send_prompt(WORLD_BRIEF_PROMPT),
                ).props("outline dense no-caps").classes(
                    "text-xs rounded-full px-3 py-1 text-teal-700 hover:bg-teal-50"
                )

    def _render_market_brief(self, brief: Dict[str, Any]) -> None:
        with ui.card().classes("market-brief-card w-full p-4 sm:p-6 rounded-2xl bg-white border border-slate-200 shadow-none my-2 gap-4"):
            ui.label(brief.get("title", "세계 증시 브리핑")).classes("text-xl font-bold text-slate-900")
            if brief["lead"]:
                ui.label(brief["lead"]).classes("answer-body text-slate-600")
            render_market_links(brief.get("sources", []))
            for issue in brief["issues"]:
                render_market_issue(issue)
