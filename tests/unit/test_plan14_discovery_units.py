"""Pure-stdlib unit tests for Plan 14 Stages A/B: topic normalization, claim matching, and diagnostics."""
from __future__ import annotations

import unittest

from backend.llm.turn_output import industry_activity_supported, industry_subject_pattern
from backend.services.chat.discovery_diagnostics import DiscoveryDiagnostics, format_empty_discovery
from backend.services.chat.question_scope import company_discovery_request


class TopicNormalizationTests(unittest.TestCase):
    def test_strips_business_sector_suffixes_both_spaced_and_attached(self):
        cases = [
            ("방산 사업 관련 테마주를 알려줘", "방산", "direct"),
            ("방산사업 관련주 알려줘", "방산", "direct"),
            ("방산 사업 제조사 알려줘", "방산", "manufacturing"),
            ("우주항공 분야 관련 상장사 알려줘", "우주항공", "direct"),
            ("반도체 장비 업종 관련 기업", "반도체 장비", "direct"),
        ]
        for query, expected_topic, expected_role in cases:
            with self.subTest(query=query):
                req = company_discovery_request(query)
                self.assertIsNotNone(req)
                self.assertEqual(req["topic"], expected_topic)
                self.assertEqual(req["role"], expected_role)

    def test_preserves_protected_compound_nouns(self):
        for query, expected_topic in (
            ("방위산업 관련주 알려줘", "방위산업"),
            ("부동산 관련 상장사 알려줘", "부동산"),
            ("수산업 관련 기업 알려줘", "수산업"),
        ):
            with self.subTest(query=query):
                req = company_discovery_request(query)
                self.assertIsNotNone(req)
                self.assertEqual(req["topic"], expected_topic)

    def test_recognizes_existence_question_wordings_and_compound_product_nouns(self):
        from backend.llm.turn_output import industry_compound_subject_pattern

        for query, expected_topic in (
            ("거울 관련 주식이 있는지 알려줘", "거울"),
            ("4계절 관련 주식이 있는지 알려줘", "4계절"),
            ("간편식 관련 상장사가 있을지 알려줘", "간편식"),
            ("컴퓨터 부품 관련 어떤 기업이 있는지 알려줘", "컴퓨터 부품"),
        ):
            with self.subTest(query=query):
                req = company_discovery_request(query)
                self.assertIsNotNone(req)
                self.assertEqual(req["topic"], expected_topic)

        hmr = industry_compound_subject_pattern("간편식")
        self.assertIsNotNone(hmr.search("가정간편식(HMR), 냉동만두"))
        self.assertIsNotNone(hmr.search("냉동간편식 및 소스류"))

        pc = industry_compound_subject_pattern("컴퓨터")
        self.assertIsNotNone(pc.search("개인용컴퓨터 및 주변기기"))

        mirror = industry_compound_subject_pattern("거울")
        self.assertIsNotNone(mirror.search("차량용거울, 광학부품"))

        ramen = industry_compound_subject_pattern("라면")
        self.assertIsNotNone(ramen.search("봉지라면, 용기라면"))
        self.assertIsNone(ramen.search("적자기업이라면 주의가 필요하다"))


