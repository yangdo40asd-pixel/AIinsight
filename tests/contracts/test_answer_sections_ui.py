"""Explicit answer-section display contract, using a local UI recorder only."""
import asyncio
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from frontend.components.chat_view import ChatViewController


class AnswerSectionsUITests(TestCase):
    def render_message(self, message, *, is_latest=True):
        labels, buttons = [], []
        fake_ui = MagicMock()
        fake_ui.label.side_effect = lambda text: labels.append(text) or MagicMock()

        def button(text=None, **kwargs):
            buttons.append((text, kwargs))
            return MagicMock()

        fake_ui.button.side_effect = button
        canvas, source = Mock(), Mock()
        controller = ChatViewController(canvas, source)
        controller.messages = [message] if is_latest else [message, {"role": "assistant"}]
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

    def test_industry_presentation_exposes_the_source_next_to_each_company(self):
        first_source = {"sourceId": "a", "publisher": "공시 시스템", "title": "가람 정기 보고서"}
        second_source = {"sourceId": "b", "publisher": "제품 사이트", "title": "나래 제품 정보"}
        labels, buttons, _, open_source = self.render_message({
            "intent": "general",
            "responseMode": "industry_discovery",
            "content": "기존 형식으로 저장한 전체 답변입니다.",
            "industryPresentation": {
                "overview": "시설을 점검하는 제품을 판매하는 회사가 있어요.",
                "items": [
                    {"company": "가람", "text": "가람은 발전소 점검 장비를 공급해요.", "sourceIds": ["a", "a"]},
                    {"company": "나래", "text": "배관 점검 장비를 판매해요.", "sourceIds": ["b"]},
                ],
                "limitation": "나래의 직접 제조 여부는 확인되지 않았어요.",
            },
            "sources": [first_source, second_source],
            "suggestions": [{"text": "그중 국내 상장사만 보여줘"}],
        })

        self.assertEqual(labels, [
            "시설을 점검하는 제품을 판매하는 회사가 있어요.",
            "가람은 발전소 점검 장비를 공급해요.",
            "나래 · 배관 점검 장비를 판매해요.",
            "나래의 직접 제조 여부는 확인되지 않았어요.",
        ])
        self.assertEqual([label for label, _ in buttons], [
            "공시 시스템 · 가람 정기 보고서", "제품 사이트 · 나래 제품 정보", "그중 국내 상장사만 보여줘",
        ])
        buttons[1][1]["on_click"](None)
        open_source.assert_called_once_with(second_source)

    def test_saved_industry_answer_remains_readable_if_a_source_is_missing(self):
        # Without all the cited records, render the saved plain answer instead.
        labels, _, _, _ = self.render_message({
            "intent": "general",
            "responseMode": "industry_discovery",
            "content": "저장된 기업 탐색 답변입니다.",
            "industryPresentation": {
                "overview": "출처가 함께 있어야 표시할 문장입니다.",
                "items": [{"company": "가람", "text": "설비를 생산해요.", "sourceIds": ["missing"]}],
            },
        })

        self.assertEqual(labels, ["기업 탐색", "저장된 기업 탐색 답변입니다."])

    def test_listed_discovery_binds_detail_to_saved_ticker_and_excerpts_to_its_filing(self):
        submission = Mock()
        item = {"company": "가람 (123456)", "text": "정수기를 생산합니다.", "sourceIds": ["a", "b"],
                "listing": {"name": "가람", "ticker": "123456", "activity": "직접 생산"}}
        sources = [{"sourceId": key, "url": "https://example.org/filing", "publisher": "공시",
                    "title": "분기보고서", "snippet": excerpt}
                   for key, excerpt in (("a", "완제품 생산"), ("b", "생산실적표"))]
        with patch.object(ChatViewController, "send_prompt", submission):
            labels, buttons, _, open_source = self.render_message({
                "responseMode": "industry_discovery", "intent": "general", "content": "저장 본문",
                "industryPresentation": {"overview": "가람이 직접 생산합니다.", "items": [item]},
                "sources": sources,
            })
            self.assertTrue({"가람", "123456", "직접 생산", "정수기를 생산합니다."}.issubset(labels))
            actions = {label: props["on_click"] for label, props in buttons}
            actions["상세 분석"](None)
            submission.assert_called_once_with("123456 현재 주가와 실적 분석해줘")
            actions["공시 · 분기보고서"](None)
            self.assertEqual(open_source.call_args.args[0]["snippet"], "완제품 생산\n\n생산실적표")

    def test_past_industry_reply_hides_actions_that_rely_on_the_latest_topic(self):
        labels, buttons, _, _ = self.render_message({
            "responseMode": "industry_discovery",
            "content": "이전 탐색을 읽을 수 있어요.",
            "suggestions": [{"text": "다른 곳도 더 알려줘"}],
        }, is_latest=False)
        self.assertIn("이전 탐색을 읽을 수 있어요.", labels)
        self.assertNotIn("다른 곳도 더 알려줘", [label for label, _ in buttons])

    def test_comparison_table_renders_three_columns_with_equal_company_styles(self):
        styled_labels = []
        fake_ui = MagicMock()

        def label(text):
            mock_lbl = MagicMock()
            def classes(cls_str):
                styled_labels.append((text, cls_str))
                return mock_lbl
            mock_lbl.classes.side_effect = classes
            return mock_lbl

        fake_ui.label.side_effect = label
        controller = ChatViewController(Mock(), Mock())
        msg = {
            'intent': 'compare',
            'content': '삼성전자와 SK하이닉스 2024년 실적 비교해줘',
            'comparison': {
                'company1Name': '삼성전자',
                'company2Name': 'SK하이닉스',
                'selection': {
                    'fromPeriod': None, 'toPeriod': '2024', 'periodType': 'annual', 'basis': 'CFS', 'currency': 'KRW',
                    'company1Row': {'period': '2024', 'unit': '조 원', 'basis': 'CFS', 'basisEvidence': {'status': 'confirmed', 'sourceId': 's1'}},
                    'company2Row': {'period': '2024', 'unit': '조 원', 'basis': 'CFS', 'basisEvidence': {'status': 'confirmed', 'sourceId': 's2'}},
                },
                'metrics': [
                    {'metricName': '매출액 (2024)', 'comp1Value': '300.87조 원', 'comp2Value': '66.19조 원'},
                    {'metricName': '영업이익률', 'comp1Value': '10.9%', 'comp2Value': '35.5%'},
                    {'metricName': '시가총액 · 외국인 지분율', 'comp1Value': '350조 원 / 50%', 'comp2Value': '140조 원 / 54%'},
                ],
            },
        }
        with patch('frontend.components.chat_view.ui', fake_ui):
            controller._render_assistant_card(msg)

        texts = [t for t, _ in styled_labels]
        self.assertIn('지표', texts)
        self.assertIn('삼성전자', texts)
        self.assertIn('SK하이닉스', texts)
        self.assertNotIn('시가총액 · 외국인 지분율', texts)

        c1_cls = dict(styled_labels).get('300.87조 원', '')
        c2_cls = dict(styled_labels).get('66.19조 원', '')
        self.assertEqual(c1_cls, c2_cls)
        self.assertIn('text-slate-900', c2_cls)
        self.assertNotIn('text-[#008e96]', c2_cls)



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
