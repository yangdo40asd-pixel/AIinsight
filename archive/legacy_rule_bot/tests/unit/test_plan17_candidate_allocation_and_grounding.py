"""Plan 17 regression & S01-S07 contract tests: multi-domain allocation, DART evidence, grounding, and diagnostics."""
from __future__ import annotations

import json
from datetime import date, datetime
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from backend.adapters.world_market import MarketNewsBatch
from backend.core.time import KST
from backend.llm.industry_narrative import read_grounded_discovery_selection
from backend.llm.turn_output import GROUNDED_SELECTION_MAX_CHARS, read_json, validate_intent_route
from backend.services.chat.context_resolver import resolve_context
from backend.services.chat.discovery_diagnostics import DiscoveryDiagnostics, format_empty_discovery
from backend.services.chat.industry_context import INDUSTRY_FOCUS, industry_followup, normalize_user_message
from backend.services.chat.industry_discovery import (
    _allocate_shared_domain_slots,
    _run_grounded_discovery_selection,
    discover_industry_companies,
)
from backend.services.chat.intent_router import infer_ambiguous_intent
from backend.services.chat.routing_policy import RoutingDecision, should_invoke_intent_router
from backend.services.finance.business_evidence import BusinessDocument, extract_official_business_profile
from frontend.components.chat_view import ChatViewController
from frontend.components.pipeline_trace_modal import failure_category_visual


def _doc(
    ticker: str,
    company_name: str,
    body: str,
    *,
    report_name: str = "사업보고서 (2025.12)",
    filing_date: str = "2026-03-31",
) -> BusinessDocument:
    paragraphs = tuple(line.strip() for line in body.splitlines() if line.strip())
    return BusinessDocument(
        ticker=ticker,
        company_name=company_name,
        corp_code=f"00{ticker}",
        receipt=f"2026033100{ticker}",
        title=report_name,
        published_on=date.fromisoformat(filing_date),
        url=f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo=2026033100{ticker}",
        paragraphs=paragraphs,
    )


class Plan17InputAndRoutingTests(TestCase):
    def test_normalize_user_message_strips_outer_quotes_and_spaces_but_keeps_inner_quotes(self):
        base = "요즘 자영업자 인건비 부담을 줄여주는 국내 상장사 있어?"
        variants = [
            f'  "{base}"  ',
            f"  “{base}”\n",
            f"  ‘{base}’  ",
            "요즘   자영업자  인건비   부담을 줄여주는 국내 상장사 있어?",
        ]
        for variant in variants:
            self.assertEqual(normalize_user_message(variant), base)
        # Inner product quote must not be stripped
        inner = "삼성전자의 '갤럭시' 판매 실적 알려줘"
        self.assertEqual(normalize_user_message(inner), inner)

    def test_resolve_context_invariant_under_outer_quotes_and_spaces(self):
        plain = resolve_context("요즘 자영업자 인건비 부담을 줄여주는 국내 상장사 있어?", {})
        quoted = resolve_context('  "요즘   자영업자 인건비 부담을 줄여주는 국내 상장사 있어?"  ', {})
        self.assertEqual(plain["intent"], quoted["intent"])
        self.assertEqual(plain.get("responseMode"), quoted.get("responseMode"))
        self.assertEqual(
            (plain.get("industryDiscovery") or {}).get("topic"),
            (quoted.get("industryDiscovery") or {}).get("topic"),
        )

    def test_descriptive_open_queries_route_to_intent_router_while_strict_paths_stay_fast(self):
        for q in (
            "고령화 사회가 되면 어떤 업종과 국내 상장사가 관련이 있을까?",
            "매장 주문과 결제 자동화를 돕는 국내 상장사 찾아줘",
            "물류 창고 자동화에 쓰이는 장비나 소프트웨어를 만드는 국내 상장사 있어?",
            "요즘 자영업자 인건비 부담을 줄여주는 국내 상장사 있어?",
        ):
            res = resolve_context(q, {})
            decision = should_invoke_intent_router(q, res, krx_direct_hits=0)
            self.assertTrue(decision.use_ai_router, f"Expected AI router for: {q} (reason={decision.reason})")

        # Strict ownProduction, explicit company, concept, and casual chat must not divert to AI router
        strict_q = "방산 드론을 자체 생산하는 국내 상장사 알려줘"
        strict_res = resolve_context(strict_q, {})
        self.assertFalse(should_invoke_intent_router(strict_q, strict_res, krx_direct_hits=0).use_ai_router)

        comp_q = "삼성전자 2024년 실적 분석해줘"
        comp_res = resolve_context(comp_q, {})
        self.assertFalse(should_invoke_intent_router(comp_q, comp_res).use_ai_router)

        term_q = "PER이 뭐야?"
        term_res = resolve_context(term_q, {})
        self.assertFalse(should_invoke_intent_router(term_q, term_res).use_ai_router)

    def test_follow_up_more_and_subset_operation_filter_s07(self):
        prior_focus = {
            "request": {
                "topic": "무인 주문 키오스크",
                "role": "direct",
                "listedOnly": True,
                "limit": None,
                "domains": [
                    {"topic": "무인 주문 키오스크", "purpose": "인건비 절감"},
                    {"topic": "서빙 로봇", "purpose": "홀 인력 대체"},
                ],
                "searchedDomains": ["무인 주문 키오스크", "서빙 로봇"],
            },
            "companies": [
                {"name": "한국정보통신", "ticker": "025770", "role": "business"},
                {"name": "케이씨티", "ticker": "089150", "role": "business"},
            ],
            "seen": ["한국정보통신", "케이씨티"],
        }
        # S07 step 1: "방금 나온 데 말고 다른 회사도 있어?"
        more_req = industry_followup("방금 나온 데 말고 다른 회사도 있어?", prior_focus)
        self.assertIsNotNone(more_req)
        self.assertEqual(more_req["action"], "more")
        self.assertTrue(more_req["listedOnly"])
        self.assertEqual(more_req["topic"], "무인 주문 키오스크")

        # S07 step 2: "그중 실제로 매장에 주문 서비스를 운영하는 곳만 보여줘."
        filter_req = industry_followup(
            "그중 실제로 매장에 주문 서비스를 운영하는 곳만 보여줘.",
            prior_focus,
        )
        self.assertIsNotNone(filter_req)
        self.assertEqual(filter_req["action"], "filter")
        self.assertEqual(filter_req["role"], "development")
        self.assertEqual(filter_req["serviceActivity"], "operation")
        self.assertTrue(filter_req["listedOnly"])
        self.assertIn("주문", filter_req.get("filterTopic", ""))
        self.assertEqual(filter_req.get("searchedDomains"), ["무인 주문 키오스크", "서빙 로봇"])

    def test_legacy_single_topic_focus_remains_compatible(self):
        legacy_focus = {
            "request": {"topic": "서빙로봇", "role": "direct", "listedOnly": True, "limit": None},
            "companies": [{"name": "로보티즈", "ticker": "108490", "role": "listed_product"}],
            "seen": ["로보티즈"],
        }
        more_req = industry_followup("방금 나온 데 말고 다른 회사도 있어?", legacy_focus)
        self.assertIsNotNone(more_req)
        self.assertEqual(more_req["action"], "more")
        self.assertEqual(more_req["topic"], "서빙로봇")


