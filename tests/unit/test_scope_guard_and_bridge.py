"""Unit tests for Stage A off-topic scope defense, empathetic bridging, and pendingAction flows."""
from __future__ import annotations

import unittest
from unittest.mock import patch

from backend.services.chat.context_resolver import resolve_context
from backend.services.chat.question_scope import company_discovery_request, scope_guidance_plan
from backend.services.chat.scope_bridge import build_scope_bridge
from backend.services.chat.scope_guard import (
    classify_non_financial_category,
    has_narrow_theme_subtopic,
    is_casual_everyday_utterance,
    is_everyday_theme_false_positive,
    is_non_financial_company_mention,
    is_non_financial_place_query,
    is_word_boundary_greeting,
)


class ScopeGuardUnitTests(unittest.TestCase):
    def test_word_boundary_greeting_avoids_substring_false_positives(self):
        for non_greeting in (
            "history 알려줘",
            "while 반복문 설명해줘",
            "sushi 맛집 추천",
            "machine learning 뭐야",
            "이순신 장군 누구야?",
        ):
            with self.subTest(query=non_greeting):
                self.assertFalse(is_word_boundary_greeting(non_greeting))

        for greeting in (
            "hi",
            "hello!",
            "안녕하세요",
            "너는 누구야?",
            "지금 MOCK데이터만 사용중인거야?",
        ):
            with self.subTest(query=greeting):
                self.assertTrue(is_word_boundary_greeting(greeting))

    def test_everyday_theme_false_positives_blocked_while_financial_queries_pass(self):
        for casual, theme_id in (
            ("감자칩 칼로리 몇이야?", "semiconductor"),
            ("휴대폰 배터리 빨리 닳아", "secondary-battery"),
            ("로봇청소기 추천해줘", "robotics"),
            ("우리 팀 전력 분석 좀 해줘", "power-infra"),
        ):
            with self.subTest(casual=casual):
                self.assertTrue(is_everyday_theme_false_positive(casual, theme_id, has_financial=False))
                self.assertFalse(is_everyday_theme_false_positive(casual, theme_id, has_financial=True))

        for financial, theme_id in (
            ("반도체 칩 관련주 알려줘", "semiconductor"),
            ("2차전지 배터리 실적 비교해줘", "secondary-battery"),
            ("로봇 관련 상장사 알려줘", "robotics"),
            ("전력설비 수혜주 분석해줘", "power-infra"),
        ):
            with self.subTest(financial=financial):
                self.assertFalse(is_everyday_theme_false_positive(financial, theme_id, has_financial=False))

    def test_non_financial_company_mention_and_travel_guards(self):
        self.assertTrue(is_non_financial_company_mention("삼성전자 고객센터 번호 알려줘", has_financial=False))
        self.assertTrue(is_non_financial_company_mention("삼성전자 면접 팁 알려줘", has_financial=False))
        self.assertFalse(is_non_financial_company_mention("삼성전자 실적과 주가 알려줘", has_financial=True))
        self.assertFalse(is_non_financial_company_mention("삼성전자 채용 확대 실적 영향", has_financial=True))

        self.assertTrue(is_non_financial_place_query("일본 가볼 만한 곳 어디야?"))
        self.assertTrue(is_non_financial_place_query("제주도 여행지 추천해줘"))
        self.assertFalse(is_non_financial_place_query("국내 여행 관련 상장사 알려줘"))
        self.assertIsNone(company_discovery_request("일본 가볼 만한 곳 어디야?"))

    def test_narrow_theme_subtopics_bypass_broad_catalog(self):
        for narrow, theme_id in (
            ("배터리 재활용 관련주 알려줘", "secondary-battery"),
            ("폐배터리 관련 기업 알려줘", "secondary-battery"),
            ("수술 로봇 관련주", "robotics"),
        ):
            with self.subTest(query=narrow):
                self.assertTrue(has_narrow_theme_subtopic(narrow, theme_id))
        self.assertFalse(has_narrow_theme_subtopic("2차전지 관련주 알려줘", "secondary-battery"))
        self.assertFalse(has_narrow_theme_subtopic("반도체 관련주 알려줘", "semiconductor"))

    def test_off_topic_categories(self):
        self.assertEqual(classify_non_financial_category("오늘 날씨가 너무 추워..!!", has_financial=False), "weather_casual")
        self.assertEqual(classify_non_financial_category("일본 가볼 만한 곳 어디야?", has_financial=False), "travel_place")
        self.assertEqual(classify_non_financial_category("감자칩 칼로리 몇이야?", has_financial=False), "food_everyday")
        self.assertEqual(classify_non_financial_category("휴대폰 배터리 빨리 닳아", has_financial=False), "tech_everyday")
        self.assertEqual(classify_non_financial_category("삼성전자 고객센터 번호", has_financial=False), "company_service_career")
        self.assertEqual(classify_non_financial_category("이순신 장군 누구야?", has_financial=False), "trivia_weak")
        self.assertEqual(classify_non_financial_category("갑자기 짜장면이 먹고 싶어졌어", has_financial=False), "casual_chat")
        self.assertEqual(classify_non_financial_category("오늘 너무 피곤하다", has_financial=False), "casual_chat")

    def test_casual_everyday_utterances_separated_from_ambiguous_tasks(self):
        for casual in (
            "갑자기 짜장면이 먹고 싶어졌어",
            "떡볶이 당긴다",
            "오늘 야근해서 너무 지쳤어",
            "주말에 캠핑 가려고 해",
            "그냥 심심해",
        ):
            with self.subTest(casual=casual):
                self.assertTrue(is_casual_everyday_utterance(casual, has_financial=False))

        for non_casual in (
            "이모티콘을 두 개 그려줄래?",
            "파란색과 빨간색 차이는?",
            "야구 경기 분석해줘.",
            "반도체",
            "AI",
        ):
            with self.subTest(non_casual=non_casual):
                self.assertFalse(is_casual_everyday_utterance(non_casual, has_financial=False))