class NaturalKoreanClaimMatchingTests(unittest.TestCase):
    def _article(self, text: str, title: str = "") -> dict:
        return {"title": title or text[:30], "excerpt": text}

    def test_accepts_natural_korean_word_orders_and_direct_business_claims(self):
        defense = industry_subject_pattern("방산")
        s1 = "방산 전문 제조사 현대로템은 전차와 장갑차를 국내에서 생산하고 있다."
        self.assertTrue(industry_activity_supported(
            self._article(s1), "현대로템", defense, "manufacturing", s1,
        ))

        s2 = "한화에어로스페이스는 방산 부문에서 자주포를 생산하고 있다."
        self.assertTrue(industry_activity_supported(
            self._article(s2), "한화에어로스페이스", defense, "manufacturing", s2,
        ))

        s3 = "한화에어로스페이스는 방산 사업을 영위하고 있으며 올해 수주 잔고를 확대했다."
        self.assertTrue(industry_activity_supported(
            self._article(s3), "한화에어로스페이스", defense, "business", s3,
        ))

        s4 = "LIG넥스원은 방산 분야 수출 확대에 힘입어 실적이 성장했다."
        self.assertTrue(industry_activity_supported(
            self._article(s4), "LIG넥스원", defense, "business", s4,
        ))

    def test_preserves_strict_negative_and_counterexample_guards(self):
        drone = industry_subject_pattern("드론")
        ebike = industry_subject_pattern("전기자전거")
        defense = industry_subject_pattern("방산")

        # Instrument usage (not manufacturer)
        s_inst = "다온시멘트 공장은 산업용 드론으로 설비를 점검하는 시스템을 도입했다."
        self.assertFalse(industry_activity_supported(
            self._article(s_inst), "다온시멘트", drone, "manufacturing", s_inst,
        ))

        # Parts supplier rejected for finished-product manufacturing
        s_parts = "가온공급은 전기자전거 부품을 생산해 납품한다."
        self.assertFalse(industry_activity_supported(
            self._article(s_parts), "가온공급", ebike, "manufacturing", s_parts,
        ))

        # Future plan rejected
        s_plan = "테스트방산은 내년 방산 사업 진출을 검토 중이다."
        self.assertFalse(industry_activity_supported(
            self._article(s_plan), "테스트방산", defense, "business", s_plan,
        ))

        # Pure stock price / theme headline without business activity rejected
        s_stock = "테스트방산 주가가 방산 관련주 강세에 상한가를 기록했다."
        self.assertFalse(industry_activity_supported(
            self._article(s_stock), "테스트방산", defense, "business", s_stock,
        ))

    def test_accepts_adnominal_and_brand_appositive_clauses_while_rejecting_parts_and_plans(self):
        from backend.services.chat.article_actor_extractor import (
            extract_article_actors,
            extract_corroborated_launches,
            extract_headline_companies,
        )

        product = industry_subject_pattern("짜장라면")
        cases_true = [
            ("가람식품", "manufacturing", "가람식품은 짜장라면 브랜드 '검은면'을 생산·판매하고 있다."),
            ("가람식품", "manufacturing", "가람식품이 생산하는 짜장라면 '검은면'이 누적 판매를 늘렸다."),
            ("가람식품", "manufacturing", "가람식품이 직접 제조하는 짜장라면 '검은면'은 국내 공장에서 나온다."),
            ("나래푸드", "manufacturing", "나래푸드가 만든 짜장라면 신제품 '진한면'이 주목받고 있다."),
            ("나래푸드", "release", "나래푸드가 출시한 짜장라면 '진한면'이 호응을 얻고 있다."),
            ("나래푸드", "release", "나래푸드는 짜장라면 신제품 '진한면' 등을 선보였다."),
        ]
        for name, role, sentence in cases_true:
            with self.subTest(sentence=sentence):
                self.assertTrue(industry_activity_supported(
                    self._article(sentence), name, product, role, sentence,
                ))

        # Own-production check on adnominal clause
        s_own = "가람식품이 직접 제조하는 짜장라면 '검은면'은 국내 공장에서 나온다."
        self.assertTrue(industry_activity_supported(
            self._article(s_own), "가람식품", product, "manufacturing", s_own, own_production=True,
        ))
        s_no_own = "가람식품이 생산하는 짜장라면 '검은면'이 누적 판매를 늘렸다."
        self.assertFalse(industry_activity_supported(
            self._article(s_no_own), "가람식품", product, "manufacturing", s_no_own, own_production=True,
        ))

        # Counterexamples: parts, plans, and wrong role must still fail
        filter_subj = industry_subject_pattern("정수기")
        for name, subj, role, sentence in (
            ("가람전자", filter_subj, "manufacturing", "가람전자가 직접 제조하는 정수기 필터가 인기다."),
            ("가람전자", filter_subj, "manufacturing", "가람전자는 정수기의 필터를 직접 제조하고 있습니다."),
            ("가람식품", product, "manufacturing", "가람식품이 출시한 짜장라면 '검은면'이 인기다."),
            ("가람식품", product, "manufacturing", "가람식품은 짜장라면 신제품을 내년 생산할 계획이다."),
        ):
            with self.subTest(counterexample=sentence):
                self.assertFalse(industry_activity_supported(
                    self._article(sentence), name, subj, role, sentence,
                ))

        # Headline & actor extraction without commas or with editorial tags
        self.assertEqual(extract_headline_companies("[단독] 가람식품·나래푸드, 짜장라면 신제품 경쟁"), ["가람식품", "나래푸드"])
        self.assertEqual(extract_headline_companies("[포토] 나래푸드 ‘진한면’ 출시"), ["나래푸드"])
        article = {
            "id": "n1",
            "title": "[포토] 나래푸드 짜장라면 ‘진한면’ 출시",
            "excerpt": "나래푸드가 출시한 짜장라면 ‘진한면’이 출시 한 달 만에 주목받았다.",
        }
        actors = extract_article_actors(article, known_companies=("나래푸드",))
        self.assertIn("나래푸드", actors)
        launches = extract_corroborated_launches([article], product, known_companies=("나래푸드",))
        self.assertEqual(len(launches), 1)
        self.assertEqual((launches[0]["name"], launches[0]["product"]), ("나래푸드", "진한면"))

    def test_dart_self_description_and_production_phrasing_accepted_while_third_party_rejected(self):
        noodles = industry_subject_pattern("면류")
        ramen = industry_subject_pattern("라면")
        drone = industry_subject_pattern("드론")

        for name, subj, sentence in (
            ("다온식품", noodles, "다온식품은 면류를 제조·판매하는 종합식품기업입니다."),
            ("다온식품", ramen, "다온식품은 라면 및 스낵을 생산하여 판매하고 있습니다."),
            ("다온식품", noodles, "다온식품의 주요 사업은 면류 제조 및 판매입니다."),
        ):
            with self.subTest(sentence=sentence):
                self.assertTrue(industry_activity_supported(
                    self._article(sentence), name, subj, "manufacturing", sentence,
                ))

        third_party = "다온부품은 드론을 제조하는 기업에 핵심 부품을 납품하고 있다."
        self.assertFalse(industry_activity_supported(
            self._article(third_party), "다온부품", drone, "manufacturing", third_party,
        ))

    def test_rank_directory_by_article_mentions_and_naver_news_corroboration(self):
        from backend.services.chat.article_actor_extractor import (
            find_company_topic_news_evidence,
            rank_directory_by_article_mentions,
        )

        filler = [
            {"name": f"무관식품{i}", "ticker": f"9000{i:02d}", "products": "가공식품", "field": "product"}
            for i in range(15)
        ]
        target_a = {"name": "다온식품", "ticker": "003230", "products": "라면, 면류", "field": "product"}
        target_b = {"name": "가람식품", "ticker": "004370", "products": "면류, 스낵", "field": "product"}
        articles = [
            {
                "id": "a1",
                "title": "다온식품 주가 주목… 프리미엄 짜장라면 ‘검은면’ 신제품 인기",
                "excerpt": "다온식품의 대표 짜장라면 ‘검은면’ 판매가 호조를 보이며 소비자 반응이 이어지고 있다.",
            },
            {
                "id": "a2",
                "title": "가람식품, 신제품 출시 확대",
                "excerpt": "업계에 따르면 신제품 짜장라면 ‘진한면’이 대형마트 판매 상위권에 올랐다.",
            },
            {
                "id": "a3",
                "title": "다온식품, 해외 시장서 짜장라면 수출 확대",
                "excerpt": "다온식품의 짜장라면 제품군이 동남아와 미주 지역으로 판매처를 넓히고 있다.",
            },
            {
                "id": "a4",
                "title": "무관식품0 급등… 짜장라면 관련주 상한가",
                "excerpt": "무관식품0 주가가 짜장라면 테마 강세에 급등 마감했다.",
            },
        ]

        mentioned, unmentioned = rank_directory_by_article_mentions([*filler, target_b, target_a], articles)
        self.assertEqual([row["name"] for row in mentioned[:2]], ["다온식품", "가람식품"])
        self.assertEqual(len(unmentioned), 14)

        subject = industry_subject_pattern("짜장라면")
        hit_a = find_company_topic_news_evidence(articles, "다온식품", subject)
        self.assertIsNotNone(hit_a)
        self.assertEqual(hit_a[2], "검은면")

        # Title mentions company while excerpt mentions topic -> corroborated
        hit_b = find_company_topic_news_evidence(articles, "가람식품", subject)
        self.assertIsNotNone(hit_b)
        self.assertEqual(hit_b[0]["id"], "a2")

        # Pure stock-price / theme-surge article must still be rejected
        self.assertIsNone(find_company_topic_news_evidence(articles, "무관식품0", subject))



