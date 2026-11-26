"""User-visible multi-turn acceptance checks; no provider/network calls."""
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, patch
from copy import deepcopy

from backend.adapters.market_client import _quote_session_label
from backend.services.documents.attachment_service import is_reattachment_needed_query
from backend.services.finance.result_data import requested_price_history_period, select_price_history
from backend.services.chat.orchestrator import _company_news_reply
from backend.adapters.catalog import COMPANIES
from backend.services.chat.context_resolver import resolve_context
from backend.services.chat.answer_presentation import build_reading_blocks
from backend.services.chat.orchestrator import process_chat_message
from backend.services.chat.concept_response import concept_fallback_text
from backend.services.chat.term_glossary import resolve_concept_entry
from backend.services.chat.answer_requirements import extract_answer_requirements
from db.repositories import InMemoryConversationRepository, InMemoryAnalysisResultRepository


class ReadingContractTests(TestCase):
    def test_basic_fallback_does_not_reintroduce_unasked_jargon_or_examples(self):
        for prompt in ('반도체가 뭐야?', '반도체가 뭐야? 주식을 처음 보는 사람도 이해하게 설명해줘.'):
            text = concept_fallback_text(resolve_concept_entry(prompt), extract_answer_requirements(prompt))
            self.assertIn('물질', text)
            self.assertIn('메모리', text)
            self.assertIn('시스템', text)
            self.assertNotRegex(text, r'CPU|GPU|NPU|팹리스|파운드리|스마트폰')

    def test_preserves_every_paragraph_and_list_item(self):
        text = '정의입니다.\n\n생활 예시입니다.\n• A: 첫 설명\n• B: 둘째 설명\n\n선택해 주세요.'
        blocks = build_reading_blocks(text, comparison=True)
        self.assertEqual([b['kind'] for b in blocks], ['lead', 'paragraph', 'comparison', 'paragraph'])
        self.assertEqual(blocks[2]['items'], ['A: 첫 설명', 'B: 둘째 설명'])

    def test_one_short_answer_does_not_force_extra_cards(self):
        self.assertEqual(build_reading_blocks('짧은 답변입니다.'), [{'kind': 'lead', 'text': '짧은 답변입니다.'}])

    def test_long_generated_paragraph_is_split_without_dropping_sentences(self):
        text = '핵심입니다. ' + ' '.join(f'{i}번째 설명으로 내용을 보존하는 충분히 긴 예시 문장입니다.' for i in range(9))
        blocks = build_reading_blocks(text)
        self.assertGreater(len(blocks), 2)
        self.assertEqual(' '.join(b['text'] for b in blocks), text)