class Plan17MultiDomainSchemaAndRouterTests(IsolatedAsyncioTestCase):
    def test_read_json_accepts_large_multidomain_payload_above_2000_chars(self):
        items = [
            {
                "id": str(i),
                "source": f"dart-src-{i}",
                "quote": "당사는 무인 주문 단말기 및 결제 VAN 서비스를 운영하고 있습니다. " * 4,
                "text": "공시 사업의 내용에 따라 무인 주문 단말기 및 매장 결제 단말 시스템을 제공합니다. " * 6,
            }
            for i in range(1, 7)
        ]
        raw = json.dumps({"items": items}, ensure_ascii=False)
        self.assertGreater(len(raw), 2000)
        # Local read_json keeps a 2,000-character default and uses a named limit per payload.
        self.assertEqual(read_json(raw), {})
        parsed = read_json(raw, max_length=GROUNDED_SELECTION_MAX_CHARS)
        self.assertEqual(len(parsed.get("items", [])), 6)

    def test_validate_intent_route_validates_domains_and_blocks_tickers_and_forbidden_words(self):
        valid_raw = json.dumps({
            "route": "industry_discovery",
            "topic": "무인 주문 키오스크",
            "themeRationale": "매장 인력 효율화 관련 세 분야로 나눠 볼 수 있어요.",
            "domains": [
                {
                    "topic": "무인 주문 키오스크",
                    "purpose": "매장 주문 자동화",
                    "searchHints": ["키오스크", "POS"],
                    "candidateSeeds": ["한국정보통신"],
                },
                {
                    "topic": "서빙 로봇",
                    "purpose": "홀 서빙 인력 대체",
                    "searchHints": ["서빙로봇", "자율주행로봇"],
                    "candidateSeeds": ["로보티즈"],
                },
                {
                    "topic": "매장 결제 VAN",
                    "purpose": "비대면 결제 처리",
                    "searchHints": ["VAN", "결제단말기"],
                    "candidateSeeds": ["나이스정보통신"],
                },
            ],
            "altAxes": [
                {"topic": "매장 보안 관제", "label": "매장 보안 관제 보기"},
            ],
        }, ensure_ascii=False)
        self.assertEqual(validate_intent_route(valid_raw), [])

        bad_ticker_raw = json.dumps({
            "route": "industry_discovery",
            "topic": "무인 주문 키오스크",
            "domains": [
                {"topic": "무인 주문 키오스크", "purpose": "주문 자동화", "searchHints": ["키오스크"], "candidateSeeds": ["025770"]},
            ],
        }, ensure_ascii=False)
        self.assertTrue(validate_intent_route(bad_ticker_raw))

        too_many_raw = json.dumps({
            "route": "industry_discovery",
            "topic": "무인 주문 키오스크",
            "domains": [
                {"topic": f"분야{i}", "purpose": "자동화", "searchHints": ["키오스크"], "candidateSeeds": []}
                for i in range(4)
            ],
        }, ensure_ascii=False)
        self.assertTrue(validate_intent_route(too_many_raw))

    async def test_intent_router_merges_overlapping_domains_and_deduplicates_alt_axes(self):
        llm_payload = json.dumps({
            "route": "industry_discovery",
            "anchorSpan": "자영업자 인건비 부담",
            "topic": "키오스크",
            "domains": [
                {"topic": "무인 주문 키오스크", "purpose": "주문 자동화", "searchHints": ["키오스크", "POS"], "candidateSeeds": ["케이씨티"]},
                {"topic": "키오스크 단말기", "purpose": "주문 단말", "searchHints": ["키오스크", "POS"], "candidateSeeds": ["한국정보통신"]},
                {"topic": "서빙 로봇", "purpose": "서빙 자동화", "searchHints": ["서빙로봇", "자율주행로봇"], "candidateSeeds": ["로보티즈"]},
            ],
            "altAxes": [
                {"topic": "서빙 로봇", "label": "서빙 로봇"},
                {"topic": "무인 매장 보안", "label": "무인 매장 보안 보기"},
            ],
        }, ensure_ascii=False)
        fallback = resolve_context("요즘 자영업자 인건비 부담을 줄여주는 국내 상장사 있어?", {})
        with patch("backend.services.chat.intent_router.generate_response", AsyncMock(return_value={"text": llm_payload, "provider": "gemini"})):
            res, meta = await infer_ambiguous_intent(
                "요즘 자영업자 인건비 부담을 줄여주는 국내 상장사 있어?", {}, fallback,
                routing=RoutingDecision(True, "descriptive_discovery_topic"),
            )
        disc = res["industryDiscovery"]
        # First two domains share 100% searchHints -> merged into 1; total domains == 2
        self.assertEqual(len(disc["domains"]), 2)
        self.assertEqual(disc["domains"][0]["topic"], "무인 주문 키오스크")
        self.assertEqual(disc["domains"][1]["topic"], "서빙 로봇")
        # Already planned domain ("서빙 로봇") must not appear in altAxes
        alt_topics = [a["topic"] for a in disc.get("altAxes", [])]
        self.assertNotIn("서빙 로봇", alt_topics)
        self.assertIn("무인 매장 보안", alt_topics)
        self.assertFalse(meta.get("routingFailed", False))

    async def test_intent_router_marks_routing_failed_on_timeout(self):
        fallback = resolve_context("요즘 자영업자 인건비 부담을 줄여주는 국내 상장사 있어?", {})
        with patch("backend.services.chat.intent_router.generate_response", AsyncMock(side_effect=TimeoutError())):
            _, meta = await infer_ambiguous_intent(
                "요즘 자영업자 인건비 부담을 줄여주는 국내 상장사 있어?", {}, fallback,
                routing=RoutingDecision(True, "descriptive_discovery_topic"),
            )
        self.assertTrue(meta.get("routingFailed"))
        self.assertEqual(meta.get("outcome"), "timeout")


