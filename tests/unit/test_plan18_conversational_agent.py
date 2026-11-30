"""Unit and integration tests for Plan 18 conversational tool-using agent."""
from __future__ import annotations

import json
import unittest
from datetime import date
from unittest.mock import AsyncMock, patch

from backend.adapters.dart_business import BusinessDocument
from backend.services.agent.engine import run_conversational_turn
from backend.services.agent.guard import (
    apply_hallucination_guard,
    check_ungrounded_numbers,
    sanitize_answer_text,
    sanitize_urls_and_sources,
)
from backend.services.agent.memory import (
    build_memory_evidence_for_responder,
    empty_agent_memory,
    format_recent_history,
    get_agent_memory,
    merge_company_memory,
    record_discovery_memory,
    summarize_memory_for_planner,
)
from backend.services.agent.planner import plan_turn
from backend.services.agent.responder import _extract_responder_json
from backend.services.agent.tools import (
    extract_dart_profile_passages,
    resolve_listed_company,
)


class Plan18MemoryAndExtractionTests(unittest.TestCase):
    def test_extract_dart_profile_passages_filters_noise_and_formats_tables(self) -> None:
        doc = BusinessDocument(
            ticker="028260",
            company_name="삼성물산",
            corp_code="00126380",
            receipt="20261114000001",
            title="분기보고서 (2026.09)",
            published_on=date(2026, 11, 14),
            url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261114000001",
            paragraphs=(
                "(단위 : 백만원)",
                "당사 사업부문은 국내외 건축, 토목, 플랜트, 주택 분야의 건설부문과 국제무역 상사부문, 패션부문, 리조트부문, 바이오부문으로 구성되어 있습니다.",
                "건설부문은 초고층 빌딩과 하이테크 반도체 생산시설 시공 역량을 바탕으로 글로벌 수주를 확대하고 있습니다.",
                "사업부문 | 매출액 | 비중 | 주요 제품",
                "건설부문 | 12조원 | 34.4% | 하이테크·플랜트 시공",
            ),
        )
        passages = extract_dart_profile_passages(doc)
        self.assertGreaterEqual(len(passages), 3)
        self.assertTrue(all("(단위 : 백만원)" != p for p in passages))
        self.assertTrue(all(" | " not in p for p in passages))
        self.assertTrue(any("건설부문" in p and "하이테크" in p for p in passages))

    def test_memory_merges_and_caps_active_companies(self) -> None:
        mem = empty_agent_memory()
        merge_company_memory(mem, {
            "id": "samsung-cnt",
            "name": "삼성물산",
            "ticker": "028260",
            "quoteSummary": "259,000원 (+5.50%)",
            "dartPassages": ["당사는 건설·상사·패션·리조트·바이오 5개 부문을 운영합니다."],
            "sources": [{"sourceId": "dart-1", "title": "삼성물산 분기보고서", "type": "official"}],
        })
        # Subsequent news-only update preserves earlier DART passages & quote
        merge_company_memory(mem, {
            "id": "samsung-cnt",
            "name": "삼성물산",
            "ticker": "028260",
            "newsTitles": ["삼성물산, 데이터센터 시공 수주"],
        })
        self.assertEqual(len(mem["activeCompanies"]), 1)
        entry = mem["activeCompanies"][0]
        self.assertEqual(entry["quoteSummary"], "259,000원 (+5.50%)")
        self.assertEqual(len(entry["dartPassages"]), 1)
        self.assertEqual(entry["newsTitles"], ["삼성물산, 데이터센터 시공 수주"])

        # Add 4 more companies -> capped at 4 most recent
        for idx in range(4):
            merge_company_memory(mem, {"id": f"krx-00000{idx}", "name": f"테스트{idx}", "ticker": f"00000{idx}"})
        self.assertEqual(len(mem["activeCompanies"]), 4)
        self.assertEqual(mem["activeCompanies"][0]["name"], "테스트3")

        ev, srcs = build_memory_evidence_for_responder(mem, requested_names=["테스트3"])
        self.assertEqual(ev["companies"][0]["name"], "테스트3")
        self.assertEqual(srcs, [])

    def test_record_discovery_and_planner_summary(self) -> None:
        mem = empty_agent_memory()
        record_discovery_memory(
            mem,
            topic="겨울철 난방",
            shown_companies=[{"name": "경동나비엔", "ticker": "009450"}],
            domains=["난방기기 제조"],
            pending_alt_axes=[{"label": "에너지 공급사 보기", "topic": "도시가스 공급", "role": "direct"}],
        )
        summary = summarize_memory_for_planner(mem)
        self.assertEqual(summary["activeDiscovery"]["topic"], "겨울철 난방")
        self.assertIn("경동나비엔", summary["activeDiscovery"]["shownCompanies"])
        self.assertEqual(len(summary["activeDiscovery"]["pendingAltAxes"]), 1)

    def test_format_recent_history_caps_turns_and_length(self) -> None:
        msgs = [{"role": "user" if i % 2 == 0 else "assistant", "content": f"메시지 {i} " + ("가" * 900)} for i in range(24)]
        history = format_recent_history(msgs, max_turns=8, max_chars=200)
        self.assertEqual(len(history), 16)
        self.assertTrue(all(len(h["content"]) <= 201 for h in history))


