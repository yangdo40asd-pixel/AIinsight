"""P02 explicit sections and evidence-preserving summary selection."""
import unittest

from backend.services.chat.answer_presentation import build_answer_sections
from backend.services.chat.answer_policy import explain_profit_change, summarize_previous_answer
from backend.services.finance.financial_service import calculate_financial_summary


class AnswerPresentationTests(unittest.TestCase):
    def test_explicit_sections_keep_conclusion_financial_meaning_and_news(self):
        text = '매출 성장과 수익성 개선이 함께 나타났습니다.\n\n실적 흐름: 매출에서 이익으로 남는 비중이 높아졌습니다.\n\n최근 소식: 신규 제품 발표를 보도했습니다.'
        sections = build_answer_sections(text, 'analyze')
        self.assertEqual([s['role'] for s in sections], ['conclusion', 'financials', 'news'])
        self.assertIn('남는 비중', sections[1]['text'])

    def test_unknown_plain_record_is_not_dropped(self):
        text = '기업 설명입니다.\n\n별도 제목\n참고할 사실입니다.'
        sections = build_answer_sections(text, 'analyze')
        self.assertEqual(len(sections), 1)
        self.assertEqual(sections[0]['text'], text)

    def test_calculated_explanation_has_known_roles_without_guessing(self):
        sections = build_answer_sections('영업흑자로 전환했습니다.\n\n매출에서 남는 비중이 높아졌습니다.',
                                         'analyze', 'calculated_financial_change')
        self.assertEqual([s['role'] for s in sections], ['conclusion', 'financials'])

    def test_summary_chooses_meaning_and_news_instead_of_first_three_detail_lines(self):
        previous = '전체 결론입니다.\n과거 세부 내역입니다.\n추가 세부 내역입니다.\n수익성이 개선됐습니다.\n새 제품을 발표했습니다.'
        sections = [dict(role='conclusion', text='전체 결론입니다.'),
                    dict(role='financials', text='과거 세부 내역입니다.\n수익성이 개선됐습니다.'),
                    dict(role='news', text='새 제품을 발표했습니다.')]
        answer = summarize_previous_answer('세 줄로 요약해줘', {'previousAnswer': previous, 'previousSections': sections})
        self.assertEqual(answer.splitlines(), ['전체 결론입니다.', '수익성이 개선됐습니다.', '새 제품을 발표했습니다.'])

    def test_short_summary_does_not_invent_a_third_fact(self):
        answer = summarize_previous_answer('세 줄로 요약해줘', {'previousAnswer': '자료를 정리했습니다. 관련 소식을 살펴봤습니다.'})
        self.assertEqual(len(answer.splitlines()), 2)

    def test_summary_does_not_copy_unsupported_legacy_claim(self):
        previous = '사업 정보를 살펴봤습니다. 삼성전자는 자동화 덕분에 영업이익이 증가했습니다.'
        data = {'previousAnswer': previous, 'companies': [{'id': 'samsung-elec', 'name': '삼성전자'}]}
        answer = summarize_previous_answer('세 줄로 요약해줘', data)
        self.assertIn('사업 정보를 살펴봤습니다.', answer)
        self.assertNotIn('자동화 덕분', answer)

    def test_one_line_summary_remains_one_information_unit(self):
        answer = summarize_previous_answer('한 줄로 요약해줘', {'previousAnswer': '핵심 결론입니다. 추가 근거입니다.'})
        self.assertEqual(answer, '핵심 결론입니다.')

    def test_summary_calculated_meaning_preserves_previous_requested_interval(self):
        rows = [dict(period=str(year), periodType='annual', basis='CFS', unit='억 원',
                     revenue=revenue, revenue100M=revenue, operatingProfit=profit,
                     operatingProfit100M=profit, operatingMargin=margin)
                for year, revenue, profit, margin in [(2023, 100, 10, 10), (2024, 200, 40, 20), (2025, 200, 60, 30)]]
        data = dict(previousAnswer='수익성이 개선됐습니다.\n숫자 세부 내역입니다.',
                    previousQuestion='2023년 대비 2025년 분석해줘',
                    previousSections=[dict(role='conclusion', text='수익성이 개선됐습니다.'),
                                      dict(role='financials', text='숫자 세부 내역입니다.')],
                    companies=[dict(id='a', name='기업A')], financials=rows,
                    financialSummary=calculate_financial_summary(rows))
        answer = summarize_previous_answer('두 줄로 요약해줘', data)
        self.assertIn('10%에서 30%', answer)
        self.assertNotIn('20%에서 30%', answer)

    def test_three_unit_summary_does_not_copy_entire_interval_table(self):
        rows = [dict(period=str(year), periodType='annual', basis='CFS', unit='억 원',
                     revenue=revenue, revenue100M=revenue, operatingProfit=profit,
                     operatingProfit100M=profit, operatingMargin=margin)
                for year, revenue, profit, margin in [(2024, 100, 10, 10), (2025, 120, 18, 15)]]
        data = dict(companies=[dict(id='a', name='기업A')], financials=rows,
                    financialSummary=calculate_financial_summary(rows))
        data['previousAnswer'] = explain_profit_change(data)
        data['previousSections'] = build_answer_sections(data['previousAnswer'], 'analyze', 'calculated_financial_change')
        answer = summarize_previous_answer('세 줄로 요약해줘', data)
        self.assertEqual(len(answer.splitlines()), 3)
        self.assertIn('매출', answer.splitlines()[2])
        self.assertNotIn('영업이익률', answer.splitlines()[2])
        self.assertNotIn('→', answer)

    def test_comparison_table_view_three_columns_and_order_swap(self):
        from backend.services.chat.answer_presentation import build_comparison_table_view

        comp_ab = {
            'company1Name': '삼성전자',
            'company2Name': 'SK하이닉스',
            'summary': '비교 요약입니다.',
            'selection': {
                'fromPeriod': None,
                'toPeriod': '2024',
                'periodType': 'annual',
                'basis': 'CFS',
                'currency': 'KRW',
                'company1Row': {'period': '2024', 'unit': '조 원', 'basis': 'CFS', 'basisEvidence': {'status': 'confirmed', 'sourceId': 'src-a'}},
                'company2Row': {'period': '2024', 'unit': '조 원', 'basis': 'CFS', 'basisEvidence': {'status': 'confirmed', 'sourceId': 'src-b'}},
            },
            'metrics': [
                {'metricName': '매출액 (2024)', 'comp1Value': '삼성전자: 300.87조 원', 'comp2Value': 'SK하이닉스: 66.19조 원'},
                {'metricName': '영업이익 (2024)', 'comp1Value': '32.73조 원', 'comp2Value': '23.47조 원'},
                {'metricName': '영업이익률', 'comp1Value': '10.9%', 'comp2Value': '35.5%'},
                {'metricName': '시가총액 · 외국인 지분율', 'comp1Value': '350조 원 / 외국인 51%', 'comp2Value': '140조 원 / 외국인 54%'},
                {'metricName': 'PER / PBR / ROE', 'comp1Value': 'PER 15배 / PBR 1.2배 / ROE 8%', 'comp2Value': 'PER 10배 / PBR 2.1배 / ROE 21%'},
                {'metricName': '핵심 비교 결론', 'comp1Value': '외형 우위', 'comp2Value': '수익성 우위'},
            ],
        }
        view_fin_only = build_comparison_table_view(comp_ab, message='삼성전자와 SK하이닉스 2024년 실적 비교해줘')
        self.assertEqual(view_fin_only['columns'], ['지표', '삼성전자', 'SK하이닉스'])
        self.assertIn('선택 기간: 2024 · 연간 · 회계 기준: 연결(CFS) · 단위: 조 원', view_fin_only['scopeCaption'])
        self.assertEqual([r['metricName'] for r in view_fin_only['rows']], ['매출액 (2024)', '영업이익 (2024)', '영업이익률'])
        self.assertEqual(view_fin_only['rows'][0]['comp1Value'], '300.87조 원')
        self.assertEqual(view_fin_only['rows'][0]['comp2Value'], '66.19조 원')

        # When quote/valuation is explicitly requested, bundled quote rows are split into 1 metric per row
        view_with_quote = build_comparison_table_view(comp_ab, message='삼성전자와 SK하이닉스 실적과 PER·시가총액 비교해줘')
        self.assertEqual(
            [r['metricName'] for r in view_with_quote['rows']],
            ['매출액 (2024)', '영업이익 (2024)', '영업이익률', '시가총액', '외국인 지분율', 'PER', 'PBR', 'ROE'],
        )
        per_row = next(r for r in view_with_quote['rows'] if r['metricName'] == 'PER')
        self.assertEqual(per_row['comp1Value'], '15배')
        self.assertEqual(per_row['comp2Value'], '10배')

        # Swapping company order preserves column header and cell ownership
        comp_ba = {
            **comp_ab,
            'company1Name': 'SK하이닉스',
            'company2Name': '삼성전자',
            'metrics': [
                {'metricName': '매출액 (2024)', 'comp1Value': '66.19조 원', 'comp2Value': '300.87조 원'},
            ],
        }
        view_ba = build_comparison_table_view(comp_ba, message='SK하이닉스와 삼성전자 2024년 실적 비교해줘')
        self.assertEqual(view_ba['columns'], ['지표', 'SK하이닉스', '삼성전자'])
        self.assertEqual(view_ba['rows'][0]['comp1Value'], '66.19조 원')
        self.assertEqual(view_ba['rows'][0]['comp2Value'], '300.87조 원')


if __name__ == '__main__':
    unittest.main()

