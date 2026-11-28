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
            ("가람전자", filter_subj, "manufacturing", "가람전자가 생산하는 세제와 정수기를 유통업체가 함께 판매한다."),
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
        launches = extract_corroborated_launches([article], product)
        self.assertEqual(len(launches), 1)
        self.assertEqual((launches[0]["name"], launches[0]["product"]), ("나래푸드", "진한면"))
        sold = {**article, "title": "나래푸드 짜장라면 ‘진한면’ 판매 인기", "excerpt": "나래푸드의 짜장라면 ‘진한면’이 인기다."}
        self.assertEqual(extract_corroborated_launches([sold], product, known_companies=("나래푸드",)), [])

    def test_product_corroboration_checks_the_same_brand_in_the_headline_and_body(self):
        from backend.services.chat.article_actor_extractor import find_company_topic_news_evidence

        article = {"title": "가람물산, 무선 청소기 ‘가람홈’ 판매 확대",
                   "excerpt": "가람홈은 온라인 채널에서 판매를 확대하고 있다."}
        subject = industry_subject_pattern("무선 청소기")
        self.assertEqual(find_company_topic_news_evidence([article], "가람물산", subject)[2], "가람홈")
        other_product = {**article, "excerpt": "나래홈은 온라인 채널에서 판매를 확대하고 있다."}
        self.assertIsNone(find_company_topic_news_evidence([other_product], "가람물산", subject))


class DiscoveryDiagnosticsTests(unittest.TestCase):
    def test_trace_export_keeps_status_and_redacts_credentials_without_question_text(self):
        from backend.core.execution_trace import finish_turn_trace, record_trace_step, reset_turn_trace, start_turn_trace
        from frontend.components.pipeline_trace_modal import build_trace_export_json, extract_traced_turns, latest_trace_status

        token = start_turn_trace()
        try:
            record_trace_step(stage="llm", module="backend.llm.generation", title="모델 호출", status="error",
                              error="HTTP 429, Authorization: Bearer private-value",
                              detail={"nested": {"api_key": "another-value"}, "status": 429})
            trace = finish_turn_trace(intent="general")
        finally:
            reset_turn_trace(token)
        self.assertIsNone(finish_turn_trace())
        messages = [{"role": "assistant", "originalQuestion": "private question", "executionTrace": trace}]
        self.assertEqual(extract_traced_turns(messages)[0]["question"], "private question")
        self.assertEqual(latest_trace_status(messages), "error")
        exported = build_trace_export_json(trace)
        for secret in ("private-value", "another-value", "private question"):
            self.assertNotIn(secret, exported)
        self.assertIn("429", exported)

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


if __name__ == "__main__":
    unittest.main()