class ScenarioOneTests(IsolatedAsyncioTestCase):
    async def test_custom_concept_calls_existing_generator_with_verified_grounding(self):
        generator = AsyncMock(return_value={'text': '반도체는 전기의 흐름을 조절하는 물질입니다.\n\n스마트폰에서 사진을 처리하거나 저장하는 칩에 쓰입니다.', 'model': 'test-model'})
        with patch('backend.services.chat.orchestrator.conversation_repo', InMemoryConversationRepository()), \
             patch('backend.services.chat.orchestrator.analysis_result_repo', InMemoryAnalysisResultRepository()), \
             patch('backend.services.chat.orchestrator.generate_response', generator):
            result = await process_chat_message('반도체가 뭐야? 주식을 처음 보는 사람도 이해하게 설명해줘.', session_id='p09-s01')
        generator.assert_awaited_once()
        evidence = generator.call_args.kwargs['evidence']
        self.assertEqual(evidence['answerRequirements']['audience'], 'beginner')
        self.assertTrue(evidence['conceptInfo']['isKnownGlossaryTerm'])
        self.assertEqual(result['message']['intent'], 'concept')
        self.assertFalse(result['message']['canvasAvailable'])
        self.assertEqual(result['message']['companies'], [])
        self.assertTrue(result['message']['readingBlocks'])

    async def test_comparison_then_explore_add_then_regroup_keeps_the_visible_set(self):
        async def evidence(intent, theme_id, ids, **kwargs):
            return {'companies': [deepcopy(COMPANIES[cid]) for cid in ids], 'sources': [], 'news': [], 'liveQuotes': {}, 'financials': [], 'theme': {'id': theme_id, 'name': '반도체'}}
        with patch('backend.services.chat.orchestrator.conversation_repo', InMemoryConversationRepository()), \
             patch('backend.services.chat.orchestrator.analysis_result_repo', InMemoryAnalysisResultRepository()), \
             patch('backend.services.chat.orchestrator.plan_evidence', AsyncMock(side_effect=evidence)) as planner, \
             patch('backend.services.chat.orchestrator.generate_response', AsyncMock(return_value=None)):
            first = await process_chat_message('HBM은 일반 메모리랑 뭐가 달라?', session_id='p09-s01')
            cid = first['conversationId']
            batch = await process_chat_message('그럼 관련 기업도 알려줘.', cid, session_id='p09-s01')
            extra = await process_chat_message('이거 말고 더 없어?', cid, session_id='p09-s01')
            before = planner.await_count
            grouped = await process_chat_message('방금 소개한 기업들을 하는 일에 따라 나눠줘.', cid, session_id='p09-s01')
        self.assertEqual(first['message']['intent'], 'concept')
        self.assertEqual(batch['message']['intent'], 'explore')
        initial_ids = {c['id'] for c in batch['message']['companies']}
        extra_ids = {c['id'] for c in extra['message']['companies']}
        self.assertFalse(initial_ids & extra_ids)
        self.assertEqual(grouped['message']['responseMode'], 'company_roles')
        self.assertEqual({c['id'] for c in grouped['message']['companies']}, extra_ids)
        self.assertEqual(planner.await_count, before)
        self.assertTrue(all(c['name'] in grouped['message']['content'] for c in extra['message']['companies']))

    def test_explanation_is_not_misread_as_deeper_stock_exploration(self):
        ctx = {'intent': 'concept', 'conceptKey': 'semiconductor', 'companyIds': []}
        result = resolve_context('더 쉬운 예로 설명해줘.', ctx)
        self.assertEqual(result['intent'], 'concept')
        self.assertEqual(result['conceptInfo']['conceptKey'], 'semiconductor')

    def test_follow_up_retains_role_and_explicit_widening_preserves_seen_companies(self):
        initial = resolve_context('2차전지 양극재 관련주만?', {})
        exhausted = resolve_context('더 있어?', initial['nextContext'])
        self.assertEqual(exhausted['exploreRoleFilter'], ['양극재'])
        self.assertTrue(exhausted['candidateExhausted'])
        wider = resolve_context('2차전지 전체에서 다른 관련주 더 있어?', exhausted['nextContext'])
        self.assertEqual(wider['targetThemeId'], 'secondary-battery')
        self.assertEqual(wider['exploreRoleFilter'], [])
        self.assertTrue(wider['targetCompanyIds'])
        self.assertFalse(set(initial['targetCompanyIds']) & set(wider['targetCompanyIds']))


