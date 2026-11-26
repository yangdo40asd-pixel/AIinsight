"""
Plan 08 Verification Tests — Logo Home Navigation & Conversation History Sidebar (`tests/test_plan08_conversation_history.py`).
Covers scenarios L01~L02, H01~H08, and checklist items P08-07 ~ P08-11, P08-19, P08-21, P08-22.
"""
from __future__ import annotations
import unittest
from unittest.mock import patch

from backend.services.chat.orchestrator import process_chat_message
from backend.core.time import format_kst_mmdd
from backend.services.chat.conversation_history import compute_conversation_title
from db.repositories import (
    InMemoryAnalysisResultRepository, InMemoryConversationRepository, conversation_repo, analysis_result_repo,
)
from frontend.components.chat_view import ChatViewController
from frontend.components.history_drawer import (
    HistoryDrawerController,
    EMPTY_HISTORY_MESSAGE,
    HISTORY_RETENTION_NOTICE,
    LOADING_SWITCH_NOTICE,
)


async def _mock_market_snapshot(company_id: str, company_name: str = ""):
    rows = [
        {
            "period": "2023",
            "periodType": "annual",
            "basis": "CFS",
            "revenue": 2589355,
            "operatingProfit": 65670,
            "netIncome": 154871,
            "revenue100M": 2589355,
            "operatingProfit100M": 65670,
            "netIncome100M": 154871,
            "operatingMargin": 2.54,
            "revenueFormatted": "258조 9,355억",
            "operatingProfitFormatted": "6조 5,670억",
            "netIncomeFormatted": "15조 4,871억",
        },
        {
            "period": "2024",
            "periodType": "annual",
            "basis": "CFS",
            "revenue": 3008709,
            "operatingProfit": 327260,
            "netIncome": 344514,
            "revenue100M": 3008709,
            "operatingProfit100M": 327260,
            "netIncome100M": 344514,
            "operatingMargin": 10.88,
            "revenueFormatted": "300조 8,709억",
            "operatingProfitFormatted": "32조 7,260억",
            "netIncomeFormatted": "34조 4,514억",
        },
    ]
    return {
        "companyId": company_id,
        "companyName": company_name or company_id,
        "ticker": "005930",
        "currentPrice": "55,000",
        "changePrice": "+1,000",
        "changeRate": "+1.85%",
        "marketCap": "328조 3,000억",
        "foreignRate": "51.20%",
        "per": "12.50배",
        "perDisplay": "12.50배",
        "pbr": "1.10배",
        "eps": "4,400원",
        "bps": "50,000원",
        "roe": "9.10%",
        "operatingMarginLatest": "10.90%",
        "debtRatio": "26.40%",
        "quoteAvailable": True,
        "fetchedAt": "2026.11.09 15:30",
        "financials": rows,
        "annualFinancials": rows,
        "quarterlyFinancials": [],
        "priceHistory": [],
        "news": [],
        "sources": [
            {
                "id": "src-1",
                "sourceId": "src-1",
                "type": "financial",
                "title": "네이버 증권 시세·재무",
                "publisher": "네이버 증권",
                "date": "2026.11.09",
            }
        ],
    }