class Plan17SlotAllocationAndDartEvidenceTests(TestCase):
    def test_shared_domain_slot_allocator_respects_8_slot_cap_fairness_and_ticker_dedup(self):
        buckets = [
            {
                "topic": "무인 주문 키오스크",
                "track_a": [
                    {"name": "한국정보통신", "ticker": "025770", "field": "product", "matchedTerm": "키오스크", "domainTopic": "무인 주문 키오스크"},
                    {"name": "공통기업", "ticker": "111111", "field": "product", "matchedTerm": "키오스크", "domainTopic": "무인 주문 키오스크"},
                    {"name": "키오스크삼", "ticker": "100003", "field": "product", "matchedTerm": "키오스크", "domainTopic": "무인 주문 키오스크"},
                    {"name": "키오스크사", "ticker": "100004", "field": "product", "matchedTerm": "키오스크", "domainTopic": "무인 주문 키오스크"},
                ],
                "track_b": [],
            },
            {
                "topic": "서빙 로봇",
                "track_a": [
                    {"name": "공통기업", "ticker": "111111", "field": "product", "matchedTerm": "서빙로봇", "domainTopic": "서빙 로봇"},
                    {"name": "로보티즈", "ticker": "108490", "field": "product", "matchedTerm": "서빙로봇", "domainTopic": "서빙 로봇"},
                    {"name": "로봇이", "ticker": "200002", "field": "product", "matchedTerm": "서빙로봇", "domainTopic": "서빙 로봇"},
                    {"name": "로봇삼", "ticker": "200003", "field": "product", "matchedTerm": "서빙로봇", "domainTopic": "서빙 로봇"},
                ],
                "track_b": [],
            },
            {
                "topic": "매장 결제 VAN",
                "track_a": [
                    {"name": "나이스정보통신", "ticker": "036800", "field": "product", "matchedTerm": "VAN", "domainTopic": "매장 결제 VAN"},
                    {"name": "결제이", "ticker": "300002", "field": "product", "matchedTerm": "VAN", "domainTopic": "매장 결제 VAN"},
                    {"name": "결제삼", "ticker": "300003", "field": "product", "matchedTerm": "VAN", "domainTopic": "매장 결제 VAN"},
                ],
                "track_b": [],
            },
        ]
        allocated = _allocate_shared_domain_slots(buckets, exclude={"키오스크사"}, limit=8)
        self.assertLessEqual(len(allocated), 8)
        # No duplicate tickers across domains
        tickers = [r["ticker"] for r in allocated]
        self.assertEqual(len(tickers), len(set(tickers)))
        # Exclude respected
        self.assertNotIn("키오스크사", [r["name"] for r in allocated])
        # Every domain receives slots in round-robin order
        domains_present = {r["domainTopic"] for r in allocated}
        self.assertEqual(domains_present, {"무인 주문 키오스크", "서빙 로봇", "매장 결제 VAN"})

    def test_dart_business_profile_reads_product_table_rows_and_separates_activity_vs_usage(self):
        body = (
            "II. 사업의 내용\n"
            "1. 사업의 개요\n"
            "전자결제 VAN 서비스와 무인 주문 키오스크 단말기를 공급 및 운영하고 있습니다.\n"
            "2. 주요 제품 및 서비스\n"
            "사업부문 | 주요 제품 | 매출액 | 용도\n"
            "결제단말 | EasyPOS·무인주문단말기 | 1,240억원 | 음식점·소매점 매장 주문 결제\n"
            "VAN사업 | 신용카드 결제 중계 | 3,120억원 | 오프라인 가맹점 결제 처리\n"
        )
        doc = _doc("025770", "한국정보통신", body)
        profile = extract_official_business_profile(
            doc, ("키오스크", "VAN"), usage_terms=("자영업자", "인건비", "매장"),
        )
        self.assertIsNotNone(profile)
        self.assertTrue(profile["activityVerified"])
        self.assertTrue(profile["usageVerified"])
        self.assertIn("매장", profile["matchedUsageTerms"])
        self.assertTrue(any("EasyPOS" in line for line in profile["productLines"]))

        # When usage terms do not appear in DART, activityVerified=True but usageVerified=False
        profile_no_usage = extract_official_business_profile(
            doc, ("키오스크", "VAN"), usage_terms=("인건비", "최저임금"),
        )
        self.assertTrue(profile_no_usage["activityVerified"])
        self.assertFalse(profile_no_usage["usageVerified"])

    def test_dart_business_profile_rejects_customer_mou_subsidiary_and_holding_only(self):
        # Pure holding company
        holding_doc = _doc(
            "999001",
            "가람홀딩스",
            "II. 사업의 내용\n1. 사업의 개요\n당사는 자회사 주식 소유를 통해 지배하는 순수 지주회사로 배당수익과 브랜드 수수료를 주요 수익원으로 하고 있습니다.\n",
        )
        holding_profile = extract_official_business_profile(holding_doc, ("키오스크",))
        self.assertIsNotNone(holding_profile)
        self.assertTrue(holding_profile["isHoldingOnly"])
        self.assertFalse(holding_profile["activityVerified"])

        # Customer / buyer / MOU / subsidiary only — must not be marked activityVerified
        noise_doc = _doc(
            "999002",
            "나래물산",
            (
                "II. 사업의 내용\n"
                "1. 사업의 개요\n"
                "당사는 키오스크를 도입하여 사내 식당 운영 효율화를 추진할 계획입니다.\n"
                "종속회사 나래테크는 서빙 로봇 개발 업무협약(MOU)을 체결할 예정입니다.\n"
                "경쟁사는 키오스크 시장 점유율을 확대하고 있습니다.\n"
            ),
        )
        noise_profile = extract_official_business_profile(noise_doc, ("키오스크", "서빙 로봇"))
        self.assertFalse(bool(noise_profile and noise_profile.get("activityVerified")))