class DiscoveryDiagnosticsTests(unittest.TestCase):
    def test_provider_failure_reported_distinctly(self):
        req = {"topic": "방산", "role": "direct", "listedOnly": True, "ownProduction": False}
        diag = DiscoveryDiagnostics(krx_status="unavailable")
        text, suggestions = format_empty_discovery(req, diag)
        self.assertIn("거래소 상장법인 목록", text)
        self.assertEqual(suggestions, [])

    def test_more_action_reports_no_additional_companies(self):
        req = {"topic": "방산", "role": "direct", "listedOnly": False, "ownProduction": False}
        diag = DiscoveryDiagnostics(queries_total=3, queries_failed=0)
        text, suggestions = format_empty_discovery(req, diag, action="more")
        self.assertIn("추가로 확인하지 못했어요", text)
        self.assertEqual(suggestions, [])

    def test_role_rejection_offers_relaxation_chip_when_not_own_production(self):
        req = {"topic": "방산", "role": "manufacturing", "listedOnly": True, "ownProduction": False}
        diag = DiscoveryDiagnostics(articles_fetched=6, queries_total=2, rejected_by_role=3)
        text, suggestions = format_empty_discovery(req, diag)
        self.assertIn("제조·생산", text)
        self.assertTrue(any(s["id"] == "relax-role-filter" for s in suggestions))

    def test_own_production_rejection_preserves_strict_message_and_no_unverified_chip(self):
        req = {"topic": "전기자전거", "role": "manufacturing", "listedOnly": True, "ownProduction": True}
        diag = DiscoveryDiagnostics(articles_fetched=4, queries_total=2, rejected_by_own_production=2)
        text, suggestions = format_empty_discovery(req, diag)
        self.assertIn("자체 생산이 확인된 국내 상장사", text)
        self.assertEqual(suggestions, [])

    def test_listing_rejection_offers_listing_relaxation_chip(self):
        req = {"topic": "드론", "role": "direct", "listedOnly": True, "ownProduction": False}
        diag = DiscoveryDiagnostics(articles_fetched=5, queries_total=2, rejected_by_listing=2)
        text, suggestions = format_empty_discovery(req, diag)
        self.assertIn("국내 상장 종목", text)
        self.assertTrue(any(s["id"] == "relax-listing-filter" for s in suggestions))