class Plan18GuardAndParserTests(unittest.TestCase):
    def test_guard_catches_ungrounded_financial_figures(self) -> None:
        evidence = "경동나비엔 현재가 75,000원 (+2.10%), 2025년 매출 1.50조 원, 영업이익 1,434억 원, PER 6.40배"
        ok_res = apply_hallucination_guard(
            "경동나비엔은 2025년 매출 1.50조 원, 영업이익 1,434억 원을 기록했고 PER은 6.40배입니다.",
            evidence_text=evidence,
            sources=[{"sourceId": "s1", "title": "OpenDART", "type": "official"}],
            has_grounded_company_data=True,
        )
        self.assertTrue(ok_res["passed"])
        self.assertEqual(ok_res["ungroundedNumbers"], [])

        bad_res = apply_hallucination_guard(
            "경동나비엔의 매출은 9.87조 원이며 PER은 42.5배입니다.",
            evidence_text=evidence,
            sources=[],
            has_grounded_company_data=True,
        )
        self.assertFalse(bad_res["passed"])
        self.assertTrue(any("9.87조" in n for n in bad_res["ungroundedNumbers"]))
        self.assertTrue(any("42.5배" in n for n in bad_res["ungroundedNumbers"]))

    def test_guard_allows_concept_example_numbers_when_no_company_data(self) -> None:
        ungrounded = check_ungrounded_numbers(
            "예를 들어 주가가 10,000원이고 EPS가 1,000원이면 PER은 10배입니다.",
            "",
            has_grounded_company_data=False,
        )
        self.assertEqual(ungrounded, [])

    def test_guard_strips_raw_urls_markdown_and_internal_tokens(self) -> None:
        raw = "### 핵심 요약\n**삼성물산**은 [공시](https://fake.example.com/123) 참고 https://evil.test\n<<<DECISIONS>>>{\"actions\":[]}"
        cleaned_url, sources = sanitize_urls_and_sources(raw, [{"sourceId": "src-1", "title": "OpenDART"}])
        cleaned = sanitize_answer_text(cleaned_url)
        self.assertNotIn("https://", cleaned)
        self.assertNotIn("**", cleaned)
        self.assertNotIn("###", cleaned)
        self.assertNotIn("<<<DECISIONS>>>", cleaned)
        self.assertEqual(len(sources), 1)

    def test_responder_json_parser_handles_raw_newlines(self) -> None:
        raw = '{\n  "answer": "첫 문단입니다.\n\n두 번째 문단입니다.",\n  "suggestions": [{"label": "실적 보기", "text": "최근 실적 알려줘"}]\n}'
        answer, suggestions = _extract_responder_json(raw)
        self.assertIn("첫 문단입니다.", answer)
        self.assertIn("두 번째 문단입니다.", answer)
        self.assertNotIn('"suggestions"', answer)
        self.assertEqual(len(suggestions), 1)
        self.assertEqual(suggestions[0]["label"], "실적 보기")


