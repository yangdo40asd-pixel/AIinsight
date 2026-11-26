"""Exercise generated narratives with the real chat routing and in-memory storage."""

from copy import deepcopy
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from backend.adapters.catalog import COMPANIES
from backend.llm.answer_validation import validate_generated_answer
from backend.services.chat.orchestrator import process_chat_message
from db.repositories import InMemoryAnalysisResultRepository, InMemoryConversationRepository


def fixture_article(source_id, company_name, summary, suffix):
    return {
        "sourceId": source_id,
        "companyName": company_name,
        "title": f"{company_name} 연구시설 운영 소식",
        "publisher": "검증용 언론사",
        "date": "2025.10.21",
        "articleUrl": f"https://example.com/news/{suffix}",
        "summary": summary,
    }


class GroundedNarrativeTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.results = InMemoryAnalysisResultRepository()
        self.generator = AsyncMock()
        self.planner = AsyncMock()
        self.enterContext(patch("backend.services.chat.orchestrator.conversation_repo", InMemoryConversationRepository()))
        self.enterContext(patch("backend.services.chat.orchestrator.analysis_result_repo", self.results))
        self.enterContext(patch("backend.services.chat.orchestrator.generate_response", self.generator))
        self.enterContext(patch("backend.services.chat.orchestrator.plan_evidence", self.planner))
        self.enterContext(patch("backend.services.chat.context_resolver.search_krx_stock_sync",
                                side_effect=AssertionError("unexpected network lookup")))

    async def test_initial_explore_generates_from_planned_companies_and_preserves_company_ids(self):
        self.planner.side_effect = lambda intent, theme_id, ids, **kwargs: {
            "theme": {"id": theme_id, "name": "2차전지"},
            "companies": [deepcopy(COMPANIES[company_id]) for company_id in ids],
            "sources": [],
        }

        async def generate(*, evidence, **kwargs):
            names = ", ".join(company["name"] for company in evidence["companies"])
            generated = f"{names}의 배터리 공급망 역할을 살펴볼 수 있습니다."
            self.assertEqual(validate_generated_answer(generated, evidence), [])
            return {"mode": "gemini", "provider": "gemini", "model": "test", "text": generated}

        self.generator.side_effect = generate

        reply = await process_chat_message("2차전지 테마의 대표 기업을 알려줘")

        self.generator.assert_awaited_once()
        self.assertEqual(self.generator.call_args.kwargs["intent"], "explore")
        approved = self.planner.call_args.args[2]
        prompted = self.generator.call_args.kwargs["evidence"]["companies"]
        self.assertFalse(self.generator.call_args.kwargs["evidence"].get("isFollowUpExplore"))
        self.assertTrue(approved)
        self.assertEqual([company["id"] for company in prompted], approved)
        self.assertEqual([company["id"] for company in reply["result"]["companies"]], approved)
        self.assertIn("배터리 공급망 역할을 살펴볼 수 있습니다.", reply["message"]["content"])
        self.assertEqual(reply["message"]["generationMeta"]["provider"], "gemini")

    async def test_summary_generates_from_saved_comparison_without_refetching_it(self):
        self.planner.return_value = {
            "companies": [deepcopy(COMPANIES[key]) for key in ("samsung-elec", "sk-hynix")],
            "comparison": {
                "comparable": True,
                "selection": {"toPeriod": "2024", "periodType": "annual", "basis": "CFS", "requested": ["2024"]},
                "summary": "삼성전자와 SK하이닉스의 2024년 실적을 같은 기준으로 비교했습니다.",
            },
            "sources": [],
        }
        self.generator.return_value = {
            "mode": "gemini", "provider": "gemini", "model": "test",
            "text": "삼성전자와 SK하이닉스를 같은 2024년 실적으로 비교했습니다.",
        }

        initial = await process_chat_message("삼성전자와 SK하이닉스 2024년 실적을 비교해줘")
        original = deepcopy(initial["result"])
        self.generator.assert_not_awaited()
        reply = await process_chat_message("한 줄로 요약해줘", initial["conversationId"])

        self.planner.assert_awaited_once()
        self.generator.assert_awaited_once()
        evidence = self.generator.call_args.kwargs["evidence"]
        self.assertEqual(evidence["narrativeKind"], "summary")
        self.assertEqual(evidence["narrativeLineLimit"], 1)
        self.assertIn("2024년", evidence["confirmedNarrative"])
        self.assertEqual(reply["message"]["content"], self.generator.return_value["text"])
        self.assertEqual(reply["result"]["comparison"], original["comparison"])
        self.assertEqual(await self.results.get_result(original["resultId"]), original)

    async def test_news_generation_only_receives_selected_complete_article_evidence(self):
        selected = fixture_article(
            "news-1", "삼성전자", "삼성전자는 새 연구시설을 가동했습니다. 확인되지 않은 비용은 999억 원입니다.", "1",
        )
        irrelevant = fixture_article("news-2", "다른 기업", "다른 기업은 새 연구시설을 가동했습니다.", "2")
        self.planner.return_value = {
            "companies": [deepcopy(COMPANIES["samsung-elec"])],
            "news": [selected, irrelevant],
            "sources": [{"sourceId": article["sourceId"], "type": "news", "url": article["articleUrl"],
                         "snippet": article["summary"]}
                        for article in (selected, irrelevant)],
        }
        self.generator.return_value = {
            "mode": "gemini", "provider": "gemini", "model": "test",
            "text": "보도에서는 삼성전자가 연구시설 운영을 시작했다고 전했습니다.",
        }

        reply = await process_chat_message("삼성전자 최근 소식 알려줘")

        self.generator.assert_awaited_once()
        evidence = self.generator.call_args.kwargs["evidence"]
        self.assertEqual(evidence["narrativeKind"], "news")
        self.assertEqual([article["sourceId"] for article in evidence["news"]], ["news-1"])
        self.assertEqual(
            [article["summary"] for article in evidence["news"]], ["삼성전자는 새 연구시설을 가동했습니다."],
        )
        self.assertEqual(reply["message"]["responseMode"], "company_news")
        self.assertEqual(reply["message"]["content"], self.generator.return_value["text"])
        self.assertEqual(reply["message"]["newsSourceIds"], ["news-1"])
        self.assertIn("unsupported_quantity:999억 원",
                      validate_generated_answer("비용은 999억 원입니다.", evidence))
        self.assertIn("narrative_external_link",
                      validate_generated_answer("원문: https://example.com/invented", evidence))

    async def test_news_without_complete_subject_evidence_remains_a_notice(self):
        incomplete = fixture_article("news-1", "삼성전자", "삼성전자는 연구시설을 가동할 가능성이 있다고...", "1")
        self.planner.return_value = {
            "companies": [deepcopy(COMPANIES["samsung-elec"])], "news": [incomplete], "sources": [],
        }

        reply = await process_chat_message("삼성전자 최근 소식 알려줘")

        self.generator.assert_not_awaited()
        self.assertEqual(reply["message"]["newsSourceIds"], [])
        self.assertFalse(reply["message"]["generationMeta"]["requested"])
        self.assertIn("보도를 찾지 못했습니다", reply["message"]["content"])
