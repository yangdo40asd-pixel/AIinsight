"""Regression tests for the plan08 review fixes.

These cover the real NiceGUI 3.19 upload event, browser session identity,
attachment intent, Groq document summary, session-scoped result/export,
unknown conversation ids, and the smaller UX fixes.
"""
from __future__ import annotations

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from backend.llm.answer_validation import validate_generated_answer
from backend.llm.groq_engine import build_evidence_prompt
from backend.services.documents.attachment_service import (
    DOCUMENT_SUMMARY_UNAVAILABLE,
    is_document_summary_intent,
    read_upload_event_bytes,
    text_upload_limits,
    truncation_chip_suffix,
    validate_and_decode_attachment,
)
from backend.services.chat.browser_session import resolve_browser_session_id
from backend.services.chat.orchestrator import process_chat_message
from db.repositories import UnknownConversationError, analysis_result_repo, conversation_repo
from frontend.components.chat_view import ChatViewController, direct_file_input_click_js
from frontend.components.history_drawer import HISTORY_DRAWER_WIDTH_PX, HistoryDrawerController
from nicegui.elements.upload_files import SmallFileUpload
from nicegui.events import UploadEventArguments
from tests.integration.test_plan08_attachments import _mock_market_snapshot

ROOT = Path(__file__).resolve().parents[2]


class _El:
    def __init__(self) -> None:
        self.value = ""
        self.handlers = []

    def classes(self, *_args, **_kwargs):
        return self

    def props(self, *_args, **_kwargs):
        return self

    def style(self, *_args, **_kwargs):
        return self

    def on(self, *args, **kwargs):
        self.handlers.append((args, kwargs))
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class _FakeUI:
    def __init__(self) -> None:
        self.inputs = []
        self.buttons = []

    def column(self, *_args, **_kwargs):
        return _El()

    def row(self, *_args, **_kwargs):
        return _El()

    def element(self, *_args, **_kwargs):
        return _El()

    def card(self):
        return _El()

    def icon(self, *_args, **_kwargs):
        return _El()

    def label(self, *_args, **_kwargs):
        return _El()

    def button(self, *_args, **_kwargs):
        button = _El()
        self.buttons.append(button)
        return button

    def input(self, *_args, **_kwargs):
        field = _El()
        self.inputs.append(field)
        return field


def _chat() -> ChatViewController:
    return ChatViewController(on_open_canvas=lambda *_a: None, on_open_source=lambda *_a: None)