class Plan18PlannerAndEngineTests(unittest.IsolatedAsyncioTestCase):
    async def test_planner_never_drops_to_clarify_when_prior_context_exists(self) -> None:
        mem = empty_agent_memory()
        merge_company_memory(mem, {"id": "samsung-cnt", "name": "삼성물산", "ticker": "028260", "dartPassages": ["건설·상사·패션·리조트·바이오"]})
        fake_llm = {
            "text": json.dumps({
                "mode": "clarify",
                "goal": "모호한 발화",
                "tools": [],
                "useMemoryCompanies": [],
                "directReply": "어떤 기업을 말씀하시나요?",
                "suggestions": [],
            }, ensure_ascii=False),
            "provider": "gemini",
            "model": "gemini-test",
            "mode": "gemini",
        }
        with patch("backend.services.agent.planner.generate_response", new=AsyncMock(return_value=fake_llm)):
            plan = await plan_turn(
                "더 자세히 설명해봐",
                history=[{"role": "user", "content": "삼성물산은 뭐하는기업인데"}],
                memory=mem,
                attachment_meta=[],
            )
        self.assertEqual(plan["mode"], "research")
        self.assertEqual(plan["useMemoryCompanies"], ["삼성물산"])

    async def test_out_of_scope_and_casual_make_zero_external_calls_and_preserve_memory(self) -> None:
        fake_plan = {
            "text": json.dumps({
                "mode": "out_of_scope",
                "goal": "비금융 레시피 거절",
                "tools": [{"name": "get_company_profile", "args": {"query": "삼성물산"}}],
                "useMemoryCompanies": [],
                "directReply": "국내 상장사와 산업 테마를 살펴보는 테마주 인사이트라서 김치찌개 레시피는 도와드리기 어려워요.",
                "suggestions": [{"label": "삼성물산 실적 보기", "text": "삼성물산 실적 알려줘"}],
            }, ensure_ascii=False),
            "provider": "gemini",
            "model": "gemini-test",
            "mode": "gemini",
        }
        with (
            patch("backend.services.agent.planner.generate_response", new=AsyncMock(return_value=fake_plan)),
            patch("backend.services.agent.engine.execute_tool_calls", new=AsyncMock()) as mock_tools,
        ):
            res = await run_conversational_turn(
                "김치찌개 레시피 알려줘",
                client_context={
                    "agentMemory": {
                        "activeCompanies": [{"id": "samsung-cnt", "name": "삼성물산", "ticker": "028260", "dartPassages": ["건설부문"]}]
                    }
                },
                session_id="test-p18-oos",
            )
        mock_tools.assert_not_awaited()
        self.assertEqual(res["message"]["responseMode"], "out_of_scope")
        self.assertIn("테마주 인사이트", res["message"]["content"])
        preserved = get_agent_memory(res["context"])
        self.assertEqual(preserved["activeCompanies"][0]["name"], "삼성물산")

    async def test_dynamic_all_krx_company_resolution(self) -> None:
        with patch(
            "backend.services.agent.tools.search_krx_stock",
            new=AsyncMock(return_value={"id": "krx-009450", "ticker": "009450", "name": "경동나비엔", "market": "KOSPI"}),
        ):
            comp = await resolve_listed_company("경동나비엔")
        self.assertIsNotNone(comp)
        self.assertEqual(comp["ticker"], "009450")
        self.assertEqual(comp["name"], "경동나비엔")

    async def test_multi_turn_deep_dive_and_attachment_not_persisted(self) -> None:
        plan_turn1 = {
            "text": json.dumps({
                "mode": "research",
                "goal": "첨부 문서 요약",
                "tools": [],
                "useMemoryCompanies": [],
                "directReply": "",
                "suggestions": [],
            }, ensure_ascii=False),
            "provider": "gemini",
            "model": "gemini-test",
            "mode": "gemini",
        }
        resp_turn1 = {
            "text": json.dumps({
                "answer": "첨부하신 메모의 핵심은 2026년 3분기 수주 확대 계획입니다.",
                "suggestions": [],
            }, ensure_ascii=False),
            "provider": "gemini",
            "model": "gemini-test",
            "mode": "gemini",
        }
        with (
            patch("backend.services.agent.planner.generate_response", new=AsyncMock(return_value=plan_turn1)),
            patch("backend.services.agent.responder.generate_response", new=AsyncMock(return_value=resp_turn1)),
        ):
            r1 = await run_conversational_turn(
                "이 파일 요약해줘",
                session_id="test-p18-att",
                attachments=[{"filename": "memo.txt", "text": "비밀 원문 텍스트: 2026년 3분기 수주 확대"}],
            )
        self.assertNotIn("비밀 원문 텍스트", json.dumps(r1["context"], ensure_ascii=False))
        self.assertTrue(r1["context"].get("hasUsedAttachment"))

        # Next turn referencing previous attachment triggers reattachment guidance without external calls
        r2 = await run_conversational_turn(
            "아까 첨부한 파일 다시 요약해줘",
            conversation_id=r1["conversationId"],
            session_id="test-p18-att",
        )
        self.assertEqual(r2["message"]["responseMode"], "reattachment_needed")
        self.assertIn("다시 첨부", r2["message"]["content"])

    def test_deterministic_fallback_formats_clean_sections_without_mid_sentence_cut(self) -> None:
        from backend.services.agent.engine import _deterministic_data_fallback, _trim_to_sentence

        long_dart = (
            "당사는 발전에서 소비에 이르는 전력공급 과정 전 단계에 필요한 다양한 전기전자기기를 공급하고 있습니다. "
            "전력기기로는 발전·송전 단계에 적용되는 전력변압기와 고압차단기 등이 있습니다. "
            "배전 단계(1kV~50kV 중압 영역)에는 배전반과 차단기 솔루션이 활용됩니다."
        )
        trimmed = _trim_to_sentence(long_dart, max_chars=120)
        self.assertTrue(trimmed.endswith("다."))
        self.assertNotIn("1kV~50kV 중", trimmed)

        fallback_text = _deterministic_data_fallback([
            {
                "ok": True,
                "tool": "get_company_profile",
                "company": {"name": "HD현대일렉트릭", "ticker": "267260"},
                "quoteSummary": "장중 시세 452,000원 (+8.00%)",
                "dartPassages": [long_dart],
            },
            {
                "ok": True,
                "tool": "get_company_financials",
                "companies": [
                    {"name": "HD현대일렉트릭", "ticker": "267260", "financialSummary": "2025.12 매출액 4.08조 원"}
                ],
            },
        ])
        self.assertIn("\n\n시세 및 기업 규모\n• HD현대일렉트릭(267260):", fallback_text)
        self.assertIn("\n\n사업 개요 (OpenDART 공시)\n• HD현대일렉트릭(267260):", fallback_text)
        self.assertIn("\n\n최근 실적 요약\n• HD현대일렉트릭(267260):", fallback_text)


if __name__ == "__main__":
    unittest.main()
