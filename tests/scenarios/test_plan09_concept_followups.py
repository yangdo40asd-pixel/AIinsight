"""Concept meaning and conversation continuity; no provider or financial API calls."""
import unittest

from backend.services.chat.term_glossary import is_concept_follow_up, resolve_concept_entry


class ConceptFollowUpTests(unittest.TestCase):
    def test_hbm_comparison_explains_subtype_and_preserves_shared_theme(self):
        answer = resolve_concept_entry(
            "HBM은 일반 메모리랑 뭐가 달라?",
            {"intent": "concept", "conceptKey": "semiconductor"},
        )
        self.assertEqual(answer["conceptKey"], "compare:hbm:memory")
        self.assertIn("메모리 반도체의 한 종류", answer["answerText"])
        self.assertIn("대역폭", answer["groundingText"])
        self.assertEqual(answer["pendingAction"]["themeId"], "semiconductor")

    def test_implicit_metric_comparison_uses_immediately_prior_term(self):
        answer = resolve_concept_entry(
            "PBR이랑은 뭐가 달라?", {"intent": "concept", "conceptKey": "per"}
        )
        self.assertEqual(answer["conceptKey"], "compare:per:pbr")
        self.assertIn("이익", answer["answerText"])
        self.assertIn("순자산", answer["answerText"])
        self.assertIsNone(answer["pendingAction"])

    def test_standalone_new_term_does_not_implicitly_compare(self):
        answer = resolve_concept_entry(
            "PBR이 뭐야?", {"intent": "concept", "conceptKey": "per"}
        )
        self.assertEqual(answer["conceptKey"], "pbr")

    def test_easier_request_does_not_select_advanced_detail(self):
        context = {"intent": "concept", "conceptKey": "semiconductor"}
        for message in ("쉽게 설명해줘", "더 쉽게 말해줘", "초보자도 이해하게 다시 설명해줘"):
            with self.subTest(message=message):
                self.assertTrue(is_concept_follow_up(message, context))
                answer = resolve_concept_entry(message, context)
                self.assertEqual(answer["conceptKey"], "semiconductor")
                self.assertFalse(answer["isDeepDive"])
                self.assertNotIn("수율", answer["answerText"])

    def test_example_request_retains_active_comparison(self):
        context = {"intent": "concept", "conceptKey": "compare:per:pbr"}
        message = "방금 설명을 쉬운 가상 숫자로 예를 들어줘."
        self.assertTrue(is_concept_follow_up(message, context))
        answer = resolve_concept_entry(message, context)
        self.assertEqual(answer["conceptKey"], "compare:per:pbr")
        self.assertTrue(answer["isKnownGlossaryTerm"])
        self.assertFalse(answer["isDeepDive"])

    def test_new_unknown_term_never_acquires_previous_verified_reference(self):
        context = {"intent": "concept", "conceptKey": "per"}
        for message in ("양자컴퓨터가 뭐야? 쉽게 설명해줘", "양자컴퓨터가 뭐야? 자세히 설명해줘"):
            with self.subTest(message=message):
                self.assertFalse(is_concept_follow_up(message, context))
                answer = resolve_concept_entry(message, context)
                self.assertFalse(answer["isKnownGlossaryTerm"])
                self.assertNotIn("PER", answer["answerText"])

    def test_mixed_industries_do_not_choose_an_arbitrary_exploration_theme(self):
        answer = resolve_concept_entry("반도체와 2차전지 차이가 뭐야?")
        self.assertIsNone(answer["pendingAction"])

    def test_detailed_comparison_followup_keeps_industry_proposal(self):
        answer = resolve_concept_entry(
            "더 자세히 설명해줘",
            {"intent": "concept", "conceptKey": "compare:hbm:memory"},
        )
        self.assertTrue(answer["isDeepDive"])
        self.assertIn("발열 관리", answer["answerText"])
        self.assertEqual(answer["pendingAction"]["themeId"], "semiconductor")

    def test_reformulation_requires_an_active_concept(self):
        self.assertFalse(is_concept_follow_up("쉽게 설명해줘", {"intent": "analyze"}))
        self.assertFalse(is_concept_follow_up("예시를 들어줘", {}))


if __name__ == "__main__":
    unittest.main()