class Plan08ReviewFixTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_upload_event_has_file_not_top_level_content(self) -> None:
        payload = "첨부 본문 ABC\n둘째 줄".encode("utf-8")
        event = UploadEventArguments(
            sender=None,
            client=None,
            file=SmallFileUpload("note.txt", "text/plain", payload),
        )
        self.assertIsNone(getattr(event, "content", None))
        self.assertIsNone(getattr(event, "name", None))
        legacy = getattr(event, "content", None)
        legacy_bytes = legacy.read() if hasattr(legacy, "read") else b""
        self.assertEqual(legacy_bytes, b"")

        name, raw = await read_upload_event_bytes(event)
        self.assertEqual(name, "note.txt")
        self.assertEqual(raw, payload)
        chat = _chat()
        added = chat.add_uploaded_attachment(name, raw)
        self.assertTrue(added["ok"])
        self.assertIn("첨부 본문 ABC", chat.pending_attachments[0]["text"])

        limits = text_upload_limits()
        self.assertEqual(limits["max_files"], 3)
        self.assertEqual(limits["max_file_size"], 200 * 1024)
        self.assertEqual(limits["max_total_size"], 200 * 1024 * 3)

    def test_file_picker_clicks_the_input_in_the_user_gesture(self) -> None:
        script = direct_file_input_click_js(21)
        self.assertIn("getHtmlElement(21)", script)
        self.assertIn('input[type="file"]', script)
        self.assertIn(".click()", script)
        self.assertNotIn("pickFiles", script)
        self.assertIn("getHtmlElement(null)", direct_file_input_click_js(None))

    def test_browser_session_id_survives_a_new_mapping_read(self) -> None:
        store: dict[str, object] = {}
        first = resolve_browser_session_id(store)
        second = resolve_browser_session_id(store)
        self.assertEqual(first, second)
        self.assertTrue(first.startswith("sess-"))
        self.assertEqual(store["conversation_session_id"], first)
        self.assertNotEqual(resolve_browser_session_id({}), first)
        replaced = {"conversation_session_id": "sess-client-reload"}
        minted = resolve_browser_session_id(replaced)
        self.assertNotEqual(minted, "sess-client-reload")
        self.assertEqual(replaced["conversation_session_id"], minted)

    def test_nicegui_uses_browser_storage_and_drops_the_preview_server(self) -> None:
        boot_source = (ROOT / "main.py").read_text(encoding="utf-8")
        page_source = (ROOT / "frontend" / "pages" / "chat_page.py").read_text(encoding="utf-8")
        self.assertIn("register_chat_page(report_store)", boot_source)
        self.assertIn("storage_secret=_BROWSER_STORAGE_SECRET", boot_source)
        self.assertIn("resolve_browser_session_id", page_source)
        self.assertIn("read_upload_event_bytes", page_source)
        self.assertIn("direct_file_input_click_js", page_source)
        self.assertIn("attachment-uploader-host", page_source)
        self.assertIn("on_before_open=canvas_ctrl.close", page_source)
        self.assertNotIn('run_method("pickFiles")', page_source)
        self.assertNotIn('.classes("hidden")', page_source)
        for source in (boot_source, page_source):
            self.assertNotIn("sess-{client", source)
            self.assertNotIn("_run_stdlib_preview_server", source)
            self.assertNotIn("BaseHTTPRequestHandler", source)
            self.assertNotIn("cdn.tailwindcss.com", source)

    def test_attachment_does_not_replace_theme_or_term_intent(self) -> None:
        note = [{"filename": "memo.txt", "text": "삼성전자 실적 메모"}]
        self.assertFalse(is_document_summary_intent("HBM 설명해줘", note))
        self.assertFalse(is_document_summary_intent("반도체 관련주 정리해줘", note))
        self.assertFalse(is_document_summary_intent("이 메모를 참고해서 HBM 설명해줘", note))
        self.assertFalse(is_document_summary_intent("이 메모를 참고해서 삼성전자 실적을 설명해줘", note))
        self.assertTrue(is_document_summary_intent("이 메모 핵심만 요약해줘", note))
        self.assertTrue(is_document_summary_intent("이 문서 요약해줘", note))
        self.assertTrue(is_document_summary_intent("요약해줘", note))
        self.assertTrue(is_document_summary_intent("", note))
        self.assertFalse(is_document_summary_intent("HBM 설명해줘", []))

    async def test_term_question_with_attachment_keeps_glossary_and_names_the_file(self) -> None:
        memo = "실험 메모 첫 문장입니다.\n원문둘째줄_저장금지_6621".encode("utf-8")
        resp = await process_chat_message(
            "HBM 설명해줘",
            session_id="sess-review-hbm",
            attachments=[{"filename": "hbm_note.txt", "contentBytes": memo}],
        )
        self.assertEqual(resp["message"]["intent"], "concept")
        self.assertTrue(resp["message"]["content"].startswith("HBM(고대역폭 메모리"))
        self.assertIn("hbm_note.txt", resp["message"]["content"])
        self.assertIn("첨부 문서 참고", resp["message"]["content"])
        self.assertNotIn("주요 내용을 정리해 드립니다", resp["message"]["content"])
        stored = str(conversation_repo._conversations[resp["conversationId"]])
        self.assertNotIn("원문둘째줄_저장금지_6621", stored)

    async def test_theme_question_with_attachment_stays_explore(self) -> None:
        async def _plan(*_args, **_kwargs):
            return {
                "theme": {"id": "semiconductor", "name": "AI 반도체"},
                "companies": [
                    {"id": "samsung-elec", "name": "삼성전자"},
                    {"id": "sk-hynix", "name": "SK하이닉스"},
                ],
                "financials": [],
                "news": [],
                "sources": [],
                "liveQuotes": {},
                "isLive": False,
            }

        with patch("backend.services.chat.orchestrator.plan_evidence", new=_plan):
            resp = await process_chat_message(
                "반도체 관련주 정리해줘",
                session_id="sess-review-theme",
                attachments=[{"filename": "theme.txt", "contentBytes": "메모".encode("utf-8")}],
            )
        self.assertEqual(resp["message"]["intent"], "explore")
        self.assertFalse(resp["message"].get("error"))

    async def test_document_summary_uses_groq_and_falls_back_without_a_line_stitch(self) -> None:
        body = "첫 줄 일정\n둘째 줄 예산\n셋째 줄 담당\n넷째 줄 고유문장_문서요약_8844"
        seen: dict = {}

        async def _capture(**kwargs):
            seen["text"] = kwargs["evidence"]["_turnAttachments"][0]["text"]
            seen["only"] = kwargs["evidence"].get("_documentSummaryOnly")
            return None

        with patch("backend.services.chat.orchestrator.generate_response", new=_capture):
            resp = await process_chat_message(
                "이 문서 요약해줘",
                session_id="sess-review-doc",
                attachments=[{"filename": "long.txt", "contentBytes": body.encode("utf-8")}],
            )
        self.assertEqual(resp["message"]["content"], DOCUMENT_SUMMARY_UNAVAILABLE)
        self.assertNotIn("고유문장_문서요약_8844", resp["message"]["content"])
        self.assertNotIn("주요 내용을 정리해 드립니다", resp["message"]["content"])
        self.assertTrue(seen["only"])
        self.assertIn("고유문장_문서요약_8844", seen["text"])
        prompt = build_evidence_prompt(
            "이 문서 요약해줘",
            "general",
            False,
            {"_documentSummaryOnly": True, "_turnAttachments": [{"filename": "long.txt", "text": body}]},
        )
        self.assertIn("고유문장_문서요약_8844", prompt)
        self.assertIn("요약", prompt)

    def test_concept_prompt_includes_attachment_text(self) -> None:
        prompt = build_evidence_prompt(
            "양자컴퓨터가 뭐야?",
            "concept",
            False,
            {"_turnAttachments": [{"filename": "q.txt", "text": "고유문장_첨부본문_7781 발열과 적층."}]},
        )
        self.assertIn("고유문장_첨부본문_7781", prompt)
        self.assertIn("양자컴퓨터가 뭐야?", prompt)

    async def test_unknown_concept_with_attachment_still_reaches_groq(self) -> None:
        seen: dict = {}

        async def _capture(**kwargs):
            seen["intent"] = kwargs["intent"]
            seen["text"] = kwargs["evidence"]["_turnAttachments"][0]["text"]
            return {"text": "양자컴퓨터는 큐비트로 연산하는 컴퓨터입니다.", "model": "m", "mode": "groq"}

        with patch("backend.services.chat.orchestrator.generate_response", new=_capture):
            resp = await process_chat_message(
                "양자컴퓨터가 뭐야?",
                session_id="sess-review-quantum",
                attachments=[{"filename": "q.txt", "contentBytes": "고유메모_양자_2201".encode("utf-8")}],
            )
        self.assertEqual(resp["message"]["intent"], "concept")
        self.assertEqual(seen["intent"], "concept")
        self.assertIn("고유메모_양자_2201", seen["text"])
        self.assertIn("양자컴퓨터는 큐비트", resp["message"]["content"])

    def test_attachment_numbers_do_not_approve_company_analysis(self) -> None:
        company = {
            "companies": [{"id": "samsung-elec", "name": "삼성전자"}],
            "financials": [{"companyId": "samsung-elec", "revenueFormatted": "300조 8,709억"}],
            "_turnAttachmentTexts": ["내부 추정 영업이익 9,999억"],
        }
        reasons = validate_generated_answer("삼성전자 영업이익은 9,999억입니다.", company)
        self.assertTrue(any(item.startswith("unsupported_quantity:") for item in reasons), reasons)

        leaked = {
            "companies": [],
            "_turnAttachmentTexts": ["프로젝트 예산은 12억 원입니다."],
        }
        leaked_reasons = validate_generated_answer("예산은 12억 원입니다.", leaked)
        self.assertTrue(any(item.startswith("unsupported_quantity:") for item in leaked_reasons), leaked_reasons)

        document = {
            "companies": [],
            "_documentSummaryOnly": True,
            "_turnAttachmentTexts": ["프로젝트 예산은 12억 원입니다."],
        }
        allowed = validate_generated_answer("첨부 문서는 예산 12억 원을 적고 있습니다.", document)
        self.assertFalse(any(item.startswith("unsupported_quantity:") for item in allowed), allowed)
        invented = validate_generated_answer("첨부 문서는 예산 9,999억을 적고 있습니다.", document)
        self.assertTrue(any(item.startswith("unsupported_quantity:") for item in invented), invented)

    def test_truncation_notice_uses_the_remaining_budget(self) -> None:
        first = validate_and_decode_attachment("a.txt", ("가" * 6000).encode("utf-8"))
        middle = validate_and_decode_attachment(
            "b.txt",
            ("나" * 4500).encode("utf-8"),
            current_count=1,
            current_total_chars=first["attachment"]["charCount"],
        )
        self.assertTrue(first["ok"] and middle["ok"])
        used = first["attachment"]["charCount"] + middle["attachment"]["charCount"]
        self.assertEqual(used, 10500)
        second = validate_and_decode_attachment(
            "c.txt",
            ("다" * 2000).encode("utf-8"),
            current_count=2,
            current_total_chars=used,
        )
        self.assertTrue(second["ok"])
        notice = second["attachment"]["scopeNotice"]
        self.assertIn("1,500자", notice)
        self.assertNotIn("6,000자", notice)
        self.assertEqual(second["attachment"]["appliedCharLimit"], 1500)
        self.assertIn("1,500자", truncation_chip_suffix(second["attachment"]))

    def test_landing_draft_survives_attachment_rerender(self) -> None:
        chat = _chat()
        chat.landing_input_field = SimpleNamespace(value="이미 입력한 HBM 질문")
        chat.stream_box = None
        chat.render_stream()
        self.assertEqual(chat._landing_draft, "이미 입력한 HBM 질문")

        fake = _FakeUI()
        chat.file_uploader = SimpleNamespace(id=7)
        chat.pending_attachments = []
        with patch("frontend.components.chat_view.ui", fake):
            chat._render_landing_hero()
        self.assertEqual(fake.inputs[0].value, "이미 입력한 HBM 질문")
        script = fake.buttons[0].handlers[0][1]["js_handler"]
        self.assertIn('input[type="file"]', script)
        self.assertNotIn("pickFiles", script)

    def test_history_open_closes_canvas_and_uses_a_fixed_width(self) -> None:
        closed = []
        drawer = HistoryDrawerController(
            session_id="sess-review-drawer",
            on_select_conversation=lambda _cid: None,
            on_before_open=lambda: closed.append("canvas"),
        )
        drawer.open()
        self.assertEqual(closed, ["canvas"])
        self.assertTrue(drawer.is_open)
        self.assertEqual(HISTORY_DRAWER_WIDTH_PX, 288)
        source = (ROOT / "frontend/components/history_drawer.py").read_text(encoding="utf-8")
        self.assertIn('f"width={HISTORY_DRAWER_WIDTH_PX}"', source)
        self.assertNotIn("w-72", source)

    async def test_unknown_conversation_is_not_created(self) -> None:
        missing = "conv-does-not-exist-review"
        with self.assertRaises(UnknownConversationError):
            await conversation_repo.get_or_create_conversation(missing, session_id="sess-review-missing")
        self.assertNotIn(missing, conversation_repo._conversations)
        resp = await process_chat_message("안녕", conversation_id=missing, session_id="sess-review-missing")
        self.assertTrue(resp.get("notFound"))
        self.assertNotIn(missing, conversation_repo._conversations)

    async def test_result_and_export_require_a_session(self) -> None:
        from fastapi.testclient import TestClient
        from backend.app import app

        self.assertIsNotNone(app)
        with patch(
            "backend.services.finance.financial_service.fetch_live_market_data",
            side_effect=_mock_market_snapshot,
        ):
            created = await process_chat_message(
                "삼성전자 실적 알려줘",
                session_id="sess-review-export",
            )
        result_id = created["message"]["resultId"]
        self.assertTrue(result_id)
        client = TestClient(app)
        missing = client.get(f"/api/results/{result_id}")
        self.assertEqual(missing.status_code, 400)
        self.assertIn("session_id", missing.json()["detail"])
        wrong = client.get(f"/api/results/{result_id}", params={"session_id": "sess-other"})
        self.assertEqual(wrong.status_code, 404)
        owned = client.get(f"/api/results/{result_id}", params={"sessionId": "sess-review-export"})
        self.assertEqual(owned.status_code, 200)
        self.assertEqual(owned.json()["resultId"], result_id)
        exported = client.get(
            f"/api/export/{result_id}",
            params={"format": "csv", "session_id": "sess-review-export"},
        )
        self.assertEqual(exported.status_code, 200)
        self.assertIn("text/csv", exported.headers["content-type"])
        skipped = client.get(f"/api/export/{result_id}", params={"format": "csv"})
        self.assertEqual(skipped.status_code, 400)
        chat = client.post(
            "/api/chat",
            json={
                "message": "안녕",
                "conversationId": "conv-does-not-exist-api",
                "sessionId": "sess-review-export",
            },
        )
        self.assertEqual(chat.status_code, 404)
        self.assertNotIn("conv-does-not-exist-api", conversation_repo._conversations)
        self.assertIsNotNone(analysis_result_repo.get_for_session(result_id, "sess-review-export"))
