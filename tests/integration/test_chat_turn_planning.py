from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, patch

from backend.llm.answer_validation import validate_generated_answer
from backend.llm.turn_output import read_news_sections, split_decisions, validate_turn_plan
from backend.services.chat.answer_requirements import extract_answer_requirements, news_answer_layout
from backend.services.chat.context_resolver import resolve_context
from backend.services.chat.orchestrator import _company_news_reply
from backend.services.chat.turn_planning import pending_company_request, plan_contextual_turn
from backend.services.finance.financial_service import plan_evidence
from frontend.components.chat_view import _linked_news_cards


class TurnPlanningTests(IsolatedAsyncioTestCase):
    context = {"companyIds": ["samsung-elec", "sk-hynix"], "themeId": "semiconductor", "intent": "compare"}
    history = [{"role": "assistant", "intent": "compare", "companies": [
        {"id": "samsung-elec"}, {"id": "sk-hynix"},
    ]}]

    async def test_contextual_news_uses_both_existing_companies(self):
        question = "두 곳 다 근래에 어떤 일들이 있었는지 짚어줘."
        baseline = resolve_context(question, self.context)
        decision = {"text": '{"operation":"news","target":"both"}', "provider": "gemini"}
        with patch("backend.services.chat.turn_planning.generate_response", AsyncMock(return_value=decision)):
            resolved, metadata = await plan_contextual_turn(question, self.context, self.history, baseline)
        self.assertEqual(resolved["targetCompanyIds"], self.context["companyIds"])
        self.assertEqual(resolved["responseMode"], "company_news")
        self.assertTrue(resolved["nextContext"]["companyNewsFocus"])
        self.assertEqual(metadata, {"outcome": "news", "provider": "gemini"})

    async def test_explicit_period_stays_in_the_server_route(self):
        question = "둘 다 2024년 영업이익은 어땠어?"
        baseline = resolve_context(question, self.context)
        with patch("backend.services.chat.turn_planning.generate_response", AsyncMock()) as model:
            result, _ = await plan_contextual_turn(question, self.context, self.history, baseline)
        model.assert_not_awaited()
        self.assertEqual(result, baseline)

    async def test_singular_reference_to_a_company_does_not_use_both(self):
        question = "그 회사는 요새 무슨 일이 있었어?"
        baseline = resolve_context(question, self.context)
        model_reply = {"text": '{"operation":"news","target":"selected"}', "provider": "gemini"}
        with patch("backend.services.chat.turn_planning.generate_response", AsyncMock(return_value=model_reply)):
            resolved, _ = await plan_contextual_turn(question, self.context, self.history, baseline)
        self.assertEqual(resolved["intent"], "clarify")
        self.assertEqual(resolved["candidateCompanyIds"], self.context["companyIds"])
        self.assertEqual(resolved["targetCompanyIds"], [])
        self.assertEqual(pending_company_request("SK하이닉스요", resolved["nextContext"]), "SK하이닉스 최근 주요 소식 알려줘")

    async def test_news_only_fetches_each_company_without_full_market_snapshot(self):
        with patch("backend.services.finance.financial_service.fetch_company_news", AsyncMock(return_value=([], []))) as news, \
             patch("backend.services.finance.financial_service.fetch_live_market_data", AsyncMock()) as snapshot:
            result = await plan_evidence("compare", "semiconductor", self.context["companyIds"], news_only=True, refresh=True)
        snapshot.assert_not_awaited()
        self.assertEqual([call.args[0] for call in news.await_args_list], self.context["companyIds"])
        self.assertTrue(all(call.kwargs["refresh"] for call in news.await_args_list))
        self.assertEqual([company["id"] for company in result["companies"]], self.context["companyIds"])