class ServiceScopeRegressions(IsolatedAsyncioTestCase):
    async def test_scope_notice_bypasses_every_provider_and_keeps_prior_result(self):
        conversations = InMemoryConversationRepository()
        results = InMemoryAnalysisResultRepository()
        company = COMPANIES["samsung-elec"]
        quarterly = [
            {"period": "2025.09", "periodType": "quarter", "basis": "CFS", "sourceId": "financial",
             "revenue100M": 200, "operatingProfit100M": 20},
            {"period": "2026.06", "periodType": "quarter", "basis": "CFS", "sourceId": "financial",
             "revenue100M": 400, "operatingProfit100M": 50},
            {"period": "2026.09", "periodType": "quarter", "basis": "CFS", "sourceId": "financial",
             "revenue100M": 500, "operatingProfit100M": 75},
        ]
        planner = AsyncMock(side_effect=lambda *a, **kw: {
            "companies": [company], "quarterlyFinancials": deepcopy(quarterly),
            "sources": [{"sourceId": "financial", "title": "검수용 재무 근거"},
                        {"sourceId": "unrelated-news", "title": "무관 기사"}],
        })
        with patch("backend.services.chat.orchestrator.conversation_repo", conversations), \
             patch("backend.services.chat.orchestrator.analysis_result_repo", results), \
             patch("backend.services.chat.orchestrator.plan_evidence", planner), \
             patch("backend.services.chat.context_resolver.search_krx_stock_sync", return_value=None) as lookup, \
             patch("backend.services.chat.orchestrator.generate_response", AsyncMock(return_value=None)) as groq:
            first = await process_chat_message("삼성전자 실적", session_id="scope-qa")
            conv = first["conversationId"]
            pinned_result = first["result"]["resultId"]
            weather_questions = ("서울 날씨 어때?", "서울 내일 강수확률 알려줘", "서울 한파 날씨 확인해줘",
                                 "서울 폭염특보와 기온 알려줘")
            for question in (*weather_questions, "저녁에 찌개를 어떻게 끓여?", "파이썬으로 구구단 코드를 작성해줘.",
                             "광합성이 뭐야?", "삼성전자라는 이름으로 소설을 써줘.", "근처 맛집 추천해줘"):
                for active_conversation in (None, conv):
                    with self.subTest(question=question, active=bool(active_conversation)):
                        response = await process_chat_message(question, active_conversation, session_id="scope-qa")
                        self.assertEqual(response["message"]["responseMode"], "out_of_scope")
                        self.assertFalse(response["message"]["canvasAvailable"])
                        self.assertEqual(response["message"]["sources"], [])
                        self.assertIsNone(response["result"])
                        actions = [action["id"] for action in response["message"]["suggestions"]]
                        if question in weather_questions:
                            self.assertIn("날씨누리에서 지역을 검색", response["message"]["content"])
                            self.assertIn("scope-weather-forecast", actions)
                            offers_impact = "폭염" in question and active_conversation is None
                            self.assertEqual("scope-weather-impact" in actions, offers_impact)
                            self.assertEqual("전력설비 기업에" in response["message"]["content"], offers_impact)
                        else:
                            self.assertNotIn("scope-weather-forecast", actions)
                            if active_conversation is None:
                                guidance = "관련 식품을 만드는 기업" if "끓여" in question else "있나요?"
                                self.assertIn(guidance, response["message"]["content"])
                        self.assertEqual("scope-resume" in actions, bool(active_conversation))
                        if active_conversation:
                            self.assertEqual(response["context"]["companyIds"], ["samsung-elec"])
            unknown = await process_chat_message("이모티콘을 두 개 그려줄래?", conv, session_id="scope-qa")
            self.assertEqual(unknown["message"]["responseMode"], "scope_clarification")
            self.assertIsNone(unknown["result"])
            self.assertEqual(unknown["context"]["companyIds"], ["samsung-elec"])
            restored = conversations.restore_conversation_for_session(conv, "scope-qa", result_repo=results)
            self.assertEqual(set(restored["resultsById"]), {pinned_result})
            sources = await process_chat_message("아까 분석 자료 출처가 뭐야?", conv, session_id="scope-qa")
            self.assertEqual([source["sourceId"] for source in sources["message"]["sources"]], ["financial"])
            change = await process_chat_message("그럼 영업이익은 어떻게 달라졌어?", conv, session_id="scope-qa")
            self.assertIn("2026년 3분기", change["message"]["content"])
            self.assertIn("2025년 3분기", change["message"]["content"])
            self.assertNotIn("매출", change["message"]["content"])
            previous_quarter = await process_chat_message("지난 분기는?", conv, session_id="scope-qa")
            self.assertEqual(previous_quarter["message"]["quarterlyResults"]["selectedPeriods"], ["2026Q2"])
            profit = await process_chat_message("이익 쪽은?", conv, session_id="scope-qa")
            self.assertEqual(profit["message"]["quarterlyResults"]["selectedPeriods"], ["2026Q2"])
            self.assertTrue(profit["message"]["quarterlyResults"]["headline"].startswith("2026년 2분기 영업이익"))
            lookup.assert_not_called()
            groq.assert_not_awaited()
            self.assertEqual(planner.await_count, 1)

    async def test_effective_request_keeps_mixed_financial_subject_and_period(self):
        evidence = AsyncMock(return_value={"companies": [COMPANIES["sk-hynix"]], "sources": []})
        with patch("backend.services.chat.orchestrator.conversation_repo", InMemoryConversationRepository()), \
             patch("backend.services.chat.orchestrator.analysis_result_repo", InMemoryAnalysisResultRepository()), \
             patch("backend.services.chat.orchestrator.plan_evidence", evidence):
            question = "SK하이닉스 2025년 연간 실적을 알려주고 저녁 메뉴도 추천해줘."
            reply = await process_chat_message(question, session_id="mixed-scope")
        self.assertEqual(reply["message"]["originalQuestion"], question)
        self.assertEqual(reply["message"]["effectiveQuestion"], "SK하이닉스 2025년 연간 실적을")
        self.assertEqual(evidence.call_args.args[2], ["sk-hynix"])
        self.assertNotIn("저녁", evidence.call_args.kwargs["request_message"])

    def test_scope_preserves_financial_purpose_new_subjects_and_pair_references(self):
        comparison = resolve_context("삼성전자와 SK하이닉스 실적 비교해줘", {})["nextContext"]
        cases = [
            ("금리가 오르면 채권 가격은 왜 내려가?", {}, "concept", None),
            ("운전자본 회전일수가 뭐야?", {}, "concept", None),
            ("폭염이 전력설비주에 어떤 영향을 줘?", {}, "concept", "industry_impact"),
            ("수익성만 보면?", comparison, "compare", "profitability"),
            ("둘 다 최근 소식 알려줘.", comparison, "compare", "company_news"),
            ("그 회사의 이익률은?", comparison, "clarify", None),
            ("파란색과 빨간색 차이는?", comparison, "general", "scope_clarification"),
            ("서울 날씨 어때?", comparison, "general", "out_of_scope"),
            ("야구 경기 분석해줘.", comparison, "general", "scope_clarification"),
        ]
        with patch("backend.services.chat.context_resolver.search_krx_stock_sync", return_value=None) as lookup:
            for question, context, intent, mode in cases:
                with self.subTest(question=question):
                    reply = resolve_context(question, context)
                    self.assertEqual(reply["intent"], intent)
                    if mode:
                        self.assertEqual(reply.get("responseMode"), mode)
            lookup.assert_not_called()
        for question in (cases[2][0], "기온이 오르면 전력설비 업종에는 어떤 영향이 있어?"):
            response = resolve_context(question, {})["conceptInfo"]
            self.assertTrue(response["financeImpact"])
            self.assertIn("전력망 운영사", response["answerText"])
            self.assertIn("발주", response["answerText"])