class ScopeBridgeAndResolverTests(unittest.TestCase):
    def test_casual_cold_weather_bridges_empathetically_and_accepts_followup(self):
        plan = scope_guidance_plan("out_of_scope", "오늘 날씨가 너무 추워..!!", can_resume_analysis=False)
        self.assertEqual(plan.category, "weather_casual")
        self.assertIn("춥죠", plan.text)
        self.assertIn("난방", plan.text)
        self.assertIsNotNone(plan.pending_action)
        self.assertEqual(plan.pending_action["type"], "discover_industry")
        self.assertEqual(plan.pending_action["topic"], "난방")
        self.assertTrue(any(str(s.get("id", "")).startswith("scope-bridge-") for s in plan.suggestions))

        context_after = {"pendingAction": plan.pending_action}
        for accept_text in ("응", "그게 뭐뭐 있는데?", "보여줘"):
            with self.subTest(accept_text=accept_text):
                resolved = resolve_context(accept_text, context_after)
                self.assertEqual(resolved["responseMode"], "industry_discovery")
                self.assertEqual(resolved["industryDiscovery"]["topic"], "난방")
                self.assertIsNone(resolved["nextContext"].get("pendingAction"))

    def test_non_financial_company_mention_routes_to_scope_with_company_bridge(self):
        with patch("backend.services.chat.context_resolver.search_krx_stock_sync", return_value=None):
            resolved = resolve_context("삼성전자 고객센터 전화번호 알려줘", {})
        self.assertEqual(resolved["responseMode"], "out_of_scope")
        self.assertEqual(resolved["scopeMentionedCompany"]["name"], "삼성전자")

        plan = scope_guidance_plan(
            "out_of_scope",
            "삼성전자 고객센터 전화번호 알려줘",
            can_resume_analysis=False,
            mentioned_company=resolved["scopeMentionedCompany"],
        )
        self.assertEqual(plan.category, "company_service_career")
        self.assertIn("삼성전자", plan.text)
        self.assertEqual(plan.pending_action["type"], "analyze_company")
        self.assertEqual(plan.pending_action["companyId"], "samsung-elec")

        accepted = resolve_context("응", {"pendingAction": plan.pending_action})
        self.assertEqual(accepted["intent"], "analyze")
        self.assertIn("samsung-elec", accepted["targetCompanyIds"])

    def test_trivia_and_everyday_queries_do_not_force_unrelated_theme_bridge(self):
        for query in ("이순신 장군 누구야?", "영어 번역해줘"):
            with self.subTest(query=query):
                with patch("backend.services.chat.context_resolver.search_krx_stock_sync", return_value=None):
                    resolved = resolve_context(query, {})
                self.assertEqual(resolved["responseMode"], "out_of_scope")
                plan = scope_guidance_plan("out_of_scope", query, can_resume_analysis=False)
                self.assertIsNone(plan.pending_action)

        for casual in ("감자칩 칼로리 몇이야?", "휴대폰 배터리 빨리 닳아", "일본 가볼 만한 곳 어디야?"):
            with self.subTest(casual=casual):
                with patch("backend.services.chat.context_resolver.search_krx_stock_sync", return_value=None):
                    resolved = resolve_context(casual, {})
                self.assertEqual(resolved["responseMode"], "out_of_scope")
                self.assertIsNone(resolved.get("industryDiscovery"))

    def test_narrow_subtopic_routes_to_industry_discovery_not_broad_explore(self):
        with patch("backend.services.chat.context_resolver.search_krx_stock_sync", return_value=None):
            resolved = resolve_context("배터리 재활용 관련주 알려줘", {})
        self.assertEqual(resolved["responseMode"], "industry_discovery")
        self.assertIsNotNone(resolved.get("industryDiscovery"))
        self.assertIn("재활용", resolved["industryDiscovery"]["topic"])


if __name__ == "__main__":
    unittest.main()
