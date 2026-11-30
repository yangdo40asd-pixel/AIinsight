"""Question-specific concept adaptation without network or provider calls."""
from __future__ import annotations

import unittest
from copy import deepcopy
from unittest.mock import AsyncMock, patch

from backend.llm.answer_validation import validate_generated_answer
from backend.services.chat.answer_requirements import extract_answer_requirements
from backend.services.chat.concept_response import (
    build_concept_grounding,
    build_concept_prompt,
)
from backend.services.chat.context_resolver import resolve_context
from backend.services.chat.orchestrator import process_chat_message
from backend.services.chat.term_glossary import resolve_concept_entry
from db.repositories import InMemoryAnalysisResultRepository, InMemoryConversationRepository


class AnswerRequirementsTests(unittest.TestCase):
    def test_beginner_language_is_independent_of_detail_and_length(self) -> None:
        for message in (
            "반도체가 뭐야? 주식을 처음 보는 사람도 이해하게 설명해줘.",
            "ESS를 비전공자에게 쉽게 설명해줘.",
            "PBR을 어려운 표현 빼고 알려줘.",
            "로봇을 처음 배우는 사람이 알 수 있게 말해줘.",
        ):
            with self.subTest(message=message):
                req = extract_answer_requirements(message)
                self.assertEqual(req["audience"], "beginner")
                self.assertEqual(req["verbosity"], "standard")
                self.assertIsNone(req["requestedLines"])
        req = extract_answer_requirements("초보자도 이해하게 자세히 설명해줘")
        self.assertEqual((req["audience"], req["verbosity"]), ("beginner", "detailed"))

    def test_last_explicit_length_and_line_count_have_clear_precedence(self) -> None:
        self.assertEqual(extract_answer_requirements("자세히 말고 핵심만 짧게")['verbosity'], 'brief')
        self.assertEqual(extract_answer_requirements("짧게 말고 더 자세히")['verbosity'], 'detailed')
        for phrase, count in (("한 줄", 1), ("두 문장", 2), ("세줄", 3), ("네 줄", 4), ("5줄", 5)):
            with self.subTest(phrase=phrase):
                req = extract_answer_requirements(f"자세히 설명하되 {phrase}로 정리해줘")
                self.assertEqual(req["requestedLines"], count)
                self.assertEqual(req["verbosity"], "brief")

    def test_requirements_do_not_leak_between_questions(self) -> None:
        extract_answer_requirements("초보자에게 세 줄로 설명해줘")
        req = extract_answer_requirements("HBM은 일반 메모리랑 뭐가 달라?")
        self.assertEqual((req['audience'], req['verbosity'], req['requestedLines']), ('general', 'standard', None))
        self.assertEqual(req['conceptTask'], 'comparison')

    def test_concept_task_separates_definition_comparison_interpretation_and_example(self) -> None:
        cases = (
            ("PER이 뭐야?", "definition"),
            ("PBR이랑은 뭐가 달라?", "comparison"),
            ("PER이 낮으면 무조건 싼 주식이라는 뜻이야?", "interpret"),
            ("방금 설명을 쉬운 가상 숫자로 예를 들어줘.", "example"),
        )
        for question, task in cases:
            with self.subTest(question=question):
                self.assertEqual(extract_answer_requirements(question)['conceptTask'], task)
        self.assertTrue(extract_answer_requirements(cases[-1][0])['hypothetical'])
        self.assertFalse(extract_answer_requirements("생활 속 비유로 설명해줘")['hypothetical'])