class ModelDecisionValidationTests(TestCase):
    def test_planner_cannot_add_an_unoffered_target_or_parameters(self):
        request = {"options": {"news": ["both"]}}
        self.assertTrue(validate_turn_plan('{"operation":"news","target":"other-company"}', request))
        self.assertTrue(validate_turn_plan('{"operation":"news","target":"both","url":"external"}', request))

    def test_news_does_not_attribute_one_article_to_another_company(self):
        evidence = {"companies": [{"name": "삼성전자"}, {"name": "SK하이닉스"}], "news": [{
            "sourceId": "article-a", "companyName": "SK하이닉스", "publisher": "시험 매체",
            "summary": "SK하이닉스는 공급계약 가능성을 검토 중이라고 보도됐습니다.",
        }]}
        invalid = '{"sections":[{"source":"article-a","summary":"삼성전자가 공급계약을 확정했습니다."}]}'
        self.assertEqual(read_news_sections(invalid, evidence)[2], ["news_company_not_in_source"])
        invalid = invalid.replace("삼성전자", "SK하이닉스")
        self.assertEqual(read_news_sections(invalid, evidence)[2], ["unchecked_contract_status"])
        valid = '{"sections":[{"source":"article-a","summary":"SK하이닉스는 공급계약 가능성을 검토 중입니다."}]}'
        answer, decisions, findings = read_news_sections(valid, evidence)
        self.assertFalse(findings)
        self.assertEqual(decisions["sources"], ["article-a"])
        self.assertIn("삼성전자의 사업을 별도로 설명할 수 있는", answer)
        self.assertNotIn("article-a", answer)

    def test_news_facts_distinguish_announced_assessment_from_future_support(self):
        evidence = {"companies": [{"name": "SK하이닉스"}]}
        previous = {"displayedNews": [
            {"sourceId": "a", "publisher": "매체 A", "brief": "증권사가 SK하이닉스의 목표주가를 낮췄습니다."},
            {"sourceId": "b", "publisher": "매체 B", "brief": "SK하이닉스가 협력사에 5년간 1000억원을 지원한다."},
        ]}
        facts, outlook = _company_news_reply("사실과 전망을 나눠줘", "news_facts", evidence, previous).split("\n\n")
        self.assertIn("목표주가를 낮췄습니다", facts)
        self.assertNotIn("목표주가를 낮췄습니다", outlook)
        self.assertIn("5년간 1000억원을 지원한다", outlook)
        self.assertEqual(evidence["displayedNews"], previous["displayedNews"])

    def test_two_news_cards_from_the_same_outlet_keep_their_own_article_links(self):
        source_a = {"sourceId": "a", "type": "news", "shortLabel": "같은 매체 · 같은 날", "url": "https://example.com/first"}
        source_b = {**source_a, "sourceId": "b", "url": "https://example.com/second"}
        cards = [{"sourceId": "b", "summary": "두 번째 기사"}, {"sourceId": "a", "summary": "첫 번째 기사"}]
        self.assertEqual(_linked_news_cards(cards, [source_a, source_b]), [("두 번째 기사", source_b), ("첫 번째 기사", source_a)])
        self.assertEqual(_linked_news_cards(cards, [source_a]), [])

    def test_news_layout_uses_depth_and_issue_count(self):
        for question, count, layout in [
            ("요즘 주요 소식 세 줄로 요약해줘", 3, "list"),
            ("핵심만 간단히 브리핑해줘", 2, "list"),
            ("이미 발표된 소식 자세히 풀어줘", 1, "prose"),
            ("주요 이슈별로 배경까지 설명해줘", 3, "cards"),
            ("이 이슈만 카드로 보여줘", 1, "cards"),
        ]:
            with self.subTest(question=question):
                self.assertEqual(news_answer_layout(extract_answer_requirements(question), count), layout)

    def test_existing_contract_cannot_become_a_new_event(self):
        evidence = {"companies": [{"name": "A사"}], "news": [{
            "sourceId": "a", "companyName": "A사", "publisher": "매체 A",
            "summary": "A사는 공급계약을 맺은 상태였는데, 불확실성이 해소될 거란 기대감이 컸습니다.",
        }]}
        invalid = '{"sections":[{"source":"a","summary":"A사는 공급계약을 체결했습니다."}]}'
        self.assertEqual(read_news_sections(invalid, evidence)[2], ["existing_contract_presented_as_new"])
        valid = '{"sections":[{"source":"a","summary":"A사가 이미 맺은 공급계약의 불확실성이 줄어들 수 있다는 기대가 나왔습니다."}]}'
        self.assertFalse(read_news_sections(valid, evidence)[2])

    def test_news_claims_use_each_attributed_article(self):
        evidence = {"narrativeKind": "news", "companies": [{"id": "a-company", "name": "A사"}], "news": [
            {"sourceId": "a", "companyName": "A사", "publisher": "매체 A", "summary": "A사는 100억 원을 지원합니다."},
            {"sourceId": "b", "companyName": "A사", "publisher": "매체 B", "summary": "A사는 200억 원을 지원합니다."},
        ]}
        text = '{"sections":[{"source":"a","summary":"A사는 200억 원을 지원합니다."}]}'
        summary, decisions, findings = read_news_sections(text, evidence)
        self.assertFalse(findings)
        self.assertIn("news_quantity_not_in_attributed_article", validate_generated_answer(summary, evidence, decisions=decisions))
        false_return = '{"sections":[{"source":"a","summary":"경영진이 복귀했습니다."}]}'
        self.assertEqual(read_news_sections(false_return, evidence)[2], ["unverified_personnel_return"])

    def test_generation_metadata_is_separated_even_without_brackets(self):
        text = '확인된 이익률이 높아졌습니다. 선택 결과 {"actions":["details"]}'
        self.assertEqual(split_decisions(text, {"turnChoices": {"actions": {"details": "상세"}}}),
                         ("확인된 이익률이 높아졌습니다.", {"actions": ["details"]}))
