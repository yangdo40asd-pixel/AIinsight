"""
Regression & E2E tests for P08-F1: Follow-Up Theme Exploration ("이거 말고 더 없어?").
Covers:
- P08-F1-R1: Inheriting active theme & previously presented company list on follow-up explore queries
- P08-F1-I1: Selecting additional verified candidates while excluding duplicates across consecutive turns
- P08-F1-I2: Presenting business role & theme connection evidence without unrequested price/financial tables
- P08-F1-I3: Preserving company cards, selection, resultId, and historical canvas reopening
- P08-F1-I4: Keeping follow-up suggestions aligned with the active theme and newly presented companies
- P08-F1-V1: Multi-turn E2E loop + 6 counterexamples (synonyms, theme switch, 2+ follow-ups deduplication,
  candidate exhaustion guidance, collection failure / unverified LLM company blocking, past card reopening)
"""
from __future__ import annotations

import asyncio
import os
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
try:
    import httpx
except ImportError:
    from backend.llm.groq_engine import httpx  # type: ignore[no-redef]

from backend.adapters.catalog import COMPANIES
from backend.llm.answer_validation import validate_generated_answer
from backend.llm.groq_engine import build_evidence_prompt, generate_groq_response
from backend.services.context_resolver import resolve_context
from backend.services.orchestrator import build_suggestions, process_chat_message, synthesize_dynamic_financial_answer
from backend.services.response_scope import select_response_evidence
from backend.services.result_data import resolve_company_view
from db.repositories import analysis_result_repo


def _fake_live_snapshot(company_id: str, company_name: str = "") -> dict:
    comp = COMPANIES.get(company_id, {})
    name = company_name or comp.get("name", company_id)
    ticker = comp.get("ticker", "000000")
    rows = [
        {
            "period": "2024",
            "periodType": "annual",
            "basis": "CFS",
            "currency": "KRW",
            "unit": "조 원",
            "revenue": 3.1,
            "operatingProfit": 0.25,
            "netIncome": 0.18,
            "revenue100M": 31000.0,
            "operatingProfit100M": 2500.0,
            "netIncome100M": 1800.0,
            "revenueFormatted": "3.10조 원",
            "operatingProfitFormatted": "2,500억 원",
            "netIncomeFormatted": "1,800억 원",
            "operatingMargin": 8.1,
            "isConfirmed": True,
        },
        {
            "period": "2025",
            "periodType": "annual",
            "basis": "CFS",
            "currency": "KRW",
            "unit": "조 원",
            "revenue": 3.6,
            "operatingProfit": 0.32,
            "netIncome": 0.24,
            "revenue100M": 36000.0,
            "operatingProfit100M": 3200.0,
            "netIncome100M": 2400.0,
            "revenueFormatted": "3.60조 원",
            "operatingProfitFormatted": "3,200억 원",
            "netIncomeFormatted": "2,400억 원",
            "operatingMargin": 8.9,
            "isConfirmed": True,
        },
    ]
    return {
        "companyId": company_id,
        "companyName": name,
        "ticker": ticker,
        "fetchedAt": "2026.11.05",
        "currentPrice": "98,500",
        "changePrice": "+1,500",
        "changeRate": "+1.55%",
        "direction": 1,
        "quoteAvailable": True,
        "marketCap": "3조 5,000억",
        "per": "22.0배",
        "pbr": "2.4배",
        "eps": "4,477원",
        "bps": "41,040원",
        "roe": "10.9%",
        "debtRatio": "85.0%",
        "foreignRate": "18.2%",
        "operatingMarginLatest": "8.9%",
        "financials": rows,
        "annualFinancials": rows,
        "quarterlyFinancials": [],
        "priceHistory": [
            {"date": "2026-11-04", "closePrice": 97000, "openPrice": 96500, "highPrice": 97500, "lowPrice": 96000, "volume": 120000},
            {"date": "2026-11-05", "closePrice": 98500, "openPrice": 97200, "highPrice": 99000, "lowPrice": 97000, "volume": 150000},
        ],
        "news": [
            {
                "id": f"news-{company_id}-1",
                "title": f"{name} 신규 공급 계약 추진",
                "summary": f"{name}가 차세대 핵심 제품 공급을 확대하고 있다.",
                "date": "2026.11.05",
                "publisher": "경제일보",
                "companyId": company_id,
                "companyName": name,
                "sourceId": f"SRC-{ticker}-NEWS-1",
            }
        ],
        "sources": [
            {
                "sourceId": f"SRC-NAVER-FIN-{ticker}",
                "title": f"{name} 재무/시세 (2026.11.05)",
                "publisher": "네이버 금융 · DART",
                "date": "2026.11.05",
                "type": "financial_statement",
                "companyId": company_id,
                "companyName": name,
            }
        ],
    }