class ExecutionTraceAndProviderGuardTests(unittest.TestCase):
    def test_execution_trace_records_steps_redacts_secrets_and_computes_status(self):
        from backend.core.execution_trace import (
            finish_turn_trace,
            record_trace_step,
            reset_turn_trace,
            start_turn_trace,
        )

        token = start_turn_trace("컴퓨터 부품 관련 주식을 알려줘")
        try:
            record_trace_step(
                stage="context",
                module="backend.services.chat.context_resolver.resolve_context",
                title="질문 해석 및 경로 라우팅",
                status="ok",
                summary="intent=explore, mode=industry_discovery",
                duration_ms=5,
                detail={"api_key": "SHOULD_NOT_LEAK", "topic": "컴퓨터 부품"},
            )
            record_trace_step(
                stage="llm",
                module="backend.llm.generation.generate_response",
                title="LLM · groq",
                status="error",
                summary="Groq 429 호출 제한",
                error="rate_limited(429)",
                duration_ms=420,
                detail={"authorization": "Bearer secret", "provider": "groq"},
            )
            trace = finish_turn_trace(
                intent="explore",
                response_mode="industry_discovery",
                effective_question="컴퓨터 부품 관련 주식을 알려줘",
            )
        finally:
            reset_turn_trace(token)

        self.assertIsNotNone(trace)
        self.assertEqual(trace["overallStatus"], "error")
        self.assertEqual(len(trace["steps"]), 2)
        self.assertEqual(trace["steps"][0]["detail"]["api_key"], "[REDACTED]")
        self.assertEqual(trace["steps"][1]["detail"]["authorization"], "[REDACTED]")
        self.assertEqual(trace["steps"][0]["detail"]["topic"], "컴퓨터 부품")
        self.assertEqual(len(trace["issues"]), 1)
        self.assertIn("rate_limited(429)", trace["issues"][0])

    def test_turn_scoped_provider_guard_isolates_cooldown_per_turn(self):
        from backend.llm.provider_guard import (
            provider_cooldown_remaining,
            record_rate_limit,
            reset_turn_cooldowns,
            restore_turn_cooldowns,
        )

        # Outside any turn scope -> never sticks globally
        record_rate_limit("groq", retry_after=10.0)
        self.assertEqual(provider_cooldown_remaining("groq"), 0.0)

        tok = reset_turn_cooldowns()
        try:
            self.assertEqual(provider_cooldown_remaining("groq"), 0.0)
            record_rate_limit("groq", retry_after=15.0)
            self.assertGreater(provider_cooldown_remaining("groq"), 0.0)
            self.assertEqual(provider_cooldown_remaining("gemini"), 0.0)
        finally:
            restore_turn_cooldowns(tok)

        # After turn exits, next turn starts clean
        self.assertEqual(provider_cooldown_remaining("groq"), 0.0)

    def test_pipeline_trace_modal_pure_helpers(self):
        from frontend.components.pipeline_trace_modal import (
            PipelineTraceModalController,
            build_trace_export_json,
            extract_traced_turns,
            latest_trace_status,
            status_visual,
        )

        messages = [
            {"role": "user", "content": "질문 1"},
            {
                "id": "m1",
                "role": "assistant",
                "content": "답변 1",
                "executionTrace": {
                    "question": "질문 1",
                    "overallStatus": "warning",
                    "totalMs": 320,
                    "steps": [{"stage": "context", "status": "ok", "title": "라우팅"}],
                    "issues": ["DART 일부 타임아웃"],
                },
            },
        ]
        turns = extract_traced_turns(messages)
        self.assertEqual(len(turns), 1)
        self.assertEqual(turns[0]["turnNumber"], 1)
        self.assertEqual(latest_trace_status(messages), "warning")
        self.assertEqual(latest_trace_status([]), "idle")
        self.assertEqual(status_visual("error")["label"], "오류")
        exported = build_trace_export_json(turns[0]["trace"])
        self.assertIn("DART 일부 타임아웃", exported)

        # Safe to construct without NiceGUI runtime
        ctrl = PipelineTraceModalController(get_messages=lambda: messages)
        self.assertEqual(ctrl.selected_index, -1)


