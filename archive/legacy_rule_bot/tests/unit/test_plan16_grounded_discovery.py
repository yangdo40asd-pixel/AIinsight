"""Plan 16 tests: Two-Track AI Reasoning + Official Fact-Check + Blind Grounded Selection."""
from __future__ import annotations

from datetime import date, datetime
import unittest
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from backend.adapters.dart_business import BusinessDocument, _BusinessSectionParser
from backend.adapters import listed_products
from backend.llm.industry_narrative import read_grounded_discovery_selection
from backend.llm.turn_output import (
    industry_compound_subject_pattern,
    validate_intent_route,
)
from backend.services.chat.routing_policy import (
    is_descriptive_discovery_topic,
    should_invoke_intent_router,
)
from backend.services.chat.topic_expander import decompose_hint_terms
from backend.services.finance.business_evidence import extract_official_business_profile


class Plan16PureStdlibUnitTests(unittest.TestCase):
    def test_head_final_hangul_boundary_blocks_ev_false_positives_and_keeps_compounds(self):
        elec = industry_compound_subject_pattern("전기")
        for bad in ("전기차 충전기", "전기차용 방열제품", "전기충전기", "전기전자 부품", "전기장판"):
            with self.subTest(bad=bad):
                self.assertIsNone(elec.search(bad))
        for ok in ("전기 공급", "전기, 가스", "전기공급", "전기사업"):
            with self.subTest(ok=ok):
                self.assertIsNotNone(elec.search(ok))

        boiler = industry_compound_subject_pattern("보일러")
        for ok in ("콘덴싱보일러", "가정용 보일러", "보일러를 생산", "보일러제조"):
            with self.subTest(ok=ok):
                self.assertIsNotNone(boiler.search(ok))

        apparel = industry_compound_subject_pattern("의류")
        for ok in ("방한의류", "겨울 의류", "의류제조", "의류판매"):
            with self.subTest(ok=ok):
                self.assertIsNotNone(apparel.search(ok))

        ramen = industry_compound_subject_pattern("라면")
        self.assertIsNotNone(ramen.search("짜장라면"))
        self.assertIsNone(ramen.search("주식이라면"))

    def test_decompose_hint_terms_keeps_compact_and_head_noun_never_leading_modifier(self):
        self.assertEqual(decompose_hint_terms(("전기 장판",)), ("전기장판", "장판"))
        self.assertNotIn("전기", decompose_hint_terms(("전기 장판",)))
        self.assertEqual(decompose_hint_terms(("가정용 보일러",)), ("가정용보일러", "보일러"))
        self.assertNotIn("가정용", decompose_hint_terms(("가정용 보일러",)))
        self.assertEqual(decompose_hint_terms(("겨울 의류",)), ("겨울의류", "의류"))
        self.assertNotIn("겨울", decompose_hint_terms(("겨울 의류",)))

    def test_candidate_seeds_schema_validation(self):
        q = "날씨가 추운데 추운 날씨에 관련된 주식을 알려줘"
        valid = (
            '{"route":"industry_discovery","anchorSpan":"추운 날씨","catalogThemeId":null,'
            '"topic":"겨울 난방·방한","themeRationale":"기온 하락 시 가정용 난방과 도시가스, 방한 의류 수요가 늘어나 해당 산업과 연결됩니다.",'
            '"role":"direct","listedOnly":true,"ownProduction":false,'
            '"searchHints":["보일러","도시가스","난방","방한의류"],'
            '"candidateSeeds":["경동나비엔","삼천리","영원무역"],'
            '"altAxes":[]}'
        )
        self.assertEqual(validate_intent_route(valid, question=q), [])

        too_many = valid.replace(
            '["경동나비엔","삼천리","영원무역"]',
            '["A사","B사","C사","D사","E사","F사","G사"]',
        )
        self.assertEqual(validate_intent_route(too_many, question=q), ["invalid_intent_route_candidate_seeds"])

        forbidden_ticker = valid.replace('"경동나비엔"', '"009450"')
        self.assertEqual(validate_intent_route(forbidden_ticker, question=q), ["forbidden_intent_route_candidate_seed"])

    def test_routing_policy_routes_cold_weather_and_krx_zero_direct_match(self):
        self.assertTrue(is_descriptive_discovery_topic("추운 날씨"))
        self.assertTrue(is_descriptive_discovery_topic("높은 금리"))
        self.assertFalse(is_descriptive_discovery_topic("방산"))
        self.assertFalse(is_descriptive_discovery_topic("반도체 장비"))

        # Cold weather with background clause must route to AI intent_router
        res_cold = {
            "intent": "general",
            "responseMode": "industry_discovery",
            "industryDiscovery": {
                "topic": "추운 날씨",
                "role": "direct",
                "listedOnly": True,
                "background": "날씨가 추운데",
            },
        }
        decision = should_invoke_intent_router("날씨가 추운데 추운 날씨에 관련된 주식을 알려줘", res_cold)
        self.assertTrue(decision.use_ai_router)
        self.assertEqual(decision.reason, "descriptive_discovery_topic")

        # Clean nominal topic with 0 KRX direct matches routes to AI intent_router
        res_zero = {
            "intent": "general",
            "responseMode": "industry_discovery",
            "industryDiscovery": {"topic": "날씨", "role": "direct", "listedOnly": True},
        }
        d_zero = should_invoke_intent_router("날씨 관련주 알려줘", res_zero, krx_direct_hits=0)
        self.assertTrue(d_zero.use_ai_router)
        self.assertEqual(d_zero.reason, "krx_zero_direct_match")

        # Clean nominal topic with >=1 KRX direct hits stays fast-path
        d_hit = should_invoke_intent_router("반려동물 관련주 알려줘", res_zero, krx_direct_hits=3)
        self.assertFalse(d_hit.use_ai_router)

    def test_dart_parser_skips_numeric_only_rows_and_profile_extracts_core_business(self):
        html = (
            "<section-1><title>II. 사업의 내용</title>"
            "<tr><td>2024</td><td>100,000</td><td>50.5%</td></tr>"
            "<tr><td>---</td><td>12,345</td><td>67,890</td></tr>"
            "<p>당사는 가정용 콘덴싱보일러 및 온수기를 제조·판매하는 사업을 영위하고 있습니다.</p>"
            "<p>당사는 향후 신규 우주 사업을 검토할 예정입니다.</p>"
            "<tr><td>제품</td><td>콘덴싱보일러 및 난방기기</td><td>매출비중 82%</td></tr>"
            "</section-1>"
        )
        parser = _BusinessSectionParser()
        parser.feed(html)
        parser.close()
        # Pure numeric rows were skipped before consuming _MAX_PASSAGES
        self.assertEqual(len(parser.paragraphs), 3)
        self.assertFalse(any("100,000" in p for p in parser.paragraphs))

        doc = BusinessDocument(
            ticker="009450",
            company_name="경동나비엔",
            corp_code="00100001",
            receipt="20260331000001",
            title="사업보고서 (2025.12)",
            published_on=date(2026, 3, 31),
            url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260331000001",
            paragraphs=tuple(parser.paragraphs),
        )
        profile = extract_official_business_profile(doc, ("겨울 난방", "보일러"))
        self.assertIsNotNone(profile)
        self.assertFalse(profile["isHoldingOnly"])
        self.assertIn("보일러", profile["matchedTerms"])
        all_snips = " ".join(s["snippet"] for s in [profile["evidence"], *profile["detailEvidence"]])
        self.assertIn("콘덴싱보일러", all_snips)
        self.assertNotIn("검토할 예정", all_snips)

        # Pure holding company detection
        holding_doc = BusinessDocument(
            ticker="000111",
            company_name="가상지주",
            corp_code="00100002",
            receipt="20260331000002",
            title="사업보고서 (2025.12)",
            published_on=date(2026, 3, 31),
            url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260331000002",
            paragraphs=("당사는 자회사 지분 관리 및 배당수익 중심의 지주사업을 영위하고 있습니다.",),
        )
        holding_profile = extract_official_business_profile(holding_doc, ("보일러", "도시가스"))
        self.assertIsNotNone(holding_profile)
        self.assertTrue(holding_profile["isHoldingOnly"])

    def test_grounded_selection_partial_acceptance_and_empty_acceptance(self):
        request = {
            "topic": "겨울 난방·방한",
            "maxSelect": 5,
            "candidates": [
                {
                    "id": "1",
                    "company": "경동나비엔",
                    "product": "콘덴싱보일러",
                    "passages": [
                        {
                            "id": "dart-1",
                            "text": "당사는 가정용 콘덴싱보일러와 온수매트를 제조 및 판매하는 난방기기 사업을 영위하고 있습니다.",
                        }
                    ],
                },
                {
                    "id": "2",
                    "company": "가상충전",
                    "product": "전기차 충전기",
                    "passages": [
                        {
                            "id": "dart-2",
                            "text": "당사는 전기차 급속 충전기를 제조 및 판매하고 있습니다.",
                        }
                    ],
                },
            ],
        }
        # 1. Partial acceptance: item 1 is valid, item 2 invents a number ("99%") -> item 1 KEPT!
        mixed_json = (
            '{"items":['
            '{"id":"1","source":"dart-1","quote":"가정용 콘덴싱보일러와 온수매트를 제조 및 판매하는 난방기기 사업",'
            '"text":"겨울철 난방 수요와 직접 맞닿아 있는 가정용 콘덴싱보일러와 온수매트 제조·판매 사업을 영위하고 있습니다."},'
            '{"id":"2","source":"dart-2","quote":"전기차 급속 충전기를 제조 및 판매하고 있습니다",'
            '"text":"전기차 급속 충전기 점유율 99%를 기록한 기업입니다."}'
            ']}'
        )
        accepted, findings = read_grounded_discovery_selection(mixed_json, request)
        self.assertEqual(len(accepted), 1)
        self.assertEqual(accepted[0]["id"], "1")
        self.assertTrue(findings)

        # 2. Intentional empty acceptance (counterexample where no candidate matches)
        empty_accepted, empty_findings = read_grounded_discovery_selection('{"items":[]}', request)
        self.assertEqual(empty_accepted, [])
        self.assertEqual(empty_findings, [])

        # 3. Cross-company leakage rejected
        leak_json = (
            '{"items":[{"id":"1","source":"dart-1","quote":"가정용 콘덴싱보일러와 온수매트를 제조 및 판매하는 난방기기 사업",'
            '"text":"가상충전과 함께 콘덴싱보일러 사업을 영위하고 있습니다."}]}'
        )
        leak_accepted, leak_findings = read_grounded_discovery_selection(leak_json, request)
        self.assertEqual(leak_accepted, [])
        self.assertTrue(any("company_mismatch" in f for f in leak_findings))

    def test_krx_item_splitting_and_exact_lookup(self):
        rows = (
            ("경동나비엔", "009450", "콘덴싱보일러, 온수기, 온수매트", "가정용 기기 제조업"),
            ("삼천리", "004690", "도시가스 공급, 집단에너지", "연료용 가스 제조 및 배관공급업"),
            ("채비", "0011T0", "전기차 충전 서비스, 전기차 충전기", "전동기 제조업"),
        )
        with patch.object(listed_products, "_cache", rows), patch.object(listed_products, "_expires", float("inf")):
            self.assertEqual(
                listed_products.cached_direct_match_count(industry_compound_subject_pattern("추운 날씨")),
                0,
            )
            self.assertEqual(
                listed_products.cached_direct_match_count(industry_compound_subject_pattern("보일러")),
                1,
            )
            exact = listed_products.lookup_listed_company_by_name("경동나비엔")
            self.assertIsNotNone(exact)
            self.assertEqual(exact["ticker"], "009450")
            # Abbreviation / partial name must NOT fuzzy-match
            self.assertIsNone(listed_products.lookup_listed_company_by_name("나비엔"))
            self.assertIsNone(listed_products.lookup_listed_company_by_name("유니클로"))

        matched = listed_products.match_listed_products(
            rows,
            industry_compound_subject_pattern("겨울 난방"),
            (
                industry_compound_subject_pattern("보일러"),
                industry_compound_subject_pattern("도시가스"),
                industry_compound_subject_pattern("전기"),
            ),
        )
        names = [r["name"] for r in matched]
        self.assertEqual(names, ["경동나비엔", "삼천리"])
        self.assertNotIn("채비", names)