class ConceptResponseTests(unittest.IsolatedAsyncioTestCase):
    def test_customization_generalizes_across_known_terms(self) -> None:
        for question in (
            "반도체가 뭐야? 주식을 처음 보는 사람도 이해하게 설명해줘.",
            "ESS를 초보자에게 설명해줘", "PBR을 자세히 설명해줘",
            "PER이 낮으면 무조건 싼 주식이라는 뜻이야?",
            "HBM은 일반 메모리랑 뭐가 달라? 초보자도 이해하게 설명해줘.",
        ):
            with self.subTest(question=question):
                requirements = extract_answer_requirements(question)
                self.assertTrue(requirements["audience"] == "beginner"
                                or requirements["verbosity"] == "detailed"
                                or requirements["conceptTask"] == "interpret")
    async def test_plain_per_uses_model_with_glossary_grounding(self):
        model = AsyncMock(return_value={
            "mode": "gemini", "provider": "gemini", "model": "fixture", "text": "주당순이익과 주가를 비교합니다.",
        })
        with patch("backend.services.chat.orchestrator.conversation_repo", InMemoryConversationRepository()), \
             patch("backend.services.chat.orchestrator.analysis_result_repo", InMemoryAnalysisResultRepository()), \
             patch("backend.services.chat.orchestrator.generate_response", model):
            msg = (await process_chat_message("PER이 뭐야?"))["message"]
        model.assert_awaited_once()
        self.assertEqual(model.call_args.kwargs["evidence"]["conceptInfo"]["conceptKey"], "per")
        self.assertEqual(msg["content"], "주당순이익과 주가를 비교합니다.")
        self.assertEqual(msg["generationMeta"]["mode"], "gemini")

    def test_grounding_uses_only_resolved_terms_and_does_not_mutate_info(self) -> None:
        info = resolve_concept_entry("반도체가 뭐야?")
        before = deepcopy(info)
        grounding = build_concept_grounding(info)
        self.assertIn("반도체", grounding)
        self.assertNotIn("PER(주가수익비율)", grounding)
        self.assertNotIn("살펴볼까요?", grounding)
        self.assertEqual(info, before)
        self.assertEqual(build_concept_grounding({"conceptKey": "unregistered:x", "answerText": "설명 불가"}), "")

    def test_dynamic_comparison_gets_both_member_definitions(self) -> None:
        grounding = build_concept_grounding({"conceptKey": "compare:hbm:memory", "isKnownGlossaryTerm": True})
        self.assertIn("HBM", grounding)
        self.assertIn("메모리 반도체", grounding)
        self.assertNotIn("PBR(주가순자산비율)", grounding)
        prompt = build_concept_prompt("HBM은 메모리와 뭐가 달라?", {"conceptKey": "compare:hbm:memory"})
        self.assertIn("부분집합", prompt)

    def test_prompt_respects_audience_and_exact_lines_without_boilerplate(self) -> None:
        question = "초보자에게 반도체를 세 줄로 쉽게 설명해줘"
        prompt = build_concept_prompt(question, resolve_concept_entry(question))
        self.assertIn("생활 예시", prompt)
        self.assertIn("정확히 3줄", prompt)
        self.assertIn("제목·마무리를 추가하지", prompt)
        self.assertNotIn("선택사항으로 한 번만 제안", prompt)

    def test_hypothetical_examples_do_not_disable_real_financial_validation(self) -> None:
        prompt = build_concept_prompt("PER을 가상 숫자로 예를 들어줘", resolve_concept_entry("PER이 뭐야?"))
        self.assertIn("가상 예시", prompt)
        self.assertIn("검증된 계산", prompt)
        self.assertIn("공식 금융 근거 검사를 우회하지", prompt)
        self.assertIn("현재 주가·실제 실적", prompt)
        question = "PER을 가상 숫자로 예를 들어줘"
        routing = resolve_context(question, {})
        self.assertEqual(routing["intent"], "concept")
        self.assertEqual(routing["conceptInfo"]["conceptKey"], "per")
        data = {"intent": "concept", "conceptInfo": resolve_concept_entry("PER이 뭐야?"),
                "answerRequirements": extract_answer_requirements(question)}
        example = "가상 예시로 주가 10,000원, EPS 1,000원이면 PER은 10배입니다."
        self.assertEqual(validate_generated_answer(example, data), [])
        self.assertTrue(validate_generated_answer("PER이 실제로 10배입니다.", data))
        self.assertTrue(validate_generated_answer(example, {**data, "intent": "analyze"}))


if __name__ == "__main__":
    unittest.main()