class Plan17GroundingValidationAndDiagnosticsTests(IsolatedAsyncioTestCase):
    def test_grounded_selection_rejects_boilerplate_unverified_effect_dedication_and_role_inflation(self):
        payload = {
            "topic": "무인 주문 키오스크",
            "maxSelect": 5,
            "candidates": [
                {
                    "id": "1",
                    "company": "한국정보통신",
                    "ticker": "025770",
                    "product": "신용카드 VAN, POS, 무인주문단말기",
                    "verification": {"activityVerified": True, "usageVerified": False, "domainTopic": "무인 주문 키오스크"},
                    "passages": [
                        {
                            "id": "dart-1",
                            "text": "당사는 가맹점 대상 신용카드 VAN 결제 중계 및 EasyPOS, 무인 주문 키오스크 단말기 공급 사업을 영위하고 있습니다.",
                        }
                    ],
                },
                {
                    "id": "2",
                    "company": "케이씨티",
                    "ticker": "089150",
                    "product": "금융단말기, 무인키오스크",
                    "verification": {"activityVerified": True, "usageVerified": False, "domainTopic": "무인 주문 키오스크"},
                    "passages": [
                        {
                            "id": "dart-2",
                            "text": "당사는 금융단말기와 유통·외식 매장용 무인 키오스크 및 티켓발권 단말기를 공급합니다.",
                        }
                    ],
                },
                {
                    "id": "3",
                    "company": "나이스정보통신",
                    "ticker": "036800",
                    "product": "VAN, PG 결제",
                    "verification": {"activityVerified": True, "usageVerified": False, "domainTopic": "매장 결제 VAN"},
                    "passages": [
                        {
                            "id": "dart-3",
                            "text": "당사는 온·오프라인 가맹점에 신용카드 VAN 및 PG 전자결제 서비스를 제공합니다.",
                        }
                    ],
                },
                {
                    "id": "4",
                    "company": "로보티즈",
                    "ticker": "108490",
                    "product": "액추에이터, 자율주행로봇",
                    "verification": {"activityVerified": True, "usageVerified": False, "domainTopic": "서빙 로봇"},
                    "passages": [
                        {
                            "id": "dart-4",
                            "text": "당사는 로봇용 액추에이터 다이나믹셀과 실내·실외 자율주행로봇 사업을 영위하고 있습니다.",
                        }
                    ],
                },
            ],
        }
        llm_out = json.dumps({
            "items": [
                # Item 1: unverified effect ('매출 증대') -> rejected
                {
                    "id": "1",
                    "source": "dart-1",
                    "quote": "EasyPOS, 무인 주문 키오스크 단말기 공급 사업",
                    "text": "한국정보통신은 EasyPOS와 무인 주문 키오스크를 공급해 매장 매출 증대에 기여합니다.",
                },
                # Item 2: unverified '전용' dedication -> rejected
                {
                    "id": "2",
                    "source": "dart-2",
                    "quote": "유통·외식 매장용 무인 키오스크 및 티켓발권 단말기를 공급",
                    "text": "케이씨티는 자영업자 전용 무인 키오스크와 티켓발권 단말기를 공급합니다.",
                },
                # Item 3: boilerplate lacking concrete details -> rejected
                {
                    "id": "3",
                    "source": "dart-3",
                    "quote": "신용카드 VAN 및 PG 전자결제 서비스를 제공",
                    "text": "나이스정보통신은 매장 결제 VAN 관련 사업을 영위합니다.",
                },
                # Item 4: clean, grounded explanation with explicit scope limitation -> ACCEPTED (Partial Acceptance)
                {
                    "id": "4",
                    "source": "dart-4",
                    "quote": "로봇용 액추에이터 다이나믹셀과 실내·실외 자율주행로봇 사업",
                    # Local validation treats "운영" as the operation role, which this passage does not state;
                    # the passage's own verb ("영위") keeps the item grounded.
                    "text": "로보티즈는 로봇용 액추에이터 다이나믹셀과 실내·실외 자율주행로봇 사업을 영위하고 있으며, 특정 업종의 인건비 절감 효과는 공시에 별도로 기재되지 않았습니다.",
                },
            ]
        }, ensure_ascii=False)
        accepted, findings = read_grounded_discovery_selection(llm_out, payload)
        self.assertEqual([item["id"] for item in accepted], ["4"])
        self.assertIn("grounded_selection_unverified_effect:1", findings)
        self.assertIn("grounded_selection_unverified_dedication:2", findings)
        self.assertIn("grounded_selection_boilerplate:3", findings)

        # Unsupported role inflation ('자체 생산') is also rejected
        inflation_out = json.dumps({
            "items": [{
                "id": "2",
                "source": "dart-2",
                "quote": "유통·외식 매장용 무인 키오스크 및 티켓발권 단말기를 공급",
                "text": "케이씨티는 유통·외식 매장용 무인 키오스크를 자체 생산하고 티켓발권 단말기를 공급합니다.",
            }]
        }, ensure_ascii=False)
        acc2, find2 = read_grounded_discovery_selection(inflation_out, payload)
        self.assertEqual(acc2, [])
        self.assertIn("grounded_selection_role_inflation:2", find2)

    async def test_grounded_selection_recovers_factual_item_on_boilerplate_drop(self):
        request = {"topic": "무인 주문 키오스크", "listedOnly": True, "role": "direct", "limit": 3}
        directory = [
            {
                "name": "한국정보통신",
                "ticker": "025770",
                "products": "VAN, POS, 무인주문단말기",
                "sector": "정보서비스",
                "field": "product",
                "matchedTerm": "키오스크",
                "domainTopic": "무인 주문 키오스크",
            }
        ]
        ev = {
            "sourceId": "dart-025770-p0",
            "type": "official",
            "publisher": "OpenDART",
            "companyName": "한국정보통신",
            "title": "한국정보통신 사업보고서",
            "url": "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=1",
            "snippet": "당사는 가맹점 대상 신용카드 VAN 결제 중계 및 EasyPOS, 무인 주문 키오스크 단말기를 공급하고 있습니다.",
        }
        profiles = {
            "한국정보통신": {
                "evidence": ev,
                "detailEvidence": [],
                "businessSummary": ev["snippet"],
                "activityVerified": True,
                "usageVerified": False,
                "isHoldingOnly": False,
                "matchedTerms": ["키오스크"],
            }
        }
        boilerplate_json = json.dumps({
            "items": [{
                "id": "1",
                "source": "dart-025770-p0",
                "quote": "EasyPOS, 무인 주문 키오스크 단말기를 공급",
                "text": "한국정보통신은 무인 주문 키오스크 관련 사업을 합니다.",
            }]
        }, ensure_ascii=False)
        with patch("backend.services.chat.industry_discovery.generate_response", AsyncMock(return_value={"text": boilerplate_json, "mode": "gemini"})):
            selected, _, findings, status = await _run_grounded_discovery_selection(
                "자영업자 인건비 줄여주는 상장사 있어?",
                request, directory, profiles, {}, [], {}, ("키오스크",), set(),
            )
        self.assertEqual(status, "selected")
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["name"], "한국정보통신")
        self.assertIn("별도로 기재되지 않았어요", selected[0]["groundedExplanation"])
        self.assertIn("grounded_selection_boilerplate:1", findings)

    def test_empty_diagnostics_separates_failure_categories_and_omits_unverified_rationale(self):
        base_req = {
            "topic": "무인 주문 키오스크",
            "role": "direct",
            "listedOnly": True,
            "themeRationale": "미검증 사전 가설 문장입니다.",
            "domains": [{"topic": "무인 주문 키오스크"}, {"topic": "서빙 로봇"}],
            "altAxes": [
                {"topic": "서빙 로봇", "label": "서빙 로봇 보기"},
                {"topic": "매장 에너지 절감", "label": "매장 에너지 절감 보기"},
            ],
        }
        # 1) routing_failed
        d_route = DiscoveryDiagnostics(routing_failed=True)
        ans_route, _ = format_empty_discovery(base_req, d_route)
        self.assertEqual(d_route.failure_category, "routing_failed")
        self.assertNotIn("미검증 사전 가설", ans_route)
        self.assertIn("해석", ans_route)

        # 2) partial_filing_missing
        d_partial = DiscoveryDiagnostics(krx_status="available", filings_requested=6, filings_read=2, extracted_count=0)
        ans_partial, _ = format_empty_discovery(base_req, d_partial)
        self.assertEqual(d_partial.failure_category, "partial_filing_missing")
        self.assertNotIn("미검증 사전 가설", ans_partial)
        self.assertIn("단정하기 어려워요", ans_partial)

        # 3) filing_unavailable
        d_filing = DiscoveryDiagnostics(krx_status="available", filings_requested=6, filings_read=0)
        ans_filing, _ = format_empty_discovery(base_req, d_filing)
        self.assertEqual(d_filing.failure_category, "filing_unavailable")
        self.assertNotIn("미검증 사전 가설", ans_filing)

        # 4) generation_failed
        d_gen = DiscoveryDiagnostics(krx_status="available", filings_requested=4, filings_read=4, failure_category="generation_failed")
        ans_gen, _ = format_empty_discovery(base_req, d_gen)
        self.assertEqual(d_gen.failure_category, "generation_failed")
        self.assertIn("답변 생성", ans_gen)

        # 5) valid_empty — must NOT repeat already-searched domain ('서빙 로봇') and must NOT leak themeRationale
        d_empty = DiscoveryDiagnostics(krx_status="available", filings_requested=4, filings_read=4, extracted_count=0)
        ans_empty, _ = format_empty_discovery(base_req, d_empty)
        self.assertEqual(d_empty.failure_category, "valid_empty")
        self.assertNotIn("미검증 사전 가설", ans_empty)
        self.assertIn("매장 에너지 절감", ans_empty)
        self.assertNotIn("다른 관련 분야(서빙 로봇", ans_empty)