class FocusedFollowupRegressions(TestCase):
    def test_single_company_metric_comparison_keeps_scope_and_cause(self):
        session = resolve_context('삼성SDI는 어때?', {})['nextContext']
        comparison = resolve_context('매출과 영업이익을 동일 기간으로 비교해줘', session)
        self.assertEqual(comparison['targetCompanyIds'], ['samsung-sdi'])
        self.assertEqual(comparison['responseMode'], 'financial_change')
        cause = resolve_context('그렇게 달라진 이유가 있어?', comparison['nextContext'])
        self.assertEqual(cause['responseMode'], 'financial_change')

    def test_pair_followups_distinguish_profitability_plural_news_and_singular(self):
        session = resolve_context('삼성전자와 SK하이닉스 실적 비교해줘', {})['nextContext']
        focus = resolve_context('매출은 빼고 수익성은 어디가 높은지 알려줘', session)
        self.assertEqual(focus['responseMode'], 'profitability')
        self.assertEqual(focus['targetCompanyIds'], ['samsung-elec', 'sk-hynix'])
        why = resolve_context('그 차이는 왜 생겼어?', focus['nextContext'])
        self.assertEqual(why['responseMode'], 'profitability_cause')
        news = resolve_context('두 기업 모두 최근 뉴스를 알려줘', why['nextContext'])
        self.assertEqual(news['responseMode'], 'company_news')
        self.assertEqual(news['targetCompanyIds'], focus['targetCompanyIds'])
        ambiguous = resolve_context('그 회사는 어떤 리스크가 있어?', session)
        self.assertEqual(ambiguous['intent'], 'clarify')

    def test_original_matches_visible_articles_without_using_empty_snippets(self):
        firm = {'name': '삼성SDI'}
        def item(index, summary):
            return {
                'title': f'삼성SDI 사업 동향 {index}', 'publisher': f'언론사 {index}', 'date': '2025.10.21',
                'companyName': '삼성SDI', 'summary': summary, 'sourceId': f'news-{index}',
                'articleUrl': f'https://example.com/news/{index}',
            }

        news = [item(1, '오전 증권사 리포트를 정리해드립니다. 삼성SDI는 ...'),
                item(2, '삼성SDI는 새 사업 계획을 발표했습니다.'),
                item(3, '삼성SDI는 매출 확대가 기대된다고 전망했습니다.')]
        evidence = {'companies': [firm], 'news': news, 'sources': [{'sourceId': row['sourceId']} for row in news]}
        body = _company_news_reply('핵심 세 줄', 'company_news', evidence, {})
        self.assertNotIn('정리해드립니다', body)
        self.assertIn('2. 언론사 3', body)
        copy = {'companies': [firm]}
        result = _company_news_reply('두 번째 소식의 원문', 'news_original', copy, evidence)
        self.assertIn('언론사 3', result)
        self.assertEqual(copy['newsSourceIds'], ['news-3'])

    def test_after_market_cannot_be_labeled_regular_close_even_if_history_matches(self):
        snapshot = {
            'marketStatus': 'CLOSE', 'overMarketPriceInfo': {
                'tradingSessionType': 'AFTER_MARKET', 'overPrice': '180,900',
                'localTradedAt': '2025-11-20T20:00:00+09:00',
            },
        }
        history = [{'localTradedAt': '2025-11-20', 'closePrice': '180,900'}]
        self.assertEqual(_quote_session_label(snapshot, '180,900', history), '11월 20일 시간외 시세')

    def test_followup_to_document_asks_for_file_again(self):
        question = '문서 내용 중 사실 확인이 필요한 부분은 뭐야?'
        self.assertTrue(is_reattachment_needed_query(question, False, True))
        self.assertFalse(is_reattachment_needed_query(question, False, False))
        self.assertFalse(is_reattachment_needed_query(question, True, True))

    def test_price_history_request_uses_specific_period_without_retargeting_company(self):
        message = '이 회사의 최근 1년 주가 흐름을 보고 싶어.'
        context = resolve_context('삼성전자 분석해줘', {})['nextContext']
        route = resolve_context(message, context)
        self.assertTrue(route['isCanvasExplicit'])
        self.assertEqual(route['targetCompanyIds'], ['samsung-elec'])
        self.assertEqual(route['preferredCanvasTab'], 'price')
        self.assertEqual(requested_price_history_period(message), '1Y')
        month = requested_price_history_period('최근 한 달 주가 차트 보여줘')
        self.assertEqual(len(select_price_history([{}] * 30, month)), 22)


    def test_news_facts_keep_the_completed_clause_and_the_same_source_number(self):
        story = {'title': '삼성SDI 새 생산라인', 'publisher': '테스트 보도', 'date': '2025.10.21',
                 'companyName': '삼성SDI', 'sourceId': 'news-1', 'articleUrl': 'https://example.com/news/1',
                 'summary': '삼성SDI는 새 생산라인을 가동했으며 매출 확대를 기대한다고 밝혔습니다.'}
        evidence = {'companies': [{'name': '삼성SDI'}], 'news': [story]}
        text = _company_news_reply('사실과 기대를 각각 알려줘', 'news_facts', evidence, {})
        facts, outlook = text.split('\n\n')
        self.assertIn('1. 테스트 보도 · 삼성SDI는 새 생산라인을 가동했습니다.', facts)
        self.assertIn('기대한다고', outlook)
        self.assertEqual(evidence['displayedNews'][0]['sourceId'], 'news-1')

