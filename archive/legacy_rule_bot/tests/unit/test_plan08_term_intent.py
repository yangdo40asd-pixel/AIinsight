"""
Plan 08 Step 1 Verification Tests (`tests/test_plan08_term_intent.py`).
Covers T01~T27 (P08-01 ~ P08-06, P08-16 ~ P08-18):
- Term definitions (`반도체가 뭐야?`, `HBM이 뭐야?`, `2차전지가 뭐야?`, `ESS가 뭐야?`, `파운드리가 뭐야?`, `전고체가 뭐야?`, `로봇이 뭐야?`, `휴머노이드가 뭐야?`, `전력 인프라가 뭐야?`, `변압기가 뭐야?`) answer with verified meaning first without stock lookup or cards.
- Concept comparisons (`반도체랑 2차전지 차이가 뭐야?`, `PER과 PBR 차이가 뭐야?`, `메모리와 파운드리 차이가 뭐야?`) compare the two concepts without triggering company comparison.
- Preserves existing theme exploration (`반도체 관련주 알려줘`), company comparison (`삼성전자와 SK하이닉스 실적 비교해줘`), broad theme (`요즘 테마가 뭐야?`), data source (`자료 출처가 뭐야?`), and financial indicator explanations (`PER이 뭐야?`).
- Separates proposal (`pendingAction`) and one-shot execution (`응`, `네 알려줘`), keeping original input in message history while using `effectiveMessage` for lookup/generation/result.
- Short rejection/acknowledgment (`아니`, `괜찮아`, or `응` without proposal) never triggers stock evaluation or Groq call.
- Unregistered general terms (`양자컴퓨터가 뭐야?`) never return false PER explanations; use Groq when available and return honest unavailable guidance when Groq fails.
"""
from __future__ import annotations
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from db.repositories import conversation_repo
from backend.services.chat.context_resolver import resolve_context
from backend.services.chat.orchestrator import process_chat_message, synthesize_dynamic_financial_answer
from frontend.components.chat_view import ChatViewController


