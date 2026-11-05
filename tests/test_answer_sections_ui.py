"""Explicit answer-section display contract, using a local UI recorder only."""
import asyncio
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from frontend.components.chat_view import ChatViewController


class AnswerSectionsUITests(TestCase):
    def render_message(self, message):
        labels, buttons = [], []
        fake_ui = MagicMock()
        fake_ui.label.side_effect = lambda text: labels.append(text) or MagicMock()

        def button(text=None, **kwargs):
            buttons.append((text, kwargs))
            return MagicMock()

        fake_ui.button.side_effect = button
        canvas, source = Mock(), Mock()
        controller = ChatViewController(canvas, source)
        with patch('frontend.components.chat_view.ui', fake_ui):
            controller._render_assistant_card(message)
        return labels, buttons, canvas, source

    def test_legacy_content_is_kept_without_optional_sections(self):
        labels, _, _, _ = self.render_message({'intent': 'concept', 'content': '첫 설명입니다.\n\n이어지는 설명입니다.'})
        self.assertEqual(labels.count('첫 설명입니다.'), 1)
        self.assertEqual(labels.count('이어지는 설명입니다.'), 1)
        self.assertNotIn('실적 흐름', labels)
        self.assertNotIn('최근 주요 소식', labels)

    def test_explicit_sections_show_conclusion_first_without_legacy_duplication(self):
        labels, _, _, _ = self.render_message({
            'intent': 'analyze', 'content': '저장 호환용 전체 문자열입니다.',
            'answerSections': [
                {'role': 'news', 'title': '최근 주요 소식', 'text': '관련 보도를 확인했습니다.'},
                {'role': 'financials', 'title': '실적 흐름', 'text': '매출은 20% 증가했습니다.'},
                {'role': 'conclusion', 'text': '외형과 수익성이 개선됐습니다.'},
            ],
        })
        self.assertLess(labels.index('외형과 수익성이 개선됐습니다.'), labels.index('최근 주요 소식'))
        self.assertLess(labels.index('최근 주요 소식'), labels.index('실적 흐름'))
        self.assertNotIn('저장 호환용 전체 문자열입니다.', labels)
        self.assertEqual(labels.count('매출은 20% 증가했습니다.'), 1)

    def test_repeated_section_body_is_not_rendered_twice(self):
        labels, _, _, _ = self.render_message({
            'content': '이익률이 개선됐습니다.', 'intent': 'analyze',
            'answerSections': [
                {'role': 'conclusion', 'text': '이익률이 개선됐습니다.'},
                {'role': 'financials', 'text': '이익률이 개선됐습니다.'},
            ],
        })
        self.assertEqual(labels.count('이익률이 개선됐습니다.'), 1)
        self.assertNotIn('실적 흐름', labels)

    def test_malformed_contract_falls_back_to_complete_legacy_answer(self):
        for invalid in ([], 'invalid', [{'role': 'news', 'text': ''}],
                        [{'role': 'conclusion', 'text': '일부만 표시되면 안 됩니다.'}, {'role': 'unknown', 'text': '누락 위험'}]):
            with self.subTest(contract=invalid):
                labels, _, _, _ = self.render_message({'intent': 'concept', 'content': '완전한 기존 답변', 'answerSections': invalid})
                self.assertEqual(labels.count('완전한 기존 답변'), 1)
                self.assertNotIn('일부만 표시되면 안 됩니다.', labels)

    def test_structured_financial_details_suppress_duplicate_inline_kpis(self):
        message = {
            'intent': 'analyze', 'content': '기존 전체 본문',
            'companies': [{'id': 'a', 'name': 'A'}],
            'financialSummary': {'latestPeriod': '2025', 'latestRevenueFormatted': '120억 원'},
            'answerSections': [{'role': 'financials', 'text': '매출 120억 원으로 20% 늘었습니다.'}],
        }
        labels, _, _, _ = self.render_message(message)
        self.assertIn('매출 120억 원으로 20% 늘었습니다.', labels)
        self.assertFalse(any(label.startswith('최근 결산 실적') for label in labels))
        labels, _, _, _ = self.render_message({key: value for key, value in message.items() if key != 'answerSections'})
        self.assertIn('최근 결산 실적 (2025)', labels)

    def test_sections_keep_canvas_sources_and_followup_actions(self):
        message = {
            'intent': 'analyze', 'resultId': 'result-a', 'canvasAvailable': True,
            'preferredCanvasTab': 'financials', 'content': '저장된 본문',
            'answerSections': [{'role': 'conclusion', 'text': '확인한 핵심 설명'}],
            'sources': [{'sourceId': 'source-a', 'shortLabel': 'A 재무 자료'}],
            'suggestions': [{'text': '이익률의 의미를 설명해줘'}],
        }
        labels, buttons, canvas, source = self.render_message(message)
        names = [button[0] for button in buttons]
        self.assertIn('확인한 핵심 설명', labels)
        self.assertIn('상세 캔버스 열기', names)
        self.assertIn('A 재무 자료', names)
        self.assertIn('이익률의 의미를 설명해줘', names)
        next(item[1]['on_click'] for item in buttons if item[0] == '상세 캔버스 열기')(None)
        canvas.assert_called_once_with(message, 'financials')
        next(item[1]['on_click'] for item in buttons if item[0] == 'A 재무 자료')(None)
        source.assert_called_once_with(message['sources'][0])


class ChatAutoscrollTests(IsolatedAsyncioTestCase):
    def controller(self):
        controller = ChatViewController(Mock(), Mock())
        controller.stream_box = MagicMock(id=42)
        controller.render_stream = Mock()
        controller.render_context_bar = Mock()
        return controller

    async def test_new_turn_scrolls_only_chat_at_send_and_completion(self):
        controller = self.controller()
        response = {'conversationId': 'a', 'context': {}, 'message': {'role': 'assistant', 'content': '새 답변'}, 'result': None}
        with patch('frontend.components.chat_view.process_chat_message', AsyncMock(return_value=response)):
            await controller.send_prompt('새 질문')
        calls = controller.stream_box.client.run_javascript.call_args_list
        self.assertEqual(len(calls), 2)
        for call in calls:
            script = call.args[0]
            self.assertIn('getHtmlElement(42)', script)
            self.assertIn('stream.scrollTop = stream.scrollHeight', script)
            self.assertNotIn('scrollIntoView', script)
            self.assertNotIn('window.scroll', script)

    async def test_generic_rerender_does_not_move_past_messages(self):
        controller = self.controller()
        controller.render_stream = ChatViewController.render_stream.__get__(controller)
        controller.messages = [{'role': 'assistant', 'content': '과거 답변'}]
        controller._render_assistant_card = Mock()
        with patch('frontend.components.chat_view.ui', MagicMock()):
            controller.render_stream()
        controller.stream_box.client.run_javascript.assert_not_called()

    async def test_old_response_after_reset_does_not_request_scroll(self):
        controller = self.controller()
        started, finish = asyncio.Event(), asyncio.Event()

        async def pending(**kwargs):
            started.set()
            await finish.wait()
            return {'conversationId': 'old', 'context': {}, 'message': {'role': 'assistant', 'content': 'old'}, 'result': None}

        with patch('frontend.components.chat_view.process_chat_message', pending):
            task = asyncio.create_task(controller.send_prompt('이전 질문'))
            await started.wait()
            controller.reset_chat()
            finish.set()
            await task
        self.assertEqual(controller.stream_box.client.run_javascript.call_count, 1)
        self.assertEqual(controller.messages, [])