class Plan16TwoTrackAsyncTests(IsolatedAsyncioTestCase):
    async def test_cold_weather_two_track_e2e_two_llm_calls_no_ev_no_groq_web_search(self):
        from backend.adapters import industry_web
        from backend.adapters.world_market import MarketNewsBatch
        from backend.services.chat.orchestrator import process_chat_message
        from backend.services.chat.topic_expander import clear_topic_expansion_cache
        from db.repositories import InMemoryAnalysisResultRepository, InMemoryConversationRepository

        clear_topic_expansion_cache()
        krx_rows = (
            ("경동나비엔", "009450", "콘덴싱보일러, 온수기, 온수매트", "가정용 기기 제조업"),
            ("삼천리", "004690", "도시가스 공급", "연료용 가스 제조 및 배관공급업"),
            ("영원무역", "111770", "아웃도어 의류, 방한의류 OEM", "봉제의복 제조업"),
            ("영원무역홀딩스", "009970", "지주사업", "기타 금융업"),
            ("채비", "0011T0", "전기차 충전기, 전기차 충전 서비스", "전동기 제조업"),
        )
        docs = {
            "009450": BusinessDocument(
                ticker="009450",
                company_name="경동나비엔",
                corp_code="00100001",
                receipt="20260331000001",
                title="사업보고서 (2025.12)",
                published_on=date(2026, 3, 31),
                url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260331000001",
                paragraphs=("당사는 가정용 콘덴싱보일러와 온수매트를 제조·판매하는 난방기기 사업을 영위하고 있습니다.",),
            ),
            "004690": BusinessDocument(
                ticker="004690",
                company_name="삼천리",
                corp_code="00100002",
                receipt="20260331000002",
                title="사업보고서 (2025.12)",
                published_on=date(2026, 3, 31),
                url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260331000002",
                paragraphs=("당사는 경기 및 인천 지역에 도시가스를 공급하는 사업을 영위하고 있습니다.",),
            ),
            "111770": BusinessDocument(
                ticker="111770",
                company_name="영원무역",
                corp_code="00100003",
                receipt="20260331000003",
                title="사업보고서 (2025.12)",
                published_on=date(2026, 3, 31),
                url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260331000003",
                paragraphs=("당사는 글로벌 아웃도어 브랜드용 방한의류 및 기능성 의류를 제조·수출하고 있습니다.",),
            ),
            "009970": BusinessDocument(
                ticker="009970",
                company_name="영원무역홀딩스",
                corp_code="00100004",
                receipt="20260331000004",
                title="사업보고서 (2025.12)",
                published_on=date(2026, 3, 31),
                url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260331000004",
                paragraphs=("당사는 자회사 지분 관리 및 배당수익 중심의 지주사업을 영위하고 있습니다.",),
            ),
        }
        router_json = (
            '{"route":"industry_discovery","anchorSpan":"추운 날씨","catalogThemeId":null,'
            '"topic":"겨울 난방·방한",'
            '"themeRationale":"기온 하락으로 가정용 난방기기와 도시가스, 방한의류 수요가 집중되는 계절 산업과 연결됩니다.",'
            '"role":"direct","listedOnly":true,"ownProduction":false,'
            '"searchHints":["보일러","도시가스","방한의류"],'
            '"candidateSeeds":["경동나비엔","삼천리","영원무역","영원무역홀딩스","유니클로"],'
            '"altAxes":[{"topic":"겨울 방한 의류","searchHints":["패딩","방한의류"],"label":"겨울 방한 의류 상장사 보기"}]}'
        )

        async def _fake_stage2(question, intent, topic_switched, evidence, history=None):
            req = evidence.get("groundedDiscoverySelect")
            if not req:
                return None
            # Verify Blind contract & holding-company/unlisted filtering
            names_in_bundle = [c["company"] for c in req["candidates"]]
            self.assertNotIn("채비", names_in_bundle)
            self.assertNotIn("유니클로", names_in_bundle)
            self.assertNotIn("영원무역홀딩스", names_in_bundle)
            items = []
            for cand in req["candidates"]:
                first_passage = cand["passages"][0]
                snippet = first_passage["text"]
                items.append({
                    "id": cand["id"],
                    "source": first_passage["id"],
                    "quote": snippet[:60],
                    "text": f"추운 날씨에 따른 난방·방한 수요와 맞닿아 있으며, 공시상 {snippet[:120]}",
                })
            import json
            return {"text": json.dumps({"items": items}, ensure_ascii=False), "provider": "gemini", "mode": "gemini"}

        with patch.object(listed_products, "_cache", krx_rows), \
                patch.object(listed_products, "_expires", float("inf")), \
                patch.object(listed_products, "_last_status", "available"), \
                patch("backend.services.chat.orchestrator.conversation_repo", InMemoryConversationRepository()), \
                patch("backend.services.chat.orchestrator.analysis_result_repo", InMemoryAnalysisResultRepository()), \
                patch("backend.services.chat.intent_router.generate_response",
                      AsyncMock(return_value={"text": router_json, "provider": "gemini", "mode": "gemini"})) as router_llm, \
                patch("backend.services.chat.turn_planning.generate_response", AsyncMock()) as topic_plan_llm, \
                patch("backend.services.chat.topic_expander.generate_response", AsyncMock()) as expand_llm, \
                patch("backend.services.chat.industry_discovery.generate_response", AsyncMock(side_effect=_fake_stage2)) as stage2_llm, \
                patch("backend.services.chat.industry_answer.generate_response", AsyncMock()) as narrative_llm, \
                patch("backend.services.chat.industry_discovery.fetch_market_news",
                      AsyncMock(return_value=MarketNewsBatch([]))), \
                patch("backend.services.chat.industry_discovery.search_business_pages",
                      AsyncMock(return_value=industry_web.BusinessLookup([], []))) as groq_web, \
                patch("backend.services.chat.industry_discovery.dart_api_key", return_value="test-key"), \
                patch("backend.services.chat.industry_discovery.load_business_documents", AsyncMock(return_value=docs)), \
                patch("backend.services.chat.context_resolver.search_krx_stock_sync", return_value=None):
            reply = await process_chat_message(
                "날씨가 추운데 추운 날씨에 관련된 주식을 알려줘",
                session_id="plan16-cold-weather",
            )

        # Strict 2-LLM call budget: intent_router (1) + groundedDiscoverySelect (1) = 2 total!
        router_llm.assert_awaited_once()
        stage2_llm.assert_awaited_once()
        topic_plan_llm.assert_not_awaited()
        expand_llm.assert_not_awaited()
        narrative_llm.assert_not_awaited()
        groq_web.assert_not_awaited()

        content = reply["message"]["content"]
        self.assertIn("경동나비엔", content)
        self.assertIn("삼천리", content)
        self.assertIn("영원무역", content)
        self.assertNotIn("채비", content)
        self.assertNotIn("유니클로", content)
        self.assertNotIn("영원무역홀딩스", content)

    async def test_stage2_empty_rejection_and_more_pagination_exclude_first(self):
        from backend.services.chat.industry_discovery import (
            _run_grounded_discovery_selection, _select_balanced_directory_slots,
        )

        # Verify IDF + Round-Robin + exclude-first pagination
        broad_rows = [
            {"name": f"광범위{i}", "ticker": f"10000{i}", "products": "광범위제품", "field": "product",
             "matchPriority": 1, "matchedTerm": "광범위", "termDocFreq": 20}
            for i in range(6)
        ]
        narrow_rows = [
            {"name": f"핵심{i}", "ticker": f"20000{i}", "products": "핵심제품", "field": "product",
             "matchPriority": 2, "matchedTerm": "핵심", "termDocFreq": 2}
            for i in range(2)
        ]
        # Round 1: exclude empty -> narrow (higher IDF) goes first, interleaved with broad
        first_page = _select_balanced_directory_slots([*broad_rows, *narrow_rows], set(), limit=4)
        self.assertEqual([r["name"] for r in first_page], ["핵심0", "광범위0", "핵심1", "광범위1"])

        # Round 2 (action="more"): exclude first_page BEFORE slicing -> returns next unseen rows
        exclude = {r["name"].casefold() for r in first_page}
        second_page = _select_balanced_directory_slots([*broad_rows, *narrow_rows], exclude, limit=4)
        self.assertEqual([r["name"] for r in second_page], ["광범위2", "광범위3", "광범위4", "광범위5"])

        name = "하늘장비"
        company = {"name": name, "ticker": "123456", "products": "보일러"}
        evidence = {"sourceId": "official-1", "snippet": "당사는 가정용 보일러를 제조하고 있습니다."}
        profiles = {name: {"evidence": evidence, "matchedTerms": ["보일러"], "isHoldingOnly": False}}
        with patch("backend.services.chat.industry_discovery.generate_response") as model:
            model.return_value = {"text": '{"items":[]}', "mode": "gemini"}
            args = ("가정용 보일러 관련주", {"topic": "보일러"}, [company], profiles, [], [], {}, ())
            # Plan17 adds a fourth value, the selection status.
            selected, meta, _, status = await _run_grounded_discovery_selection(*args)
            self.assertEqual(selected, [])
            self.assertFalse(meta["groundedFallback"])
            self.assertEqual(status, "empty_selection")

            model.return_value = {"mode": "timeout"}
            selected, meta, _, status = await _run_grounded_discovery_selection(*args)
            self.assertEqual([item["name"] for item in selected], [name])
            self.assertTrue(meta["groundedFallback"])


if __name__ == "__main__":
    unittest.main()