class FollowUpExploreTests(unittest.TestCase):
    def test_semiconductor_intro_distinguishes_indirect_holding_company(self):
        companies = [
            {"id": "samsung-elec", "name": "삼성전자", "roleTag": "종합 반도체"},
            {"id": "sk-hynix", "name": "SK하이닉스", "roleTag": "HBM 선도"},
            {"id": "samsung-cnt", "name": "삼성물산", "roleTag": "지주·건설·상사"},
            {"id": "hanmi-semi", "name": "한미반도체", "roleTag": "HBM TC본더 장비"},
        ]
        answer = synthesize_dynamic_financial_answer(
            "요즘 주목받는 AI 반도체 대표주 알려줘",
            "explore",
            False,
            {"theme": {"id": "semiconductor", "name": "반도체"}, "companies": companies},
        )

        self.assertIn("삼성물산(지주·건설·상사)", answer)
        self.assertIn("삼성물산은 반도체를 직접 제조하지 않고", answer)
        self.assertNotIn("핵심 후공정 장비·부품사(삼성물산", answer)

    def test_synonym_expressions_for_follow_up_explore_preserve_theme_and_exclude_duplicates(self):
        """Counterexample 1: Synonym phrases ('이거 말고 더 없어?', '다른 관련주는?', '추가로 알려줘', '더 보여줘') inherit active theme."""
        t1 = resolve_context("2차전지 테마 대표 상장주 알려줘", {"companyIds": [], "intent": "explore"})
        self.assertEqual(t1["intent"], "explore")
        self.assertEqual(t1["targetThemeId"], "secondary-battery")
        self.assertFalse(t1.get("isFollowUpExplore"))
        initial_ids = t1["targetCompanyIds"]
        self.assertEqual(len(initial_ids), 4)

        synonyms = [
            "이거말고 더 없어?",
            "이거 말고 더 없어?",
            "다른 관련주는?",
            "추가로 알려줘",
            "더 보여줘",
            "그 외 다른 종목은?",
            "2차전지 다른 관련주는 더 없어?",
        ]
        for phrase in synonyms:
            with self.subTest(phrase=phrase):
                res = resolve_context(phrase, t1["nextContext"])
                self.assertEqual(res["intent"], "explore")
                self.assertEqual(res["targetThemeId"], "secondary-battery")
                self.assertTrue(res.get("isFollowUpExplore"))
                self.assertFalse(res.get("candidateExhausted"))
                self.assertEqual(res["targetCompanyIds"], ["l-and-f", "ecopro"])
                self.assertTrue(set(initial_ids).isdisjoint(set(res["targetCompanyIds"])))

        # Deep-dive request ('더 자세히 설명해줘') on an analyzed company must remain 'analyze', not 'explore'
        analyze_ctx = resolve_context("삼성SDI 실적 분석해줘", t1["nextContext"])["nextContext"]
        deep_dive = resolve_context("더 자세히 설명해줘", analyze_ctx)
        self.assertEqual(deep_dive["intent"], "analyze")
        self.assertEqual(deep_dive["targetCompanyIds"], ["samsung-sdi"])

    def test_explicit_theme_switch_resets_to_new_theme_initial_candidates(self):
        """Counterexample 2: Explicit theme switch ('반도체 관련주 알려줘') switches theme instead of continuing old theme."""
        t1 = resolve_context("2차전지 테마 대표 상장주 알려줘", {"companyIds": [], "intent": "explore"})
        t2 = resolve_context("이거말고 더 없어?", t1["nextContext"])
        self.assertEqual(t2["targetThemeId"], "secondary-battery")

        switched = resolve_context("반도체 관련주 알려줘", t2["nextContext"])
        self.assertEqual(switched["intent"], "explore")
        self.assertEqual(switched["targetThemeId"], "semiconductor")
        self.assertTrue(switched["topicSwitched"])
        self.assertFalse(switched.get("isFollowUpExplore"))
        self.assertEqual(
            switched["targetCompanyIds"],
            ["samsung-elec", "sk-hynix", "samsung-cnt", "hanmi-semi"],
        )

    def test_two_consecutive_follow_up_explores_across_all_four_themes_have_zero_duplicates(self):
        """Counterexample 3: 2+ consecutive follow-up explore turns across all 4 themes yield 8 distinct companies."""
        for theme_query, expected_theme_id in [
            ("2차전지 테마 대표 상장주 알려줘", "secondary-battery"),
            ("반도체 테마 대표 상장주 알려줘", "semiconductor"),
            ("로봇 테마 대표 상장주 알려줘", "robotics"),
            ("전력설비 테마 대표 종목 보여줘", "power-infra"),
        ]:
            with self.subTest(theme=expected_theme_id):
                r1 = resolve_context(theme_query, {"companyIds": [], "intent": "explore"})
                r2 = resolve_context("이거 말고 더 없어?", r1["nextContext"])
                r3 = resolve_context("다른 관련주는 더 없어?", r2["nextContext"])

                ids1, ids2, ids3 = r1["targetCompanyIds"], r2["targetCompanyIds"], r3["targetCompanyIds"]
                self.assertEqual(len(ids1), 4)
                self.assertEqual(len(ids2), 2)
                self.assertEqual(len(ids3), 2)
                combined = ids1 + ids2 + ids3
                self.assertEqual(len(combined), 8)
                self.assertEqual(len(set(combined)), 8)

    def test_candidate_exhaustion_returns_scope_guidance_and_keeps_theme_suggestions(self):
        """Counterexample 4: When all verified candidates in a theme are exhausted, explain scope and guide narrowing."""
        async def run():
            with patch("backend.services.financial_service.fetch_live_market_data", side_effect=_fake_live_snapshot), \
                 patch("backend.services.orchestrator.generate_groq_response", new=AsyncMock(return_value=None)):
                t1 = await process_chat_message("2차전지 테마 대표 상장주 알려줘")
                conv_id = t1["conversationId"]
                t2 = await process_chat_message("이거말고 더 없어?", conversation_id=conv_id)
                t3 = await process_chat_message("더 보여줘", conversation_id=conv_id)
                t4 = await process_chat_message("또 다른 관련주 더 없어?", conversation_id=conv_id)
                msg4 = t4["message"]

                self.assertEqual(msg4["intent"], "explore")
                self.assertEqual(msg4["companies"], [])
                self.assertEqual(msg4["resultId"], "")
                self.assertIn("2차전지", msg4["content"])
                self.assertIn("모두 안내해 드렸습니다", msg4["content"])
                self.assertIn("엘앤에프", msg4["content"])
                self.assertIn("SK이노베이션", msg4["content"])
                self.assertIn("롯데에너지머티리얼즈", msg4["content"])
                # Must never jump to unrelated themes in suggestions
                sug_texts = " ".join(s["text"] for s in msg4["suggestions"])
                self.assertNotIn("삼성전자", sug_texts)
                self.assertNotIn("반도체", sug_texts)
                self.assertNotIn("전력설비", sug_texts)
                self.assertTrue(any(name in sug_texts for name in ("SK이노베이션", "롯데에너지머티리얼즈", "엘앤에프")))

        asyncio.run(run())

    def test_unverified_llm_company_names_are_rejected_and_fallback_uses_verified_candidates(self):
        """Counterexample 5: Block unverified LLM company names ('삼성전기', '한화에어로스페이스', '현대모비스') and handle fetch failure."""
        async def run():
            # 1. Validator rejects hallucinated companies on explore
            hallucinated_text = (
                "대표 2차전지 테마 상장주 외에 다음 기업들도 포함됩니다.\n"
                "삼성전기\nSK이노베이션\n한화에어로스페이스\n현대모비스\n"
                "이들 기업은 배터리 셀·모듈·핵심 소재 등 2차전지 공급망의 다양한 단계에 참여하고 있습니다."
            )
            fake_evidence = {
                "intent": "explore",
                "theme": {"id": "secondary-battery", "name": "2차전지"},
                "companies": [COMPANIES["l-and-f"], COMPANIES["ecopro"]],
                "previousCompanies": [
                    COMPANIES["samsung-sdi"],
                    COMPANIES["lg-energy-solution"],
                    COMPANIES["posco-future-m"],
                    COMPANIES["ecopro-bm"],
                ],
                "isFollowUpExplore": True,
            }
            findings = validate_generated_answer(hallucinated_text, fake_evidence)
            self.assertIn("missing_explore_company:엘앤에프", findings)
            self.assertIn("missing_explore_company:에코프로", findings)
            self.assertTrue(any(f.startswith("unverified_explore_company:삼성전기") for f in findings))
            self.assertTrue(any(f.startswith("unverified_explore_company:한화에어로스페이스") for f in findings))
            self.assertTrue(any(f.startswith("unverified_explore_company:현대모비스") for f in findings))

            # 2. Full orchestrator flow with Groq returning the hallucinated text falls back to verified 엘앤에프·에코프로
            bad_groq_resp = httpx.Response(200, json={"choices": [{"message": {"content": hallucinated_text}}]})
            client = MagicMock()
            client.post = AsyncMock(return_value=bad_groq_resp)
            manager = MagicMock()
            manager.__aenter__ = AsyncMock(return_value=client)
            manager.__aexit__ = AsyncMock(return_value=False)

            with patch.dict(os.environ, {"GROQ_API_KEY": "unit-test-only"}), \
                 patch("backend.llm.groq_engine.HAS_HTTPX", True), \
                 patch("backend.llm.groq_engine.httpx.AsyncClient", return_value=manager), \
                 patch("backend.services.financial_service.fetch_live_market_data", side_effect=_fake_live_snapshot):
                t1 = await process_chat_message("2차전지 테마 대표 상장주 알려줘")
                t2 = await process_chat_message("이거말고 더 없어?", conversation_id=t1["conversationId"])
                msg2 = t2["message"]

                self.assertEqual(msg2["intent"], "explore")
                self.assertEqual([c["id"] for c in msg2["companies"]], ["l-and-f", "ecopro"])
                self.assertIn("엘앤에프", msg2["content"])
                self.assertIn("에코프로", msg2["content"])
                self.assertNotIn("삼성전기", msg2["content"])
                self.assertNotIn("한화에어로스페이스", msg2["content"])
                self.assertNotIn("현대모비스", msg2["content"])
                self.assertEqual(msg2["generationMeta"]["reason"], "validation_rejected")

            # 3. Collection failure on follow-up explore does not fabricate companies or numbers
            with patch("backend.services.financial_service.fetch_live_market_data", return_value=None), \
                 patch("backend.services.orchestrator.generate_groq_response", new=AsyncMock(return_value=None)):
                t1_fail = await process_chat_message("2차전지 테마 대표 상장주 알려줘")
                t2_fail = await process_chat_message("이거말고 더 없어?", conversation_id=t1_fail["conversationId"])
                msg2_fail = t2_fail["message"]
                self.assertEqual(msg2_fail["intent"], "explore")
                self.assertIn("엘앤에프", msg2_fail["content"])
                self.assertIn("에코프로", msg2_fail["content"])
                self.assertNotIn("삼성전기", msg2_fail["content"])

        asyncio.run(run())

    def test_explore_prompt_and_scope_exclude_unrequested_financial_tables_and_boilerplate(self):
        """P08-F1-I2: Explore prompt scope excludes unrequested financial tables and operating-cause boilerplate."""
        evidence = {
            "intent": "explore",
            "theme": {"id": "secondary-battery", "name": "2차전지", "description": "배터리 셀 및 소재"},
            "companies": [COMPANIES["l-and-f"], COMPANIES["ecopro"]],
            "previousCompanies": [
                COMPANIES["samsung-sdi"],
                COMPANIES["lg-energy-solution"],
                COMPANIES["posco-future-m"],
                COMPANIES["ecopro-bm"],
            ],
            "isFollowUpExplore": True,
            "financials": _fake_live_snapshot("l-and-f")["financials"],
            "annualFinancials": _fake_live_snapshot("l-and-f")["annualFinancials"],
            "financialSummary": {"trendSummary": "2025 매출 3.60조 원"},
            "liveQuotes": {"l-and-f": _fake_live_snapshot("l-and-f")},
            "news": _fake_live_snapshot("l-and-f")["news"],
        }
        scoped = select_response_evidence("이거말고 더 없어?", "explore", evidence)
        self.assertEqual(scoped["financials"], [])
        self.assertIsNone(scoped["financialSummary"])
        self.assertEqual(scoped["liveQuotes"], {})
        self.assertEqual(scoped["news"], [])

        prompt = build_evidence_prompt("이거말고 더 없어?", "explore", False, scoped)
        self.assertIn("이전에 이미 안내한 동일 테마 기업", prompt)
        self.assertIn("삼성SDI, LG에너지솔루션, 포스코퓨처엠, 에코프로비엠", prompt)
        self.assertIn("엘앤에프", prompt)
        self.assertIn("에코프로", prompt)
        self.assertNotIn("연도별 결산 실적 원천 표", prompt)
        self.assertNotIn("해당 기간에 연결할 수 있는 사업상 원인이 확인되지 않았습니다", prompt)

    def test_p08_f1_v1_end_to_end_multi_turn_follow_up_explore_and_card_reopen(self):
        """P08-F1-V1 & Counterexample 6: Initial explore -> 2 follow-up explores -> select additional company -> follow-up -> reopen past cards."""
        async def run():
            with patch("backend.services.financial_service.fetch_live_market_data", side_effect=_fake_live_snapshot), \
                 patch("backend.services.orchestrator.generate_groq_response", new=AsyncMock(return_value=None)):
                # Turn 1: Initial theme exploration
                turn1 = await process_chat_message("2차전지 테마 대표 상장주 알려줘")
                conv_id = turn1["conversationId"]
                m1 = turn1["message"]
                self.assertEqual(m1["intent"], "explore")
                self.assertEqual(
                    [c["id"] for c in m1["companies"]],
                    ["samsung-sdi", "lg-energy-solution", "posco-future-m", "ecopro-bm"],
                )
                self.assertTrue(m1["resultId"].startswith("res-"))

                # Turn 2: Follow-up explore #1 ("이거말고 더 없어?")
                turn2 = await process_chat_message("이거말고 더 없어?", conversation_id=conv_id)
                m2 = turn2["message"]
                self.assertEqual(m2["intent"], "explore")
                self.assertEqual([c["id"] for c in m2["companies"]], ["l-and-f", "ecopro"])
                self.assertTrue(m2["resultId"].startswith("res-"))
                self.assertNotEqual(m2["resultId"], m1["resultId"])
                self.assertIn("앞서 살펴본 삼성SDI, LG에너지솔루션, 포스코퓨처엠, 에코프로비엠 외에", m2["content"])
                self.assertIn("엘앤에프", m2["content"])
                self.assertIn("에코프로", m2["content"])

                # Suggestions on Turn 2 must stay in 2차전지 and reference 엘앤에프 / 에코프로
                turn2_sugs = " ".join(s["text"] for s in m2["suggestions"])
                self.assertIn("엘앤에프", turn2_sugs)
                self.assertIn("에코프로", turn2_sugs)
                self.assertNotIn("삼성전자", turn2_sugs)
                self.assertNotIn("반도체", turn2_sugs)
                self.assertNotIn("전력설비", turn2_sugs)

                # Turn 3: Follow-up explore #2 ("다른 관련주는 더 없어?")
                turn3 = await process_chat_message("다른 관련주는 더 없어?", conversation_id=conv_id)
                m3 = turn3["message"]
                self.assertEqual(m3["intent"], "explore")
                self.assertEqual([c["id"] for c in m3["companies"]], ["sk-innovation", "lotte-energy-materials"])
                self.assertTrue(m3["resultId"].startswith("res-"))
                self.assertIn("SK이노베이션", m3["content"])
                self.assertIn("롯데에너지머티리얼즈", m3["content"])

                # Turn 4: Select an additional company from Turn 2 ("엘앤에프 현재 주가와 실적 분석해줘")
                turn4 = await process_chat_message("엘앤에프 현재 주가와 실적 분석해줘", conversation_id=conv_id)
                m4 = turn4["message"]
                self.assertEqual(m4["intent"], "analyze")
                self.assertEqual([c["id"] for c in m4["companies"]], ["l-and-f"])
                self.assertTrue(m4["resultId"].startswith("res-"))

                # Turn 5: Follow-up question on the selected additional company ("그럼 지금 투자 매력도 평가해줘")
                turn5 = await process_chat_message("그럼 지금 투자 매력도 평가해줘", conversation_id=conv_id)
                m5 = turn5["message"]
                self.assertEqual(m5["intent"], "evaluate")
                self.assertEqual([c["id"] for c in m5["companies"]], ["l-and-f"])
                self.assertIn("엘앤에프", m5["content"])

                # Counterexample 6: Reopening past cards from Turn 1, Turn 2, Turn 3 via resultId preserves each snapshot
                res1_stored = await analysis_result_repo.get_result(m1["resultId"])
                res2_stored = await analysis_result_repo.get_result(m2["resultId"])
                res3_stored = await analysis_result_repo.get_result(m3["resultId"])

                canvas1_c0 = resolve_company_view(res1_stored, company_idx=0)
                canvas2_c0 = resolve_company_view(res2_stored, company_idx=0)
                canvas2_c1 = resolve_company_view(res2_stored, company_idx=1)
                canvas3_c1 = resolve_company_view(res3_stored, company_idx=1)

                self.assertEqual(canvas1_c0["company"]["name"], "삼성SDI")
                self.assertEqual(canvas2_c0["company"]["name"], "엘앤에프")
                self.assertEqual(canvas2_c1["company"]["name"], "에코프로")
                self.assertTrue(len(canvas2_c1["annualFinancials"]) >= 2)
                self.assertEqual(canvas3_c1["company"]["name"], "롯데에너지머티리얼즈")
                self.assertTrue(len(canvas3_c1["annualFinancials"]) >= 2)

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
