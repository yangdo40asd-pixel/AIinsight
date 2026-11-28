"""Pure-stdlib unit tests for Plan 15: AI-first routing policy and unified intent schema validation."""
from __future__ import annotations

import unittest

from backend.llm.turn_output import validate_intent_route
from backend.services.chat.routing_policy import (
    is_descriptive_discovery_topic,
    should_invoke_intent_router,
)


class Plan15RoutingPolicyUnitTests(unittest.TestCase):
    def test_descriptive_topic_detection_targets_verb_clauses_not_clean_nouns(self):
        for descriptive in (
            "불 끄는 장비",
            "자영업자를 돕는 서비스",
            "탄소를 줄이는 기술",
            "노인을 돌보는 로봇",
            "물 끓이는 기계",
        ):
            with self.subTest(descriptive=descriptive):
                self.assertTrue(is_descriptive_discovery_topic(descriptive))

        for nominal in (
            "방산",
            "전기자전거",
            "컴퓨터 부품",
            "반도체 장비",
            "짜장라면",
            "가정간편식",
            "4계절",
            "거울",
            "배터리 재활용",
        ):
            with self.subTest(nominal=nominal):
                self.assertFalse(is_descriptive_discovery_topic(nominal))

    def test_fast_path_vs_ai_first_decision_boundaries(self):
        # 1. scope_clarification always goes to AI-first
        d_scope = should_invoke_intent_router(
            "요즘 자영업자들이 힘든거 같은데 자영업자들을 돕는 기업들을 추천해줘",
            {"intent": "general", "responseMode": "scope_clarification"},
        )
        self.assertTrue(d_scope.use_ai_router)
        self.assertEqual(d_scope.reason, "scope_clarification")

        # 2. Descriptive verb-phrase discovery goes to AI-first for semantic normalization
        d_desc = should_invoke_intent_router(
            "불 끄는 장비 만드는 회사 알려줘",
            {
                "intent": "general",
                "responseMode": "industry_discovery",
                "industryDiscovery": {"topic": "불 끄는 장비", "role": "manufacturing", "listedOnly": False},
            },
        )
        self.assertTrue(d_desc.use_ai_router)
        self.assertEqual(d_desc.reason, "descriptive_discovery_topic")

        # 3. Clean nominal discovery, strict ownProduction, follow-up actions, catalog explore, analyze stay fast-path
        fast_cases = [
            (
                "방산 사업 관련 테마주를 알려줘",
                {"intent": "general", "responseMode": "industry_discovery", "industryDiscovery": {"topic": "방산", "role": "direct"}},
            ),
            (
                "불 끄는 장비 직접 제조하는 상장사만",
                {"intent": "general", "responseMode": "industry_discovery", "industryDiscovery": {"topic": "불 끄는 장비", "ownProduction": True}},
            ),
            (
                "다른 업체도 있어?",
                {"intent": "general", "responseMode": "industry_discovery", "industryDiscovery": {"topic": "불 끄는 장비", "action": "more"}},
            ),
            (
                "반도체 관련주 알려줘",
                {"intent": "explore", "responseMode": "", "targetThemeId": "semiconductor"},
            ),
            (
                "삼성전자 최근 실적 어때?",
                {"intent": "analyze", "responseMode": "", "targetCompanyIds": ["samsung-elec"]},
            ),
        ]
        for msg, resolution in fast_cases:
            with self.subTest(msg=msg):
                decision = should_invoke_intent_router(msg, resolution)
                self.assertFalse(decision.use_ai_router)