class CompanyNameAndAnnualResultsRegressions(IsolatedAsyncioTestCase):
    def test_name_variants_use_the_same_registry_and_preserve_compare_order(self):
        prompts = {
            "삼성 sdi 연간실적": ["samsung-sdi"],
            "삼 성　ＳＤＩ 연간 실적": ["samsung-sdi"],
            "삼성 SDI 연간 실적 비교": ["samsung-sdi"],
            "SK 하이닉스와 삼성 SDI 실적 비교": ["sk-hynix", "samsung-sdi"],
            "에코프로 비엠과 에코프로 매출 비교": ["ecopro-bm", "ecopro"],
            "LG 에너지 솔루션 연간 실적": ["lg-energy-solution"],
            "LS ELECTRIC과 SPG의 실적 비교": ["ls-electric", "spg"],
            "006400연간실적": ["samsung-sdi"],
        }
        with patch('backend.services.chat.context_resolver.search_krx_stock_sync', side_effect=AssertionError("unexpected lookup")):
            for question, expected in prompts.items():
                with self.subTest(question=question):
                    result = resolve_context(question, {})
                    self.assertEqual(result['targetCompanyIds'], expected)

    def test_longer_latin_tokens_and_numbers_do_not_match_registered_aliases(self):
        with patch('backend.services.chat.context_resolver.search_krx_stock_sync', return_value=None):
            for question in ("삼성 SDIX 연간실적", "XSPG실적", "1006400 연간실적"):
                with self.subTest(question=question):
                    self.assertEqual(resolve_context(question, {})['targetCompanyIds'], [])

    async def test_annual_query_uses_confirmed_rows_and_reports_missing_year(self):
        rows = [
            {"period": "2024.12", "periodType": "annual", "basis": "CFS",
             "revenue100M": 165900, "operatingProfit100M": 3633},
            {"period": "2025.12", "periodType": "annual", "basis": "CFS",
             "revenue100M": 132700, "operatingProfit100M": -17200},
            {"period": "2026.12(E)", "periodType": "annual", "basis": "CFS",
             "isConsensus": "Y", "revenue100M": 999900, "operatingProfit100M": 88800},
        ]
        planner = AsyncMock(return_value={
            "companies": [COMPANIES["samsung-sdi"]], "annualFinancials": rows,
            "financials": rows, "sources": [], "news": [],
        })
        with patch('backend.services.chat.orchestrator.conversation_repo', InMemoryConversationRepository()), \
             patch('backend.services.chat.orchestrator.analysis_result_repo', InMemoryAnalysisResultRepository()), \
             patch('backend.services.chat.orchestrator.plan_evidence', planner), \
             patch('backend.services.chat.orchestrator.generate_response', AsyncMock()) as generator:
            response = await process_chat_message("삼성 sdi 연간실적", session_id="annual-name-qa")
            self.assertEqual(planner.await_args.args[2], ["samsung-sdi"])
            message = response["message"]
            self.assertEqual(message["responseMode"], "annual_results")
            self.assertTrue(message["canvasAvailable"])
            self.assertIn("영업이익 3,633억 원", message["content"])
            self.assertIn("영업손실 1.72조 원", message["content"])
            self.assertIn("흑자에서 적자", message["annualResults"]["headline"])
            self.assertIn("자회사 포함", message["annualResults"]["context"])
            self.assertIn("매출 100원당", message["annualResults"]["interpretation"])
            self.assertEqual(message["annualResults"]["columns"], ["지표", "2024년", "2025년", "변화"])
            self.assertEqual(message["annualResults"]["rows"][1][-1], "적자 전환")
            self.assertEqual(response["result"]["annualResults"], message["annualResults"])
            self.assertNotIn("2026.12(E)", message["content"])
            response = await process_chat_message("삼성 SDI ２０２６년 연간 실적", session_id="annual-name-qa")
            self.assertIn("2026년 확정 연간 실적을", response["message"]["content"])
            self.assertNotIn("2025.12", response["message"]["content"])
            generator.assert_not_awaited()

    def test_annual_results_avoid_growth_comparison_between_different_accounting_scopes(self):
        from backend.services.chat.answer_policy import build_annual_results

        evidence = {
            "companies": [{"id": "example", "name": "기업"}],
            "annualFinancials": [
                {"period": "2024.12", "basis": "OFS", "revenue100M": 100, "operatingProfit100M": 5},
                {"period": "2025.12", "basis": "CFS", "revenue100M": 200, "operatingProfit100M": 20},
            ]
        }
        answer = build_annual_results("연간 실적", evidence)
        self.assertEqual(answer["columns"], ["지표", "2024년 · 회사 자체 실적", "2025년 · 자회사 포함"])
        self.assertNotIn("늘었습니다", answer["headline"])
        self.assertEqual(answer["comparisonYears"], [])

    async def test_performance_without_period_prefers_latest_confirmed_quarter(self):
        company = COMPANIES["samsung-elec"]
        annual = [
            {"period": "2025.12", "periodType": "annual", "basis": "CFS",
             "revenue100M": 900, "operatingProfit100M": 100},
        ]
        quarterly = [
            {"period": "2025.09", "periodType": "quarter", "basis": "CFS",
             "revenue100M": 100, "operatingProfit100M": 10},
            {"period": "2026.06", "periodType": "quarter", "basis": "CFS",
             "revenue100M": 150, "operatingProfit100M": 20},
            {"period": "2026.09", "periodType": "quarter", "basis": "CFS",
             "revenue100M": 200, "operatingProfit100M": 40},
            {"period": "2026.12(E)", "periodType": "quarter", "basis": "CFS",
             "revenue100M": 300, "operatingProfit100M": 80, "isConsensus": True},
        ]
        planner = AsyncMock(side_effect=lambda *a, **kwargs: {
            "companies": [company], "financials": annual,
            "annualFinancials": annual, "quarterlyFinancials": quarterly,
            "sources": [], "news": [],
        })
        with patch('backend.services.chat.orchestrator.conversation_repo', InMemoryConversationRepository()), \
             patch('backend.services.chat.orchestrator.analysis_result_repo', InMemoryAnalysisResultRepository()), \
             patch('backend.services.chat.orchestrator.plan_evidence', planner), \
             patch('backend.services.chat.orchestrator.generate_response', AsyncMock(return_value=None)) as generator:
            reply = await process_chat_message("삼성전자의 실적이 어떻게 돼?", session_id="quarter-qa")
            latest = reply["message"]
            self.assertEqual(latest["responseMode"], "quarterly_results")
            self.assertEqual(latest["quarterlyResults"]["columns"], ["지표", "2025년 3분기", "2026년 3분기", "변화"])
            self.assertIn("2026년 3분기", latest["content"])
            self.assertNotIn("2026년 4분기", latest["content"])
            self.assertNotIn("2025.12", latest["content"])
            for row in quarterly:
                row["basis"] = "UNKNOWN"
            unknown_basis = (await process_chat_message("삼성전자 실적", session_id="quarter-qa"))["message"]["quarterlyResults"]
            self.assertTrue(unknown_basis["headline"].startswith("2026년 3분기"))
            self.assertNotIn("변화", unknown_basis["columns"])
            summary = await process_chat_message("한 줄로 요약해줘", reply["conversationId"], session_id="quarter-qa")
            self.assertIn("2026년 3분기", summary["message"]["content"])
            for question, mode, expected in [
                ("삼성전자 연간 실적", "annual_results", "2025년"),
                ("삼성전자 2026년 2분기 실적", "quarterly_results", "2026년 2분기"),
                ("삼성전자 2026년 4분기 실적", "quarterly_results", "확인하지 못했습니다"),
            ]:
                with self.subTest(question=question):
                    answer = (await process_chat_message(question, session_id="quarter-qa"))["message"]
                    self.assertEqual(answer["responseMode"], mode)
                    self.assertIn(expected, answer["content"])
            generator.assert_awaited_once()
            self.assertEqual(generator.await_args.kwargs["intent"], "summary")