class IntentRouteGroundingTests(unittest.TestCase):
    def test_semantic_topic_grounding_accepts_normalized_and_paraphrased_topics_while_blocking_hallucinations(self):
        from backend.llm.turn_output import is_intent_topic_grounded, validate_intent_route

        q_self_employed = "요즘 자영업자들이 힘든거 같은데 자영업자들을 돕는 기업들을 추천해줘"

        # 1. Normalized topic with anchorSpan passes
        self.assertTrue(is_intent_topic_grounded(q_self_employed, "자영업자 지원", "자영업자들을 돕는"))
        payload_with_anchor = (
            '{"route":"industry_discovery","anchorSpan":"자영업자들을 돕는","topic":"자영업자 지원",'
            '"role":"direct","listedOnly":true,"ownProduction":false,'
            '"searchHints":["POS","결제 단말기","키오스크","소상공인"]}'
        )
        self.assertEqual(validate_intent_route(payload_with_anchor, question=q_self_employed), [])

        # 2. Even without anchorSpan, Korean plural/particle stem ('자영업자들을' -> '자영업자') grounds '자영업자 지원'
        self.assertTrue(is_intent_topic_grounded(q_self_employed, "자영업자 지원", ""))
        payload_no_anchor = (
            '{"route":"industry_discovery","topic":"자영업자 지원",'
            '"role":"direct","listedOnly":true,"ownProduction":false,'
            '"searchHints":["POS","키오스크","소상공인"]}'
        )
        self.assertEqual(validate_intent_route(payload_no_anchor, question=q_self_employed), [])

        # 3. Pure paraphrase ('불 끄는 장비' -> '소방 장비') succeeds via verbatim anchorSpan
        q_fire = "불 끄는 장비 만드는 회사 알려줘"
        self.assertTrue(is_intent_topic_grounded(q_fire, "소방 장비", "불 끄는 장비"))
        payload_paraphrase = (
            '{"route":"industry_discovery","anchorSpan":"불 끄는 장비","topic":"소방 장비",'
            '"role":"manufacturing","listedOnly":true,"ownProduction":false,"searchHints":["소방","소화기"]}'
        )
        self.assertEqual(validate_intent_route(payload_paraphrase, question=q_fire), [])

        # 4. Off-topic LLM hallucination is strictly rejected
        q_off = "이모티콘을 두 개 그려줄래?"
        self.assertFalse(is_intent_topic_grounded(q_off, "반도체", ""))
        self.assertFalse(is_intent_topic_grounded(q_off, "반도체", "반도체"))
        payload_hallucinated = (
            '{"route":"industry_discovery","anchorSpan":"","topic":"반도체",'
            '"role":"direct","listedOnly":true,"ownProduction":false,"searchHints":["메모리"]}'
        )
        self.assertEqual(
            validate_intent_route(payload_hallucinated, question=q_off),
            ["ungrounded_intent_route_topic"],
        )

        # 5. Forbidden hype/ticker in topic is rejected even when grounded
        payload_hype = (
            '{"route":"industry_discovery","anchorSpan":"자영업자들을 돕는","topic":"자영업자 수혜주",'
            '"role":"direct","listedOnly":true,"ownProduction":false,"searchHints":[]}'
        )
        self.assertEqual(
            validate_intent_route(payload_hype, question=q_self_employed),
            ["forbidden_intent_route_topic"],
        )
        payload_ticker = (
            '{"route":"industry_discovery","anchorSpan":"자영업자들을 돕는","topic":"005930",'
            '"role":"direct","listedOnly":true,"ownProduction":false,"searchHints":[]}'
        )
        self.assertEqual(
            validate_intent_route(payload_ticker, question=q_self_employed),
            ["forbidden_intent_route_topic"],
        )


if __name__ == "__main__":
    unittest.main()

