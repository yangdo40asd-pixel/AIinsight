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


if __name__ == "__main__":
    unittest.main()