class Plan08TermIntentTests(unittest.IsolatedAsyncioTestCase):
    async def test_t01_to_t04_t18_industry_term_definitions_and_paraphrases_no_stock_lookup(self) -> None:
        """P08-01, P08-03, P08-05: Term questions explain meaning first without stock cards, quotes, or sources."""
        term_queries = [
            ("반도체가 뭐야?", "semiconductor", "반도체는 조건에 따라 전기가 흐르는 정도를 조절할 수 있는 물질입니다."),
            ("HBM이 뭐야?", "hbm", "HBM(고대역폭 메모리"),
            ("2차전지가 뭐야?", "secondary-battery", "2차전지(이차전지)는"),
            ("ESS가 뭐야?", "ess", "ESS(에너지저장장치"),
            ("파운드리 뜻 알려줘", "foundry", "파운드리(Foundry)는"),
            ("전고체 배터리 개념 설명해줘", "solid-state-battery", "전고체 배터리는"),
            ("휴머노이드란?", "humanoid", "휴머노이드(Humanoid)는"),
            ("변압기가 뭔가요?", "transformer", "변압기(Transformer)는"),
        ]
        with patch("backend.services.finance.financial_service.fetch_live_market_data", new_callable=AsyncMock) as mock_fetch:
            for query, expected_key, expected_prefix in term_queries:
                with self.subTest(query=query):
                    resp = await process_chat_message(query)
                    msg = resp["message"]
                    self.assertEqual(msg["intent"], "concept")
                    self.assertEqual(msg["companies"], [])
                    self.assertEqual(msg["liveQuotes"], {})
                    self.assertEqual(msg["sources"], [])
                    self.assertFalse(msg["canvasAvailable"])
                    self.assertTrue(msg["content"].startswith(expected_prefix), msg["content"])
                    self.assertIn("상장기업도 살펴볼까요?", msg["content"])
                    self.assertEqual(resp["context"].get("conceptKey"), expected_key)
                    self.assertIsNotNone(resp["context"].get("pendingAction"))
            mock_fetch.assert_not_called()

    async def test_t05_to_t09_t16_t17_t21_t22_preserve_existing_paths_and_concept_comparisons(self) -> None:
        """P08-02, P08-04, P08-16: Preserve explore, company compare, PER, broad_theme, data source, and handle concept comparisons."""
        # 1. Explicit stock exploration
        r_exp = resolve_context("반도체 관련주 알려줘", {"companyIds": [], "intent": "explore"})
        self.assertEqual(r_exp["intent"], "explore")
        self.assertEqual(r_exp["targetThemeId"], "semiconductor")
        self.assertTrue(len(r_exp["targetCompanyIds"]) >= 2)

        # 2. Explicit company financial comparison
        r_comp = resolve_context("삼성전자와 SK하이닉스 실적 비교해줘", {"companyIds": [], "intent": "explore"})
        self.assertEqual(r_comp["intent"], "compare")
        self.assertEqual(r_comp["targetCompanyIds"], ["samsung-elec", "sk-hynix"])

        # 3. Industry concept comparison ('반도체랑 2차전지 차이가 뭐야?')
        resp_ind_diff = await process_chat_message("반도체랑 2차전지 차이가 뭐야?")
        msg_ind = resp_ind_diff["message"]
        self.assertEqual(msg_ind["intent"], "concept")
        self.assertEqual(msg_ind["companies"], [])
        self.assertIn("정보를 처리하거나 저장", msg_ind["content"])
        self.assertIn("충전한 전기 에너지를 저장", msg_ind["content"])

        # 4. Financial metric comparison ('PER과 PBR 차이가 뭐야?')
        resp_fin_diff = await process_chat_message("PER과 PBR 차이가 뭐야?")
        msg_fin = resp_fin_diff["message"]
        self.assertEqual(msg_fin["intent"], "concept")
        self.assertEqual(msg_fin["companies"], [])
        self.assertIn("이익", msg_fin["content"])
        self.assertIn("순자산", msg_fin["content"])

        # 5. Broad theme overview ('요즘 테마가 뭐야?')
        resp_broad = await process_chat_message("요즘 테마가 뭐야?")
        self.assertEqual(resp_broad["message"]["intent"], "broad_theme")

        # 6. Data source meta question ('자료 출처가 뭐야?')
        resp_src = await process_chat_message("자료 출처가 뭐야?")
        self.assertEqual(resp_src["message"]["intent"], "general")
        self.assertIn("네이버 증권", resp_src["message"]["content"])

        # 7. Existing PER question preserved
        resp_per = await process_chat_message("PER이 뭐야?")
        self.assertEqual(resp_per["message"]["intent"], "concept")
        self.assertTrue(resp_per["message"]["content"].startswith("PER(주가수익비율)은"))
        self.assertIn("같은 업종", resp_per["message"]["content"])
        self.assertIn("적자", resp_per["message"]["content"])
        self.assertEqual(resp_per["message"]["companies"], [])

    async def test_t10_to_t15_t19_t20_pending_action_one_shot_and_short_responses(self) -> None:
        """P08-06, P08-17: Pending proposal executes once on '응', separates original vs effective message, and declines cleanly on '아니'/'괜찮아'."""
        # Turn 1: Ask '반도체가 뭐야?' -> sets pendingAction
        r1 = await process_chat_message("반도체가 뭐야?")
        conv_id = r1["conversationId"]
        self.assertIsNotNone(r1["context"].get("pendingAction"))

        # Turn 2: Accept with '응' -> executes explore using effectiveMessage while keeping '응' as user message
        r2 = await process_chat_message("응", conversation_id=conv_id)
        self.assertEqual(r2["message"]["intent"], "explore")
        self.assertEqual(r2["message"]["originalQuestion"], "응")
        self.assertEqual(r2["message"]["effectiveQuestion"], "반도체 관련 대표 기업 알려줘")
        self.assertEqual(r2["message"]["question"], "반도체 관련 대표 기업 알려줘")
        self.assertIsNone(r2["context"].get("pendingAction"))
        self.assertTrue(len(r2["message"]["companies"]) >= 2)

        # Turn 3: Sending '응' again after proposal is already consumed -> does NOT re-run explore or Groq
        with patch("backend.services.chat.orchestrator.plan_evidence", new_callable=AsyncMock) as mock_plan, \
             patch("backend.services.chat.orchestrator.generate_response", new_callable=AsyncMock) as mock_groq:
            mock_plan.return_value = {"companies": [], "liveQuotes": {}, "sources": []}
            r3 = await process_chat_message("응", conversation_id=conv_id)
            self.assertEqual(r3["message"]["intent"], "general")
            self.assertEqual(r3["message"]["companies"], [])
            mock_groq.assert_not_called()

        # Turn 4: After explore, saying '괜찮아' -> short ack, NEVER 'evaluate'
        r4 = await process_chat_message("괜찮아", conversation_id=conv_id)
        self.assertEqual(r4["message"]["intent"], "general")
        self.assertEqual(r4["message"]["companies"], [])

        # Separate conversation: Decline proposal with '아니'
        r_decl_1 = await process_chat_message("HBM이 뭐야?")
        r_decl_2 = await process_chat_message("아니", conversation_id=r_decl_1["conversationId"])
        self.assertEqual(r_decl_2["message"]["intent"], "general")
        self.assertEqual(r_decl_2["message"]["companies"], [])
        self.assertIsNone(r_decl_2["context"].get("pendingAction"))

        # '오케이' accepts a one-turn proposal the same way '응' does, and the transcript keeps the short reply.
        r_ok_1 = await process_chat_message("반도체가 뭐야?")
        r_ok_2 = await process_chat_message("오케이", conversation_id=r_ok_1["conversationId"])
        self.assertEqual(r_ok_2["message"]["intent"], "explore")
        self.assertEqual(r_ok_2["message"]["originalQuestion"], "오케이")
        self.assertEqual(r_ok_2["message"]["effectiveQuestion"], "반도체 관련 대표 기업 알려줘")
        stored_ok = conversation_repo._conversations[r_ok_1["conversationId"]]
        user_turns = [m for m in stored_ok["messages"] if m.get("role") == "user"]
        self.assertEqual(user_turns[-1]["content"], "오케이")
        self.assertIsNone(r_ok_2["context"].get("pendingAction"))

        # Without a pending proposal, '오케이' stays a short greeting and does not start exploration.
        r_ok_plain = await process_chat_message("오케이")
        self.assertEqual(r_ok_plain["message"]["intent"], "general")
        self.assertEqual(r_ok_plain["message"]["companies"], [])

        # Separate conversation: Override proposal with '아니 삼성전자 분석해줘'
        r_ovr_1 = await process_chat_message("반도체가 뭐야?")
        res_ctx = resolve_context("아니 삼성전자 분석해줘", r_ovr_1["context"])
        self.assertEqual(res_ctx["intent"], "analyze")
        self.assertEqual(res_ctx["targetCompanyIds"], ["samsung-elec"])
        self.assertIsNone(res_ctx["nextContext"].get("pendingAction"))

    async def test_t23_to_t27_unregistered_term_no_per_fallback_and_deep_dive_context(self) -> None:
        """P08-04, P08-16, P08-18: Unregistered term ('양자컴퓨터가 뭐야?') uses Groq or honest fallback, never PER; '더 자세히 설명해줘' preserves context."""
        # 1. Unregistered term when Groq fails/disconnected -> honest fallback, never PER
        with patch("backend.services.chat.orchestrator.generate_response", new_callable=AsyncMock, return_value=None):
            r_unreg = await process_chat_message("양자컴퓨터가 뭐야?")
            msg_unreg = r_unreg["message"]
            self.assertEqual(msg_unreg["intent"], "concept")
            self.assertNotIn("PER", msg_unreg["content"])
            self.assertIn("지금은 이 용어의 설명을 제공하기 어렵습니다", msg_unreg["content"])

        # 2. Unregistered term when Groq succeeds -> returns Groq explanation
        with patch(
            "backend.services.chat.orchestrator.generate_response",
            new_callable=AsyncMock,
            return_value={"text": "양자컴퓨터는 양자역학적 중첩과 얽힘 현상을 이용해 연산하는 차세대 컴퓨터입니다.", "model": "openai/gpt-oss-20b", "mode": "groq"},
        ):
            r_unreg_ok = await process_chat_message("양자컴퓨터가 뭐야?")
            self.assertEqual(r_unreg_ok["message"]["intent"], "concept")
            self.assertIn("양자컴퓨터는 양자역학적", r_unreg_ok["message"]["content"])

        # 3. '더 자세히 설명해줘' after concept turn keeps concept intent
        r_c1 = await process_chat_message("반도체가 뭐야?")
        r_c2 = await process_chat_message("더 자세히 설명해줘", conversation_id=r_c1["conversationId"])
        self.assertEqual(r_c2["message"]["intent"], "concept")
        self.assertIn("메모리 영역", r_c2["message"]["content"])

        # 4. '더 자세히 설명해줘' after company analyze turn keeps analyze intent
        ctx_analyze = {"themeId": "semiconductor", "companyIds": ["samsung-elec"], "intent": "analyze"}
        r_deep_analyze = resolve_context("더 자세히 설명해줘", ctx_analyze)
        self.assertEqual(r_deep_analyze["intent"], "analyze")
        self.assertEqual(r_deep_analyze["targetCompanyIds"], ["samsung-elec"])

    async def test_follow_up_keeps_the_subject_the_user_just_asked_about(self) -> None:
        """A short follow-up stays on the term, theme, or comparison already on screen."""
        hbm = await process_chat_message("HBM이 뭐야?")
        related = await process_chat_message("관련주 알려줘", conversation_id=hbm["conversationId"])
        self.assertEqual(related["message"]["intent"], "explore")
        self.assertEqual(related["message"]["originalQuestion"], "관련주 알려줘")
        self.assertIn("삼성전자", related["message"]["content"])
        self.assertNotIn("대화형 금융 리서치 어시스턴트", related["message"]["content"])

        switched = resolve_context("2차전지 관련주 알려줘", hbm["context"])
        self.assertEqual(switched["intent"], "explore")
        self.assertEqual(switched["targetThemeId"], "secondary-battery")

        bare = resolve_context("관련주 알려줘", {"companyIds": [], "intent": "explore"})
        self.assertEqual(bare["intent"], "general")

        broad = await process_chat_message("요즘 테마가 뭐야?")
        picked = await process_chat_message("반도체만 알려줘", conversation_id=broad["conversationId"])
        self.assertEqual(picked["message"]["intent"], "explore")
        self.assertIn("삼성전자", picked["message"]["content"])

        concept = await process_chat_message("반도체가 뭐야?")
        accepted = await process_chat_message("응", conversation_id=concept["conversationId"])
        deeper = await process_chat_message("더 자세히 설명해줘", conversation_id=accepted["conversationId"])
        self.assertEqual(deeper["message"]["intent"], "concept")
        self.assertIn("메모리", deeper["message"]["content"])
        self.assertNotIn("현재가", deeper["message"]["content"])

        compared = resolve_context("삼성전자와 SK하이닉스 실적 비교해줘", {})
        with patch(
            "backend.services.chat.context_resolver.search_krx_stock_sync",
            side_effect=AssertionError("pronoun must not search"),
        ):
            pronoun = resolve_context("그 회사는 어때?", compared["nextContext"])
        self.assertEqual(pronoun["intent"], "clarify")
        self.assertEqual(pronoun["candidateCompanyIds"], ["samsung-elec", "sk-hynix"])

    def test_concept_badge_renders_as_term_explanation(self) -> None:
        """Verify UI badge for concept intent displays '용어 해설'."""
        labels = []
        fake_ui = MagicMock()
        fake_ui.label.side_effect = lambda text: labels.append(text) or MagicMock()
        controller = ChatViewController(MagicMock(), MagicMock())
        with patch("frontend.components.chat_view.ui", fake_ui):
            controller._render_assistant_card({"intent": "concept", "content": "반도체는 전기가 흐르는 정도를 조절하는 물질입니다."})
        self.assertIn("용어 해설", labels)


if __name__ == "__main__":
    unittest.main()
