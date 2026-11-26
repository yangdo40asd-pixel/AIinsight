"""Concept quality contracts: choose useful facts before styling their output.

These tests deliberately use synthetic glossary facts instead of asserting a
particular Korean answer.  They check scope and reading-unit preservation; live
model wording and actual browser readability still require separate inspection.
"""
from __future__ import annotations

from copy import deepcopy
import re
import unittest
from unittest.mock import patch

from backend.services.chat.answer_requirements import extract_answer_requirements
from backend.services.chat.answer_presentation import build_reading_blocks
from backend.services.chat.concept_response import build_concept_grounding, build_concept_prompt


_GLOSSARY = {
    "sample-a": {
        "key": "sample-a",
        "title": "도구 가",
        "definition": "BASIC_A_FACT는 도구의 기본 역할을 설명합니다.",
        "detail": "ADVANCED_A_DETAIL은 내부 부품과 전문 공정을 설명합니다.",
    },
    "sample-b": {
        "key": "sample-b",
        "title": "도구 나",
        "definition": "BASIC_B_FACT는 다른 도구의 기본 역할을 설명합니다.",
        "detail": "ADVANCED_B_DETAIL은 별도의 전문 구조를 설명합니다.",
    },
    "unrelated": {
        "key": "unrelated",
        "title": "무관한 용어",
        "definition": "UNRELATED_FACT를 설명합니다.",
        "detail": "UNRELATED_DETAIL을 설명합니다.",
    },
}


class ConceptGroundingQualityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.info = {"conceptKey": "sample-a", "isKnownGlossaryTerm": True}

    def test_beginner_grounding_omits_unrequested_technical_detail(self) -> None:
        requirements = extract_answer_requirements("처음 보는 사람도 이해하게 설명해줘")
        with patch("backend.services.chat.concept_response.TERM_GLOSSARY", _GLOSSARY):
            selected = build_concept_grounding(self.info, requirements)
        self.assertIn("BASIC_A_FACT", selected)
        self.assertNotIn("ADVANCED_A_DETAIL", selected)
        self.assertNotIn("UNRELATED", selected)

    def test_beginner_detailed_question_can_use_requested_detail(self) -> None:
        requirements = extract_answer_requirements("초보자도 이해하게 작동 원리를 자세히 설명해줘")
        self.assertEqual(requirements["audience"], "beginner")
        self.assertEqual(requirements["verbosity"], "detailed")
        with patch("backend.services.chat.concept_response.TERM_GLOSSARY", _GLOSSARY):
            selected = build_concept_grounding(self.info, requirements)
        self.assertIn("BASIC_A_FACT", selected)
        self.assertIn("ADVANCED_A_DETAIL", selected)
        self.assertNotIn("UNRELATED", selected)

    def test_exact_line_request_does_not_pull_in_a_technical_essay(self) -> None:
        requirements = extract_answer_requirements("초보자에게 두 문장으로 설명해줘")
        with patch("backend.services.chat.concept_response.TERM_GLOSSARY", _GLOSSARY):
            selected = build_concept_grounding(self.info, requirements)
        self.assertEqual(requirements["requestedLines"], 2)
        self.assertIn("BASIC_A_FACT", selected)
        self.assertNotIn("ADVANCED_A_DETAIL", selected)

    def test_comparison_keeps_both_relevant_definitions(self) -> None:
        info = {"conceptKey": "compare:sample-a:sample-b", "isKnownGlossaryTerm": True}
        requirements = extract_answer_requirements("두 도구가 어떻게 다른지 초보자에게 설명해줘")
        with patch("backend.services.chat.concept_response.TERM_GLOSSARY", _GLOSSARY):
            selected = build_concept_grounding(info, requirements)
        self.assertIn("BASIC_A_FACT", selected)
        self.assertIn("BASIC_B_FACT", selected)
        self.assertNotIn("UNRELATED", selected)

    def test_prompt_uses_the_same_audience_scoped_evidence_without_mutation(self) -> None:
        info = deepcopy(self.info)
        before = deepcopy(info)
        requirements = extract_answer_requirements("쉽게 설명해줘")
        with patch("backend.services.chat.concept_response.TERM_GLOSSARY", _GLOSSARY):
            selected = build_concept_grounding(info, requirements)
            prompt = build_concept_prompt("쉽게 설명해줘", info, requirements)
        self.assertIn(selected, prompt)
        self.assertIn("BASIC_A_FACT", prompt)
        self.assertNotIn("ADVANCED_A_DETAIL", prompt)
        self.assertEqual(info, before)
        # The behavior generalizes to another glossary subject, not one canned
        # semiconductor question or answer.
        other = {"conceptKey": "sample-b", "isKnownGlossaryTerm": True}
        with patch("backend.services.chat.concept_response.TERM_GLOSSARY", _GLOSSARY):
            other_prompt = build_concept_prompt("쉽게 설명해줘", other, requirements)
        self.assertIn("BASIC_B_FACT", other_prompt)
        self.assertNotIn("BASIC_A_FACT", other_prompt)


class ConceptReadingQualityTests(unittest.TestCase):
    def test_only_the_first_sentence_is_emphasized_and_all_content_is_preserved(self) -> None:
        sentences = [
            "이 도구는 정보를 저장합니다.",
            "일상에서 사용하는 예를 들어 설명할 수 있습니다.",
            "작동 방식은 다르지만 서로 함께 쓰입니다.",
        ]
        blocks = build_reading_blocks(" ".join(sentences))
        lead = [block for block in blocks if block["kind"] == "lead"]
        self.assertEqual(len(lead), 1)
        self.assertEqual(lead[0]["text"], sentences[0])
        combined = " ".join(block.get("text", "") for block in blocks)
        self.assertEqual(re.sub(r"\s+", " ", combined).strip(), " ".join(sentences))

    def test_long_prose_is_split_without_losing_or_reordering_sentences(self) -> None:
        sentences = [
            f"설명 {index}에서는 독자가 이해해야 할 정보의 역할을 생활 속 예시와 연결해 충분히 풀어서 설명합니다."
            for index in range(1, 8)
        ]
        blocks = build_reading_blocks(" ".join(sentences))
        prose = [block for block in blocks if block["kind"] == "paragraph"]
        self.assertGreater(len(prose), 1)
        combined = " ".join(block.get("text", "") for block in blocks)
        self.assertEqual(combined, " ".join(sentences))
        self.assertTrue(all(len(re.split(r"(?<=[.!?])\s+", block["text"])) <= 2 for block in prose))

    def test_short_replies_do_not_gain_empty_cards_or_sections(self) -> None:
        blocks = build_reading_blocks("네, 이어서 설명하겠습니다.")
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0]["text"], "네, 이어서 설명하겠습니다.")
        self.assertNotIn("items", blocks[0])


if __name__ == "__main__":
    unittest.main()