class TestPlan08ConversationHistory(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        conversation_repo._store.clear()
        conversation_repo._busy_locks.clear()
        analysis_result_repo._store.clear()

    async def test_restore_rehydrates_saved_canvas_and_sources_from_a_minimal_message_row(self) -> None:
        conversations, results = InMemoryConversationRepository(), InMemoryAnalysisResultRepository()
        owner = "restored-browser"
        cid = (await conversations.get_or_create_conversation(session_id=owner))["id"]
        await conversations.append_message(
            cid, {"id": "saved-message", "role": "assistant", "content": "기존 비교 답변", "resultId": "saved-result"},
            session_id=owner,
        )
        result = {"conversationId": cid, "sessionId": owner, "resultId": "saved-result", "intent": "compare",
                  "companies": [{"id": "samsung-elec"}, {"id": "sk-hynix"}], "preferredCanvasTab": "financials",
                  "comparison": {"selection": {"fromPeriod": "2024.12", "toPeriod": "2025.12"}},
                  "sources": [{"sourceId": "financial-evidence"}], "suggestions": [{"text": "세 줄로 요약해줘"}]}
        await results.save_result(result)
        restored = conversations.restore_conversation_for_session(cid, owner, results)
        msg = restored["messages"][0]
        self.assertTrue(msg["canvasAvailable"])
        for key in ("intent", "companies", "preferredCanvasTab", "comparison", "sources", "suggestions"):
            self.assertEqual(msg[key], result[key])
        self.assertEqual(msg["content"], "기존 비교 답변")
        self.assertIsNone(conversations.restore_conversation_for_session(cid, "another-browser", results))

    async def test_h01_h02_h05_h08_drawer_closed_by_default_and_title_rules(self) -> None:
        """
        H01, H02, H05, H08:
        - History drawer is closed by default and shows empty state when no conversations exist.
        - Title rules: explore -> short theme name ('반도체'), analyze/evaluate -> company name ('삼성전자'),
          compare -> '삼성전자·SK하이닉스', concept/general -> first 12 chars.
        - Title is locked on first turn and does not change on follow-up turns.
        - Date label uses KST MM.DD format.
        """
        session_a = "sess-history-a"
        drawer = HistoryDrawerController(
            session_id=session_a,
            on_select_conversation=lambda cid: True,
        )
        self.assertFalse(drawer.is_open, "Drawer must be closed by default (H01)")
        self.assertEqual(drawer.get_items(), [], "Initial history list must be empty (H01)")
        self.assertIn("같은 브라우저 세션", HISTORY_RETENTION_NOTICE)
        self.assertIn("MariaDB", HISTORY_RETENTION_NOTICE)
        self.assertIn("동일한 세션 설정", HISTORY_RETENTION_NOTICE)
        self.assertEqual(EMPTY_HISTORY_MESSAGE, "저장된 대화가 없습니다.")
        self.assertFalse(hasattr(drawer, "on_open_docs"))
        self.assertFalse(hasattr(drawer, "_handle_open_docs"))

        with patch("backend.services.finance.financial_service.fetch_live_market_data", side_effect=_mock_market_snapshot):
            # 1) Explore conversation -> title '반도체'
            r1 = await process_chat_message("반도체 관련주 알려줘", session_id=session_a)
            conv1_id = r1["conversationId"]
            # Follow-up on same conversation must NOT overwrite locked title
            await process_chat_message("삼성전자 현재 주가와 실적 분석해줘", conversation_id=conv1_id, session_id=session_a)

            # 2) Compare conversation -> title '삼성전자·SK하이닉스'
            r2 = await process_chat_message("삼성전자와 SK하이닉스 비교해줘", session_id=session_a)
            conv2_id = r2["conversationId"]

            # 3) Concept conversation -> first 12 chars
            r3 = await process_chat_message("주식할 때 보는 PER·PBR이 뭐야?", session_id=session_a)
            conv3_id = r3["conversationId"]

        items = drawer.get_items()
        self.assertEqual(len(items), 3)
        by_id = {item["id"]: item for item in items}
        self.assertEqual(by_id[conv1_id]["title"], "반도체")
        self.assertEqual(by_id[conv2_id]["title"], "삼성전자·SK하이닉스")
        self.assertEqual(by_id[conv3_id]["title"], "주식할 때 보는 PER")
        for item in items:
            self.assertRegex(item["dateLabel"], r"^\d{2}\.\d{2}$")

    async def test_h03_h04_l01_l02_restore_conversation_and_logo_home_preservation(self) -> None:
        """
        H03, H04, L01, L02, P08-07, P08-10, P08-22:
        - Restoring conversation A restores its messages, context, and resultsById, and follow-up turns continue in A.
        - Clicking Home Logo / New Chat resets active screen to landing state while preserving A and B in history.
        - Restoring a historical conversation does NOT mutate stored analysis_result_repo snapshots.
        """
        session_id = "sess-restore-test"
        canvas_closed = []
        history_closed = []
        chat_ctrl = ChatViewController(
            on_open_canvas=lambda res, tab: None,
            on_open_source=lambda src: None,
            session_id=session_id,
            on_close_canvas=lambda: canvas_closed.append(True),
            on_close_history=lambda: history_closed.append(True),
        )

        with patch("backend.services.finance.financial_service.fetch_live_market_data", side_effect=_mock_market_snapshot):
            # Conversation A: 반도체 탐색
            await chat_ctrl.send_prompt("반도체 관련주 알려줘")
            conv_a_id = chat_ctrl.conversation_id
            self.assertIsNotNone(conv_a_id)
            res_a_ids = list(chat_ctrl.results_by_id.keys())
            self.assertTrue(res_a_ids)
            saved_res_before = dict(await analysis_result_repo.get_result(res_a_ids[0]) or {})

            # L01: Click Logo / New Chat -> resets active view to landing state, preserves conversation A in repo
            chat_ctrl.reset_chat()
            self.assertIsNone(chat_ctrl.conversation_id)
            self.assertEqual(chat_ctrl.messages, [])
            self.assertTrue(canvas_closed)
            self.assertTrue(history_closed)

            # L02: Clicking Logo again on landing screen is idempotent
            chat_ctrl.reset_chat()
            self.assertIsNone(chat_ctrl.conversation_id)
            self.assertEqual(chat_ctrl.messages, [])

            # Conversation B: 삼성전자 분석
            await chat_ctrl.send_prompt("삼성전자 현재 주가와 실적 분석해줘")
            conv_b_id = chat_ctrl.conversation_id
            self.assertIsNotNone(conv_b_id)
            self.assertNotEqual(conv_a_id, conv_b_id)

            # H04: Both A and B exist in session history
            hist_items = conversation_repo.list_conversations_for_session(session_id)
            self.assertEqual({item["id"] for item in hist_items}, {conv_a_id, conv_b_id})

            # H03: Restore Conversation A
            restored_ok = chat_ctrl.restore_conversation(conv_a_id)
            self.assertTrue(restored_ok)
            self.assertEqual(chat_ctrl.conversation_id, conv_a_id)
            self.assertEqual(chat_ctrl.context.get("themeId"), "semiconductor")
            self.assertIn(res_a_ids[0], chat_ctrl.results_by_id)

            # Stored result snapshot in analysis_result_repo is unmutated
            saved_res_after = dict(await analysis_result_repo.get_result(res_a_ids[0]) or {})
            self.assertEqual(saved_res_before.get("resultId"), saved_res_after.get("resultId"))
            self.assertEqual(saved_res_before.get("question"), saved_res_after.get("question"))

            # Follow-up question after restoring Conversation A continues in Conversation A
            await chat_ctrl.send_prompt("이거 말고 더 없어?")
            self.assertEqual(chat_ctrl.conversation_id, conv_a_id)
            self.assertEqual(len(chat_ctrl.messages), 4)

    async def test_h06_session_isolation_blocks_other_session_access(self) -> None:
        """
        H06, P08-21:
        - Session B cannot list, restore, append to, or fetch results from Session A's conversation.
        """
        sess_a = "sess-owner-a"
        sess_b = "sess-intruder-b"
        with patch("backend.services.finance.financial_service.fetch_live_market_data", side_effect=_mock_market_snapshot):
            resp_a = await process_chat_message("삼성전자 현재 주가와 실적 분석해줘", session_id=sess_a)
        conv_a_id = resp_a["conversationId"]
        res_a_id = resp_a["message"]["resultId"]

        # Session B list is empty
        self.assertEqual(conversation_repo.list_conversations_for_session(sess_b), [])
        # Session B cannot restore Session A's conversation
        self.assertIsNone(conversation_repo.restore_conversation_for_session(conv_a_id, sess_b))
        # Session B cannot post to Session A's conversationId
        resp_forbidden = await process_chat_message(
            "더 자세히 설명해줘", conversation_id=conv_a_id, session_id=sess_b
        )
        self.assertTrue(resp_forbidden.get("forbidden"))
        # Session B cannot read Session A's resultId via session-scoped getter
        self.assertIsNone(analysis_result_repo.get_for_session(res_a_id, sess_b))
        self.assertIsNotNone(analysis_result_repo.get_for_session(res_a_id, sess_a))

    async def test_h07_concurrent_lock_and_loading_switch_guard(self) -> None:
        """
        H07, P08-19:
        - While a conversation lock is held, concurrent process_chat_message returns busy=True.
        - While chat_ctrl.is_loading is True, HistoryDrawerController blocks switching and sets LOADING_SWITCH_NOTICE.
        """
        sess = "sess-lock-test"
        conv = await conversation_repo.get_or_create_conversation(None, session_id=sess)
        cid = conv["id"]

        acquired = conversation_repo.try_acquire_conversation_lock(cid)
        self.assertTrue(acquired)
        try:
            busy_resp = await process_chat_message("반도체가 뭐야?", conversation_id=cid, session_id=sess)
            self.assertTrue(busy_resp.get("busy"))
            self.assertIn("기다려", busy_resp.get("error", ""))
        finally:
            conversation_repo.release_conversation_lock(cid)

        # Drawer switch guard while loading
        drawer = HistoryDrawerController(
            session_id=sess,
            on_select_conversation=lambda _: True,
            is_loading=lambda: True,
        )
        switched = drawer.select_conversation(cid)
        self.assertFalse(switched)
        self.assertEqual(drawer.status_notice, LOADING_SWITCH_NOTICE)


if __name__ == "__main__":
    unittest.main()