class Plan17EndToEndDiscoveryAndUITests(IsolatedAsyncioTestCase):
    async def test_s01_multidomain_e2e_uses_shared_8_slot_dart_and_records_domain_audit(self):
        request = {
            "topic": "무인 주문 키오스크",
            "role": "direct",
            "listedOnly": True,
            "limit": 4,
            "inferredByLlm": True,
            "themeRationale": "사전 추정 문장은 본문에 그대로 노출되면 안 됩니다.",
            "domains": [
                {"topic": "무인 주문 키오스크", "purpose": "주문 자동화", "searchHints": ["키오스크"], "candidateSeeds": ["한국정보통신"]},
                {"topic": "서빙 로봇", "purpose": "홀 인력 절감", "searchHints": ["서빙로봇"], "candidateSeeds": ["로보티즈"]},
                {"topic": "매장 결제 VAN", "purpose": "비대면 결제", "searchHints": ["VAN"], "candidateSeeds": ["나이스정보통신"]},
            ],
            "altAxes": [
                {"topic": "서빙 로봇", "label": "서빙 로봇 보기", "effectiveMessage": "서빙 로봇 국내 상장사 알려줘"},
                {"topic": "매장 보안 관제", "label": "매장 보안 관제 보기", "effectiveMessage": "매장 보안 관제 국내 상장사 알려줘"},
            ],
        }
        krx_rows = {
            "한국정보통신": {"name": "한국정보통신", "ticker": "025770", "products": "VAN, POS, 무인주문단말기", "sector": "정보서비스"},
            "로보티즈": {"name": "로보티즈", "ticker": "108490", "products": "액추에이터, 자율주행로봇", "sector": "로봇"},
            "나이스정보통신": {"name": "나이스정보통신", "ticker": "036800", "products": "신용카드 VAN, PG 결제", "sector": "정보서비스"},
        }
        docs = {
            "025770": _doc("025770", "한국정보통신", "II. 사업의 내용\n1. 사업의 개요\n당사는 가맹점 대상 무인 주문 키오스크와 EasyPOS 단말기를 공급 및 운영하고 있습니다."),
            "108490": _doc("108490", "로보티즈", "II. 사업의 내용\n1. 사업의 개요\n당사는 실내·실외 자율주행로봇 및 서빙로봇용 액추에이터를 개발·공급하고 있습니다."),
            "036800": _doc("036800", "나이스정보통신", "II. 사업의 내용\n1. 사업의 개요\n당사는 오프라인 가맹점에 신용카드 VAN 결제 중계 및 PG 서비스를 제공합니다."),
        }

        async def fake_listed_candidates(primary, expanded_patterns=()):
            pats = (primary, *expanded_patterns)
            hits = []
            for row in krx_rows.values():
                if any(p.search(row["products"]) for p in pats):
                    hits.append({**row, "field": "product", "matchPriority": 1})
            return hits

        def fake_lookup_by_name(name):
            return krx_rows.get(name)

        dart_calls = []

        async def fake_load_docs(tickers):
            tlist = list(tickers)
            dart_calls.append(tlist)
            return {t: docs[t] for t in tlist if t in docs}

        llm_calls = []

        async def fake_generate(prompt, intent, switched, evidence):
            llm_calls.append(intent)
            cands = evidence["groundedDiscoverySelect"]["candidates"]
            items = []
            for c in cands[:3]:
                p0 = c["passages"][0]
                items.append({
                    "id": c["id"],
                    "source": p0["id"],
                    "quote": p0["text"][:40],
                    "text": f"{c['company']}은 공시 기준 {c['product']} 사업을 영위하고 있으며, 특정 업종 인건비 절감 효과는 별도로 기재되지 않았습니다.",
                })
            return {"text": json.dumps({"items": items}, ensure_ascii=False), "mode": "gemini", "provider": "gemini"}

        with (
            patch("backend.services.chat.industry_discovery.listed_product_candidates", side_effect=fake_listed_candidates),
            patch("backend.services.chat.industry_discovery.last_directory_status", return_value="available"),
            patch("backend.services.chat.industry_discovery.lookup_listed_company_by_name", side_effect=fake_lookup_by_name),
            patch("backend.services.chat.industry_discovery.fetch_market_news", AsyncMock(return_value=MarketNewsBatch(articles=[], failed_queries=[]))),
            patch("backend.services.chat.industry_discovery.dart_api_key", return_value="test-key"),
            patch("backend.services.chat.industry_discovery.load_business_documents", side_effect=fake_load_docs),
            patch("backend.services.chat.industry_discovery.generate_response", side_effect=fake_generate),
        ):
            result = await discover_industry_companies(
                "요즘 자영업자 인건비 부담을 줄여주는 국내 상장사 있어?", request,
            )

        # Strictly <=1 LLM call inside discover_industry_companies (<=2 total with intent_router) & <=8 DART tickers
        self.assertEqual(len(llm_calls), 1)
        self.assertEqual(len(dart_calls), 1)
        self.assertLessEqual(len(dart_calls[0]), 8)
        self.assertEqual(len(dart_calls[0]), len(set(dart_calls[0])))

        # Verified multi-domain output & zero leaked pre-search themeRationale
        pres = result["industryPresentation"]
        self.assertEqual(len(pres["items"]), 3)
        self.assertNotIn("사전 추정 문장", pres["overview"])
        self.assertEqual(result["industryGeneration"]["failureCategory"], "ok")
        self.assertEqual(len(result["industryGeneration"]["domainAudit"]), 3)

        # Already-searched domain ("서빙 로봇") must NOT appear in suggestions or pendingAxisChoices
        sug_labels = [s.get("label", "") for s in result.get("industrySuggestions", [])]
        self.assertNotIn("서빙 로봇 보기", sug_labels)
        self.assertIn("매장 보안 관제 보기", sug_labels)
        pending_topics = [a["topic"] for a in result.get("pendingAxisChoices", [])]
        self.assertNotIn("서빙 로봇", pending_topics)

        # Multi-domain UI card rendering displays domain badges cleanly
        labels = []
        fake_ui = MagicMock()
        fake_ui.label.side_effect = lambda text: labels.append(text) or MagicMock()
        fake_ui.button.side_effect = lambda *a, **kw: MagicMock()
        ctrl = ChatViewController(Mock(), Mock())
        msg = {
            "intent": "general",
            "responseMode": "industry_discovery",
            "content": result["industryAnswer"],
            "industryPresentation": pres,
            "sources": result["sources"],
            "suggestions": result["industrySuggestions"],
        }
        ctrl.messages = [msg]
        with patch("frontend.components.chat_view.ui", fake_ui):
            ctrl._render_assistant_card(msg)
        self.assertIn("무인 주문 키오스크", labels)
        self.assertIn("서빙 로봇", labels)

    async def test_s07_subset_filter_keeps_true_operator_and_excludes_hardware_manufacturer(self):
        prior_focus = {
            "request": {
                "topic": "무인 주문 키오스크",
                "role": "direct",
                "listedOnly": True,
                "limit": None,
                "searchedDomains": ["무인 주문 키오스크"],
            },
            "companies": [
                {
                    "name": "한국정보통신",
                    "ticker": "025770",
                    "role": "business",
                    "domainTopic": "주문 서비스",
                    "evidence": {
                        "sourceId": "dart-025770",
                        "type": "official",
                        "publisher": "OpenDART",
                        "title": "사업보고서",
                        "url": "https://dart.fss.or.kr/1",
                        "snippet": "당사는 가맹점 매장 주문 서비스를 운영하고 있습니다.",
                    },
                },
                {
                    "name": "케이씨티",
                    "ticker": "089150",
                    "role": "business",
                    "domainTopic": "무인 주문 키오스크",
                    "evidence": {
                        "sourceId": "dart-089150",
                        "type": "official",
                        "publisher": "OpenDART",
                        "title": "사업보고서",
                        "url": "https://dart.fss.or.kr/2",
                        "snippet": "당사는 키오스크 하드웨어 단말기를 제조하여 납품합니다.",
                    },
                },
            ],
            "seen": ["한국정보통신", "케이씨티"],
        }
        docs = {
            "025770": _doc("025770", "한국정보통신", "II. 사업의 내용\n당사는 매장에 주문 서비스를 직접 운영하고 있습니다."),
            "089150": _doc("089150", "케이씨티", "II. 사업의 내용\n당사는 무인 단말기 하드웨어를 제조하여 금융기관과 유통사에 납품합니다."),
        }
        filter_req = industry_followup(
            "그중 실제로 매장에 주문 서비스를 운영하는 곳만 보여줘.",
            prior_focus,
        )
        with (
            patch("backend.services.chat.industry_discovery.dart_api_key", return_value="test-key"),
            patch("backend.services.chat.industry_discovery.load_business_documents", AsyncMock(return_value=docs)),
        ):
            filtered = await discover_industry_companies(
                "그중 실제로 매장에 주문 서비스를 운영하는 곳만 보여줘.",
                filter_req,
                prior=prior_focus,
            )
        shown = [item["company"] for item in filtered["industryPresentation"]["items"]]
        self.assertEqual(shown, ["한국정보통신 (025770)"])

    def test_pipeline_trace_modal_failure_category_visual_labels(self):
        for cat in ("ok", "valid_empty", "partial_filing_missing", "filing_unavailable", "generation_failed", "routing_failed"):
            vis = failure_category_visual(cat)
            self.assertIsNotNone(vis)
            self.assertTrue(vis[0])

    def test_provider_guard_handles_string_and_invalid_retry_after_headers(self):
        # Local guard: backend.core.provider_guard with provider_retry_after and a 5s-45s clamp
        # (default 15s). The export used another module and a 60s/25s policy.
        from email.utils import format_datetime
        from datetime import datetime, timedelta, timezone

        from backend.core.provider_guard import (
            provider_retry_after,
            record_rate_limit,
            reset_turn_cooldowns,
            restore_turn_cooldowns,
        )

        token = reset_turn_cooldowns()
        try:
            self.assertEqual(record_rate_limit("groq", "12"), 12.0)
            self.assertEqual(provider_retry_after("groq"), 12.0)
            self.assertEqual(record_rate_limit("groq", "7.5s"), 7.5)
            self.assertEqual(record_rate_limit("groq", "2.5s"), 5.0)
            self.assertEqual(record_rate_limit("groq", "999"), 45.0)
            self.assertEqual(record_rate_limit("gemini", "invalid-header"), 15.0)
            self.assertEqual(record_rate_limit("gemini", None), 15.0)
            http_date = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=30), usegmt=True)
            self.assertTrue(20.0 <= record_rate_limit("gemini", http_date) <= 30.0)
        finally:
            restore_turn_cooldowns(token)

    def test_particle_adnominal_descriptive_topic_routes_to_ai_first(self):
        from backend.services.chat.context_resolver import resolve_context
        from backend.services.chat.routing_policy import is_descriptive_discovery_topic, should_invoke_intent_router

        for phrase in ("겨울철에 맞는", "불황에 강한", "고금리에 유리한", "여름철에 좋은"):
            self.assertTrue(is_descriptive_discovery_topic(phrase), phrase)
        q = "요즘 날씨가 쌀쌀하네, 겨울철에 맞는 주식을 알려줘"
        res = resolve_context(q, {})
        dec = should_invoke_intent_router(q, res, krx_direct_hits=None)
        self.assertTrue(dec.use_ai_router)
        # Locally this topicless evaluative question resolves to scope_clarification first; it still goes to the
        # AI router, and a failed route returns the retry notice instead of a fixed answer.
        self.assertEqual(res["responseMode"], "scope_clarification")
        self.assertEqual(dec.reason, "scope_clarification")

    async def test_intent_router_clamps_hallucinated_role_on_open_query_and_preserves_explicit_role(self):
        open_q = "요즘 날씨가 쌀쌀하네, 겨울철에 맞는 주식을 알려줘"
        open_baseline = {
            "intent": "general",
            "responseMode": "industry_discovery",
            "industryDiscovery": {"topic": "겨울철에 맞는", "role": "direct", "listedOnly": True},
        }
        hallucinated_json = json.dumps({
            "route": "industry_discovery",
            "anchorSpan": "겨울철에 맞는 주식",
            "topic": "난방기기 및 방한용품",
            "themeRationale": "겨울철 수요와 관련된 난방가전 및 방한의류 상장사를 조회합니다.",
            "role": "manufacturing",
            "listedOnly": True,
            "ownProduction": True,
            "domains": [
                {"topic": "난방기기", "purpose": "난방 수요 대응", "searchHints": ["보일러", "난방기"], "candidateSeeds": ["경동나비엔"]},
                {"topic": "방한 의류", "purpose": "방한 의류 수요 대응", "searchHints": ["의류", "패딩"], "candidateSeeds": ["영원무역"]},
            ],
            "searchHints": ["보일러", "의류"],
            "candidateSeeds": ["경동나비엔", "영원무역"],
        }, ensure_ascii=False)
        with patch(
            "backend.services.chat.intent_router.generate_response",
            AsyncMock(return_value={"text": hallucinated_json, "provider": "gemini", "mode": "gemini"}),
        ):
            routed, _ = await infer_ambiguous_intent(
                open_q, {}, open_baseline, routing=RoutingDecision(True, "descriptive_discovery_topic"),
            )
        disc = routed["industryDiscovery"]
        self.assertEqual(disc["role"], "direct")
        self.assertFalse(disc.get("explicitRole", False))
        self.assertFalse(disc.get("ownProduction", False))
        self.assertEqual(len(disc.get("domains") or []), 2)

        # Noun '운영 부담' must not falsely trigger explicit development role
        ops_q = "자영업자 매장 운영 부담을 줄여주는 상장사 추천해줘"
        ops_json = json.dumps({
            "route": "industry_discovery",
            "anchorSpan": "매장 운영 부담",
            "topic": "무인 주문 키오스크",
            "role": "development",
            "listedOnly": True,
            "ownProduction": False,
            "searchHints": ["키오스크", "POS"],
        }, ensure_ascii=False)
        with patch(
            "backend.services.chat.intent_router.generate_response",
            AsyncMock(return_value={"text": ops_json, "provider": "gemini", "mode": "gemini"}),
        ):
            routed_ops, _ = await infer_ambiguous_intent(
                ops_q, {}, {"intent": "general", "responseMode": "scope_clarification"},
            )
        self.assertEqual(routed_ops["industryDiscovery"]["role"], "direct")
        self.assertFalse(routed_ops["industryDiscovery"].get("explicitRole", False))

        # User-explicit '만드는' / '직접 제조하는' MUST remain preserved
        explicit_q = "불 끄는 장비 직접 제조하는 상장사 알려줘"
        explicit_baseline = {
            "intent": "general",
            "responseMode": "industry_discovery",
            "industryDiscovery": {
                "topic": "불 끄는 장비",
                "role": "manufacturing",
                "explicitRole": True,
                "ownProduction": True,
                "listedOnly": True,
            },
        }
        explicit_json = json.dumps({
            "route": "industry_discovery",
            "anchorSpan": "불 끄는 장비",
            "topic": "소방 장비",
            "role": "manufacturing",
            "listedOnly": True,
            "ownProduction": True,
            "searchHints": ["소방", "소화기"],
        }, ensure_ascii=False)
        with patch(
            "backend.services.chat.intent_router.generate_response",
            AsyncMock(return_value={"text": explicit_json, "provider": "gemini", "mode": "gemini"}),
        ):
            routed_exp, _ = await infer_ambiguous_intent(
                explicit_q, {}, explicit_baseline, routing=RoutingDecision(True, "descriptive_discovery_topic"),
            )
        exp_disc = routed_exp["industryDiscovery"]
        self.assertEqual(exp_disc["role"], "manufacturing")
        self.assertTrue(exp_disc.get("explicitRole"))
        self.assertTrue(exp_disc.get("ownProduction"))

    def test_dart_document_paragraphs_accepts_hangul_legal_name_for_english_listed_name_and_alt_axis_seeds(self):
        import io
        from datetime import date
        from zipfile import ZipFile
        from backend.adapters import dart_business as dart
        from backend.llm.turn_output import validate_intent_route
        from backend.services.chat.context_resolver import resolve_context
        from backend.services.chat.intent_router import _clean_alt_axes

        # 1. OpenDART filing with matching corp_code (01568413) where list.json says 'F&F' and XML says '(주)에프앤에프'
        xml = (
            '<DOCUMENT><COMPANY-NAME AREGCIK="01568413">(주)에프앤에프</COMPANY-NAME>'
            '<DOCUMENT-NAME ACODE="11013">분기보고서</DOCUMENT-NAME>'
            '<SECTION-1><TITLE>II. 사업의 내용</TITLE>'
            '<P>당사는 아웃도어 및 패션 의류를 기획·판매하고 있습니다.</P>'
            '</SECTION-1></DOCUMENT>'
        ).encode("utf-8")
        buf = io.BytesIO()
        with ZipFile(buf, "w") as zf:
            zf.writestr("20261116001889.xml", xml)
        report = dart._Report("20261116001889", "F&F", "분기보고서 (2026.09)", date(2026, 11, 16), "2026.09", "분기")
        paras = dart._document_paragraphs(buf.getvalue(), report, "01568413")
        self.assertTrue(any("아웃도어" in p for p in paras))
        # Mismatched corp_code is still strictly rejected
        self.assertEqual(dart._document_paragraphs(buf.getvalue(), report, "99999999"), ())

        # 2. altAxes candidateSeeds validated, cleaned, and forwarded through pendingAxisChoices
        payload = json.dumps({
            "route": "industry_discovery",
            "anchorSpan": "겨울철에 맞는 주식",
            "topic": "난방기기",
            "role": "direct",
            "listedOnly": True,
            "searchHints": ["보일러", "난방기"],
            "candidateSeeds": ["경동나비엔"],
            "altAxes": [{
                "topic": "도시가스 공급",
                "searchHints": ["도시가스", "LNG"],
                "candidateSeeds": ["삼천리", "서울가스", "경동도시가스"],
                "label": "겨울철 에너지 공급사 보기",
            }],
        }, ensure_ascii=False)
        self.assertEqual(validate_intent_route(payload, question="요즘 날씨가 쌀쌀하네, 겨울철에 맞는 주식을 알려줘"), [])
        cleaned_axes = _clean_alt_axes(json.loads(payload)["altAxes"], "난방기기", listed_only=True)
        self.assertEqual(cleaned_axes[0]["candidateSeeds"], ["삼천리", "서울가스", "경동도시가스"])
        resolved = resolve_context(cleaned_axes[0]["effectiveMessage"], {"pendingAxisChoices": cleaned_axes})
        self.assertEqual(resolved["industryDiscovery"]["candidateSeeds"], ["삼천리", "서울가스", "경동도시가스"])

    async def test_dart_accepts_korean_short_vs_legal_name_and_binds_ticker_verified_candidates(self):
        import io
        from datetime import date
        from zipfile import ZipFile
        from backend.adapters import dart_business as dart
        from backend.services.chat.industry_discovery import _official_candidates

        # 1. Large filing limit accommodates blue-chip quarterly/annual XML (> 20MB)
        self.assertGreaterEqual(dart._MAX_ARCHIVE_BYTES, 24 * 1024 * 1024)

        # 2. Korean short-vs-legal name mismatch (지역난방공사 vs 한국지역난방공사) passes with exact corp_code
        xml = (
            '<DOCUMENT><COMPANY-NAME AREGCIK="00161142">한국지역난방공사</COMPANY-NAME>'
            '<DOCUMENT-NAME ACODE="11013">분기보고서</DOCUMENT-NAME>'
            '<SECTION-1><TITLE>II. 사업의 내용</TITLE>'
            '<P>당사는 집단에너지 및 지역난방 열 공급 사업을 영위하고 있습니다.</P>'
            '</SECTION-1></DOCUMENT>'
        ).encode("utf-8")
        buf = io.BytesIO()
        with ZipFile(buf, "w") as zf:
            zf.writestr("20261113001122.xml", xml)
        report = dart._Report("20261113001122", "지역난방공사", "분기보고서 (2026.09)", date(2026, 11, 13), "2026.09", "분기")
        paras = dart._document_paragraphs(buf.getvalue(), report, "00161142")
        self.assertTrue(any("지역난방" in p for p in paras))
        self.assertEqual(dart._document_paragraphs(buf.getvalue(), report, "00000000"), ())

        # 3. _official_candidates binds KRX short name (서울가스 017390) to DART legal name (서울도시가스 017390)
        doc_seoul = _doc(
            "017390",
            "서울도시가스",
            "당사는 서울 및 경기 지역 수요처에 도시가스를 공급하고 있습니다.",
        )
        request = {"topic": "도시가스 공급", "role": "direct", "listedOnly": True, "limit": 4}
        directory = [{
            "name": "서울가스",
            "ticker": "017390",
            "field": "seed",
            "products": "",
            "sector": "",
            "domainTopic": "도시가스 공급",
            "domainTerms": ("도시가스 공급", "도시가스"),
            "matchedField": "seed",
        }]
        profiles: dict = {}
        diagnostics: dict = {}
        with patch("backend.services.chat.industry_discovery.dart_api_key", return_value="test-key"), \
                patch("backend.services.chat.industry_discovery._listed_company", AsyncMock(return_value={"name": "서울가스", "ticker": "017390"})), \
                patch("backend.services.chat.industry_discovery.load_business_documents", AsyncMock(return_value={"017390": doc_seoul})):
            verified, _related, _details = await _official_candidates(
                [],
                [],
                request,
                diagnostics,
                set(),
                directory,
                expanded_terms=("도시가스", "LNG"),
                profiles_out=profiles,
            )
        self.assertTrue(verified)
        self.assertEqual(verified[0]["name"], "서울가스")
        self.assertEqual(verified[0]["ticker"], "017390")
        self.assertIn("서울가스", profiles)
        self.assertEqual(profiles["서울가스"]["name"], "서울가스")
        self.assertEqual(profiles["서울가스"]["filingCompanyName"], "서울도시가스")
        # Local officialAudit is keyed by company; the export stored a list.
        self.assertNotEqual(diagnostics["officialAudit"]["서울가스"]["dartStatus"], "company_name_mismatch")

    def test_short_theme_query_routes_to_ai_router_when_krx_unavailable(self):
        q = "겨울철 관련 테마주"
        res = resolve_context(q, {})
        self.assertEqual(res.get("responseMode"), "industry_discovery")
        dec = should_invoke_intent_router(q, res, krx_direct_hits=None, krx_unavailable=True)
        self.assertTrue(dec.use_ai_router)
        self.assertEqual(dec.reason, "krx_unavailable_fallback")
        # Constrained strict-role queries stay on fast-path even if KRX is unavailable
        strict_q = "보일러를 직접 제조하는 상장사 알려줘"
        strict_res = resolve_context(strict_q, {})
        self.assertFalse(
            should_invoke_intent_router(strict_q, strict_res, krx_direct_hits=None, krx_unavailable=True).use_ai_router
        )