class Plan15IntentSchemaValidationTests(unittest.TestCase):
    def test_catalog_theme_validation_and_grounding(self):
        q_power = "AI 데이터센터 때문에 전기가 부족하다는데 관련 기업 있어?"
        valid_catalog = (
            '{"route":"catalog_theme","anchorSpan":"전기가 부족","catalogThemeId":"power-infra",'
            '"themeRationale":"AI 데이터센터 전력 수요 확대와 직접 연결되는 전력설비·변압기·전력망 테마입니다."}'
        )
        self.assertEqual(validate_intent_route(valid_catalog, question=q_power), [])

        # Unknown catalog theme rejected
        bad_theme = (
            '{"route":"catalog_theme","anchorSpan":"전기가 부족","catalogThemeId":"bio-healthcare",'
            '"themeRationale":"헬스케어 테마입니다."}'
        )
        self.assertEqual(validate_intent_route(bad_theme, question=q_power), ["invalid_intent_route_catalog_theme"])

        # Ungrounded off-topic catalog match rejected
        off_topic = (
            '{"route":"catalog_theme","anchorSpan":"","catalogThemeId":"semiconductor",'
            '"themeRationale":"반도체 테마입니다."}'
        )
        self.assertEqual(validate_intent_route(off_topic, question="이모티콘을 두 개 그려줄래?"), ["ungrounded_intent_route_topic"])

        # Ticker / buy-recommendation inside themeRationale rejected
        bad_rationale = (
            '{"route":"catalog_theme","anchorSpan":"전기가 부족","catalogThemeId":"power-infra",'
            '"themeRationale":"267260 매수 추천합니다."}'
        )
        self.assertEqual(validate_intent_route(bad_rationale, question=q_power), ["forbidden_intent_route_rationale"])

    def test_industry_discovery_with_rationale_and_alt_axes_validation(self):
        q = "요즘 자영업자들이 힘든거 같은데 자영업자들을 돕는 기업들을 추천해줘"
        valid_payload = (
            '{"route":"industry_discovery","anchorSpan":"자영업자들을 돕는","catalogThemeId":null,'
            '"topic":"자영업자 매장 운영·결제 지원",'
            '"themeRationale":"소상공인 매장 운영 부담을 줄이는 결제 단말기·무인 키오스크 산업과 연결됩니다.",'
            '"role":"direct","listedOnly":true,"ownProduction":false,'
            '"searchHints":["POS","결제 단말기","키오스크","전자결제"],'
            '"altAxes":['
            '{"topic":"식자재 유통","searchHints":["식자재","급식","식품유통"],"label":"식자재 유통 상장사 보기"},'
            '{"topic":"배달·매장 플랫폼","searchHints":["배달","O2O"],"label":"매장 플랫폼 보기"}'
            ']}'
        )
        self.assertEqual(validate_intent_route(valid_payload, question=q), [])

        # Forbidden term inside altAxes rejected
        bad_axis = (
            '{"route":"industry_discovery","anchorSpan":"자영업자들을 돕는","topic":"자영업자 지원",'
            '"role":"direct","listedOnly":true,"ownProduction":false,"searchHints":["POS"],'
            '"altAxes":[{"topic":"식자재 수혜주","searchHints":["식자재"],"label":"보기"}]}'
        )
        self.assertEqual(validate_intent_route(bad_axis, question=q), ["forbidden_intent_route_alt_axis"])

        # More than 2 altAxes rejected
        too_many_axes = (
            '{"route":"industry_discovery","anchorSpan":"자영업자들을 돕는","topic":"자영업자 지원",'
            '"role":"direct","listedOnly":true,"ownProduction":false,"searchHints":["POS"],'
            '"altAxes":['
            '{"topic":"식자재 유통","searchHints":["식자재"]},'
            '{"topic":"배달 플랫폼","searchHints":["배달"]},'
            '{"topic":"창업 지원","searchHints":["프랜차이즈"]}'
            ']}'
        )
        self.assertEqual(validate_intent_route(too_many_axes, question=q), ["invalid_intent_route_alt_axes"])

    def test_ascii_acronym_compound_matching_and_generic_modifier_guard(self):
        from backend.llm.turn_output import industry_compound_subject_pattern
        from backend.services.chat.discovery_diagnostics import DiscoveryDiagnostics, format_empty_discovery
        from backend.services.chat.question_scope import company_discovery_request

        # 1. Evaluative modifier phrases like '살만한 테마주' must NOT become a fake topic
        self.assertIsNone(
            company_discovery_request("날씨가 추워졌는데 날씨가 추워졌을때 살만한 테마주를 알려줘")
        )
        self.assertIsNone(
            company_discovery_request("요즘 눈여겨볼 만한 관련주 알려줘")
        )
        # Real sector after background stays intact
        real_bg = company_discovery_request("유가가 올랐는데 항공 관련 상장사 알려줘")
        self.assertIsNotNone(real_bg)
        self.assertEqual(real_bg["topic"], "항공")

        # 2. ASCII acronyms match Korean-attached KRX registry strings without English false positives
        pos_pat = industry_compound_subject_pattern("POS")
        self.assertTrue(pos_pat.search("스마트POS단말기"))
        self.assertTrue(pos_pat.search("POS 시스템"))
        self.assertIsNone(pos_pat.search("DEPOSIT"))

        van_pat = industry_compound_subject_pattern("VAN")
        self.assertTrue(van_pat.search("신용카드VAN서비스"))
        self.assertIsNone(van_pat.search("ADVANCE"))

        pcb_pat = industry_compound_subject_pattern("PCB")
        self.assertTrue(pcb_pat.search("다층PCB 제조"))
        self.assertIsNone(pcb_pat.search("APCBX"))

        # 3. Partial DART misses (7/8 read) should NOT falsely blame DART unavailability
        req = {"topic": "무인항공기", "role": "manufacturing", "listedOnly": True, "ownProduction": False}
        partial_diag = DiscoveryDiagnostics(
            articles_fetched=4, queries_total=2, filings_requested=8, filings_read=7, rejected_by_role=2,
        )
        msg, chips = format_empty_discovery(req, partial_diag)
        self.assertNotIn("공시를 확인하지 못했어요", msg)
        self.assertTrue(any(c["id"] == "relax-role-filter" for c in chips))

    def test_expanded_terms_llm_extraction_and_service_business_verbs(self):
        from backend.llm.turn_output import read_industry_companies_detailed
        from backend.services.finance.business_evidence import BusinessDocument, find_official_activity

        # 1. LLM article extraction matches expandedTerms + service/solution verbs ('제공', '구축', '보급')
        req = {
            "topic": "무인 주문",
            "role": "direct",
            "listedOnly": True,
            "expandedTerms": ["키오스크", "POS", "결제"],
            "articles": [
                {
                    "id": "industry-1",
                    "title": "포스뱅크, 매장용 키오스크 솔루션 보급 확대",
                    "excerpt": "포스뱅크는 전국 소상공인 매장에 키오스크 솔루션을 제공하고 있다.",
                },
                {
                    "id": "industry-2",
                    "title": "다른회사, 키오스크 도입 검토",
                    "excerpt": "다른회사는 키오스크를 제공받을 예정이다.",
                },
            ],
        }
        llm_output = (
            '{"companies":['
            '{"name":"포스뱅크","role":"business","product":"키오스크","source":"industry-1",'
            '"quote":"포스뱅크는 전국 소상공인 매장에 키오스크 솔루션을 제공하고 있다."},'
            '{"name":"다른회사","role":"business","product":"키오스크","source":"industry-2",'
            '"quote":"다른회사는 키오스크를 제공받을 예정이다."}'
            ']}'
        )
        companies, findings, rejected = read_industry_companies_detailed(llm_output, req)
        self.assertEqual(len(companies), 1)
        self.assertEqual(companies[0]["name"], "포스뱅크")
        self.assertEqual(findings, ["unbound_industry_activity"])
        self.assertEqual(len(rejected), 1)
        self.assertEqual(rejected[0]["name"], "다른회사")
        self.assertEqual(rejected[0]["reason"], "unbound_industry_activity")

        # 2. ownProduction=True must NOT relax subject to expandedTerms
        strict_req = {**req, "role": "manufacturing", "ownProduction": True}
        strict_companies, strict_findings, _ = read_industry_companies_detailed(llm_output, strict_req)
        self.assertEqual(strict_companies, [])
        self.assertTrue(strict_findings)

        # 3. DART find_official_activity accepts '제공/구축/보급' under business role, rejects third-party/passive
        from datetime import date
        doc = BusinessDocument(
            ticker="276240",
            company_name="포스뱅크",
            corp_code="01122334",
            receipt="20260331000001",
            title="사업보고서 (2025.12)",
            published_on=date(2026, 3, 31),
            url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260331000001",
            paragraphs=("당사는 소상공인 매장에 키오스크 서비스를 제공하고 있습니다.",),
        )
        proof = find_official_activity(doc, "키오스크", ("manufacturing", "development", "supply", "business", "release"))
        self.assertIsNotNone(proof)
        self.assertEqual(proof["role"], "business")

        third_party_doc = BusinessDocument(
            ticker="999991",
            company_name="협업상사",
            corp_code="01122335",
            receipt="20260331000002",
            title="사업보고서 (2025.12)",
            published_on=date(2026, 3, 31),
            url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260331000002",
            paragraphs=("당사는 키오스크를 제공하는 업체와 협력하고 있습니다.",),
        )
        self.assertIsNone(
            find_official_activity(third_party_doc, "키오스크", ("manufacturing", "development", "supply", "business", "release"))
        )

    def test_flash_default_structural_business_clause_and_richer_narratives(self):
        import json
        import os
        from datetime import date
        from unittest.mock import patch
        from backend.config import gemini_settings
        from backend.llm.industry_narrative import read_industry_narrative
        from backend.llm.turn_output import industry_activity_supported, industry_compound_subject_pattern
        from backend.services.chat.discovery_diagnostics import DiscoveryDiagnostics, format_empty_discovery
        from backend.services.finance.business_evidence import BusinessDocument, find_official_activity

        # 1. Default Gemini model switched from flash-lite to standard gemini-3.5-flash
        with patch.dict(os.environ, {"GEMINI_API_KEY": "k", "GEMINI_MODEL": ""}, clear=False):
            self.assertEqual(gemini_settings().model, "gemini-3.5-flash")

        # 2. Structural Korean SOV business clause accepts real DART/news phrasing with comma lists & modifiers
        real_dart = BusinessDocument(
            ticker="276240",
            company_name="포스뱅크",
            corp_code="01122334",
            receipt="20260331000020",
            title="사업보고서 (2025.12)",
            published_on=date(2026, 3, 31),
            url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260331000020",
            paragraphs=(
                "당사는 POS 단말기, 키오스크, 프린터 등 리테일 솔루션을 전 세계 80여 개국에 제조 및 판매하고 있습니다.",
            ),
        )
        proof = find_official_activity(real_dart, "POS", ("manufacturing", "development", "supply", "business", "release"))
        self.assertIsNotNone(proof)

        # Copula / identity predicate also passes structurally
        copula_art = {"title": "", "excerpt": "한국결제는 소상공인 매장 대상 전자결제 및 VAN 대행 서비스를 주력으로 하는 기업입니다."}
        self.assertTrue(industry_activity_supported(
            copula_art, "한국결제", industry_compound_subject_pattern("VAN"), "business", copula_art["excerpt"],
        ))

        # Safety counterexamples MUST remain blocked (consumer/buyer, parts, partnership, stock-price noise, future)
        blocked_cases = [
            ("카페체인은 키오스크를 도입해 매장 효율을 높였다.", "카페체인", "키오스크"),
            ("부품상사는 POS 부품을 전 세계에 판매하고 있습니다.", "부품상사", "POS"),
            ("협업상사는 키오스크 전문 기업과 전략적 제휴를 체결했다.", "협업상사", "키오스크"),
            ("테마상사는 키오스크 관련주로 부각되며 주가가 급등했다.", "테마상사", "키오스크"),
            ("계획상사는 키오스크 시장 진출을 검토할 예정이다.", "계획상사", "키오스크"),
        ]
        for excerpt, name, term in blocked_cases:
            self.assertFalse(
                industry_activity_supported(
                    {"title": "", "excerpt": excerpt}, name, industry_compound_subject_pattern(term), "business", excerpt,
                ),
                msg=f"Must block non-provider claim: {excerpt}",
            )

        # 3. Richer multi-sentence grounded narrative (>185 chars, <=360 chars) is accepted cleanly
        passage = (
            "포스뱅크 사업보고서 (2025.12)\n"
            "당사는 POS 단말기, 키오스크, 프린터 등 리테일 솔루션을 전 세계 80여 개국에 제조 및 판매하고 있습니다. "
            "외식업과 소매업 매장의 무인 주문과 결제 효율화를 지원하는 전용 단말기 라인업을 보유하고 있습니다."
        )
        rich_text = (
            "포스뱅크는 POS 단말기, 키오스크, 프린터 등 리테일 솔루션을 전 세계 80여 개국에 제조 및 판매하는 사업을 영위하고 있습니다. "
            "특히 외식업과 소매업 매장의 무인 주문과 결제 효율화를 지원하는 전용 단말기 라인업을 보유하고 있습니다. "
            "공시된 사업 내용상 매장 현장의 무인 주문·결제 운영 부담을 낮추는 실무 솔루션 공급과 맞닿아 있습니다."
        )
        self.assertGreater(len(rich_text), 190)
        narrative_req = {
            "topic": "소상공인 매장 운영·결제 지원",
            "candidates": [{
                "id": "1",
                "company": "포스뱅크",
                "role": "business",
                "product": "키오스크",
                "usage": "",
                "passages": [{"id": "dart-1", "text": passage}],
                "primarySource": "dart-1",
                "requiredSources": [],
            }],
        }
        payload = json.dumps({
            "items": [{
                "id": "1",
                "source": "dart-1",
                "quote": "당사는 POS 단말기, 키오스크, 프린터 등 리테일 솔루션을 전 세계 80여 개국에 제조 및 판매하고 있습니다.",
                "text": rich_text,
            }]
        }, ensure_ascii=False)
        out, findings = read_industry_narrative(payload, narrative_req)
        self.assertEqual(findings, [])
        self.assertEqual(out["1"][0], rich_text)

        # 4. Empty discovery with rationale/hints/altAxes explains context instead of 1-line stub
        empty_msg, _ = format_empty_discovery(
            {
                "topic": "무인 주문",
                "role": "direct",
                "listedOnly": True,
                "themeRationale": "소상공인 매장의 인건비와 운영 부담을 줄이는 결제·주문 자동화 영역과 연결됩니다.",
                "searchHints": ["POS", "키오스크"],
                "altAxes": [{"topic": "상업용 식자재 유통"}],
            },
            DiscoveryDiagnostics(queries_total=3, articles_fetched=10),
        )
        self.assertIn("인건비와 운영 부담", empty_msg)
        self.assertIn("POS, 키오스크", empty_msg)
        self.assertIn("상업용 식자재 유통", empty_msg)


if __name__ == "__main__":
    unittest.main()


