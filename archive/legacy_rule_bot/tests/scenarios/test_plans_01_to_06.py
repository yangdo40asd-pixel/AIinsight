"""Regression and contract tests for Priority Plans 01 to 06 (계획01 ~ 계획06)."""
from __future__ import annotations

import asyncio
import json
import os
import unittest
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import backend.adapters.dart_basis as dart_basis
from backend.adapters.market_client import (
    _build_live_snapshot,
    _parse_financial_sheet,
    is_relevant_company_news,
)
from backend.llm.answer_validation import validate_generated_answer
from backend.llm.groq_engine import build_evidence_prompt, generate_groq_response, httpx
from backend.services.chat.answer_policy import summarize_previous_answer
from backend.services.chat.answer_presentation import build_answer_sections, build_comparison_table_view
from backend.services.chat.context_resolver import resolve_context
from backend.services.finance.financial_service import _build_dynamic_comparison, calculate_financial_summary
from backend.services.chat.orchestrator import (
    build_suggestions,
    process_chat_message,
    summarize_news_articles,
    synthesize_dynamic_financial_answer,
    verify_and_refine_answer,
)
from frontend.components.chat_view import ChatViewController


class Plan01IntentNewsAndEngineTests(unittest.TestCase):
    """계획01: 의도분류(evaluate), 뉴스 수집(pageSize=25·약칭·클러스터), 답변 생성 엔진 정상화."""

    def test_p01_01_evaluate_intent_priority_over_news_and_risk_keywords(self):
        ctx = {"themeId": "semiconductor", "companyIds": ["sk-hynix"], "intent": "compare"}
        r1 = resolve_context("SK하이닉스 최근 핵심 뉴스와 투자 매력도 평가해줘", ctx)
        self.assertEqual(r1["intent"], "evaluate")
        self.assertEqual(r1["targetCompanyIds"], ["sk-hynix"])

        r2 = resolve_context("삼성전자 종합 투자 매력도와 리스크 평가해줘", ctx)
        self.assertEqual(r2["intent"], "evaluate")
        self.assertEqual(r2["targetCompanyIds"], ["samsung-elec"])

        # Contextual follow-up without naming company
        r3 = resolve_context("최근 뉴스와 투자 매력도 평가해줘", {"themeId": "semiconductor", "companyIds": ["sk-hynix"], "intent": "analyze"})
        self.assertEqual(r3["intent"], "evaluate")

    def test_p01_02_company_news_alias_and_cluster_fallback(self):
        self.assertTrue(is_relevant_company_news("하이닉스 HBM4 양산 준비 박차", "차세대 메모리 공급", "SK하이닉스"))
        self.assertTrue(is_relevant_company_news("LG엔솔 북미 ESS 수주 확대", "배터리 공급 계약", "LG에너지솔루션"))
        self.assertTrue(is_relevant_company_news("현대일렉트릭 북미 변압기 수주 호조", "초고압 변압기", "HD현대일렉트릭"))
        self.assertTrue(is_relevant_company_news("LS일렉트릭 데이터센터 배전반 공급", "전력기기 수주", "LS ELECTRIC"))
        # Different company must still be rejected
        self.assertFalse(is_relevant_company_news("SK하이닉스 HBM4 양산", "메모리 호조", "삼성전자"))

        # Cluster items traversal + clean stock-feed fallback
        news_clusters = [
            {
                "items": [
                    {"title": "반도체 업황 반등 기대감", "body": "메모리 수출 증가세", "datetime": "202611080900", "officeName": "한경", "officeId": "015", "articleId": "0001"},
                    {"title": "하이닉스 HBM3E 공급 확대", "body": "AI 수요 강세", "datetime": "202611081000", "officeName": "매경", "officeId": "009", "articleId": "0002"},
                ]
            }
        ]
        snap = _build_live_snapshot(
            company_id="sk-hynix",
            ticker="000660",
            basic_data={"stockName": "SK하이닉스", "closePrice": "195,000"},
            integration_data={},
            annual_data=None,
            quarter_data=None,
            news_data=news_clusters,
            chart_data=None,
            price_list_data=None,
        )
        self.assertGreaterEqual(len(snap["news"]), 2)
        self.assertEqual(snap["news"][0]["title"], "하이닉스 HBM3E 공급 확대")

    def test_p01_03_groq_finish_reason_length_falls_back_to_next_model(self):
        async def run():
            evidence = {
                "companies": [{"id": "samsung-elec", "name": "삼성전자", "ticker": "005930"}],
                "financials": [],
                "liveQuotes": {},
                "news": [],
            }
            truncated_resp = httpx.Response(
                200,
                json={"choices": [{"finish_reason": "length", "message": {"content": "잘린 답변..."}}]},
            )
            valid_resp = httpx.Response(
                200,
                json={"choices": [{"finish_reason": "stop", "message": {"content": "삼성전자의 핵심 현황을 안내합니다."}}]},
            )
            client = AsyncMock()
            client.post = AsyncMock(side_effect=[truncated_resp, valid_resp])
            ctx_mgr = AsyncMock()
            ctx_mgr.__aenter__.return_value = client
            ctx_mgr.__aexit__.return_value = False
            with patch.dict(os.environ, {"GROQ_API_KEY": "test-key", "GROQ_MODEL": "openai/gpt-oss-20b"}), \
                 patch("backend.llm.groq_engine.HAS_HTTPX", True), \
                 patch.object(httpx, "AsyncClient", return_value=ctx_mgr):
                out = await generate_groq_response("삼성전자 알려줘", "analyze", False, evidence)
            self.assertIsNotNone(out)
            self.assertEqual(out["mode"], "groq")
            self.assertEqual(out["model"], "llama-3.3-70b-versatile")
            self.assertEqual(client.post.call_count, 2)

        asyncio.run(run())

    def test_p01_04_causal_prompt_omitted_when_user_did_not_ask_why(self):
        evidence = {
            "companies": [{"id": "sk-hynix", "name": "SK하이닉스", "ticker": "000660"}],
            "financials": [
                {"period": "2024", "periodType": "annual", "basis": "CFS", "revenue": 66.19, "operatingProfit": 23.47, "operatingMargin": 35.5, "revenue100M": 661900, "operatingProfit100M": 234700, "revenueFormatted": "66.19조 원", "operatingProfitFormatted": "23.47조 원"},
            ],
            "financialSummary": calculate_financial_summary([
                {"period": "2024", "periodType": "annual", "basis": "CFS", "revenue": 66.19, "operatingProfit": 23.47, "operatingMargin": 35.5, "revenue100M": 661900, "operatingProfit100M": 234700, "revenueFormatted": "66.19조 원", "operatingProfitFormatted": "23.47조 원"},
            ]),
        }
        prompt_eval = build_evidence_prompt("SK하이닉스 지금 투자 매력도 종합 평가해줘", "evaluate", False, evidence)
        self.assertNotIn("해당 기간에 연결할 수 있는 사업상 원인이 확인되지 않았습니다", prompt_eval)

        prompt_why = build_evidence_prompt("SK하이닉스 영업이익이 왜 늘었어?", "analyze", False, evidence)
        self.assertIn("해당 기간에 연결할 수 있는 사업상 원인이 확인되지 않았습니다", prompt_why)


class Plan02SingleStockAnalyzeAndPerTests(unittest.TestCase):
    """계획02: 단일종목 주가·실적 통합 분석 및 PER N/A 3단계 분기·KPI 카드 대칭화."""

    def test_p02_01_and_02_per_three_stage_branching_and_controlling_net_loss(self):
        annual_data = {
            "financeInfo": {
                "trTitleList": [{"key": "c1", "title": "2024.12.", "isConsensus": "N"}, {"key": "c2", "title": "2025.12.", "isConsensus": "N"}],
                "rowList": [
                    {"title": "매출액", "columns": {"c1": {"value": "256,196"}, "c2": {"value": "236,718"}}},
                    {"title": "영업이익", "columns": {"c1": {"value": "5,754"}, "c2": {"value": "13,461"}}},
                    {"title": "당기순이익", "columns": {"c1": {"value": "3,386"}, "c2": {"value": "832"}}},
                    {"title": "지배주주순이익", "columns": {"c1": {"value": "-12,421"}, "c2": {"value": "-12,864"}}},
                    {"title": "영업이익률", "columns": {"c1": {"value": "2.25"}, "c2": {"value": "5.69"}}},
                    {"title": "ROE", "columns": {"c1": {"value": "-6.0"}, "c2": {"value": "-6.19"}}},
                    {"title": "부채비율", "columns": {"c1": {"value": "118.0"}, "c2": {"value": "126.96"}}},
                ],
            }
        }
        # Case 1: Deficit EPS / Controlling Net Loss (LG에너지솔루션 유형)
        snap_deficit = _build_live_snapshot(
            company_id="lg-energy-solution",
            ticker="373220",
            basic_data={"stockName": "LG에너지솔루션", "closePrice": "399,500", "compareToPreviousClosePrice": "-10,000", "fluctuationsRatio": "-2.44"},
            integration_data={
                "totalInfos": [
                    {"code": "marketValue", "value": "93조 4,830억"},
                    {"code": "per", "value": "N/A"},
                    {"code": "pbr", "value": "4.68배"},
                    {"code": "eps", "value": "-5,503원"},
                    {"code": "bps", "value": "85,358원"},
                    {"code": "cnsPer", "value": "117.16배"},
                    {"code": "foreignRate", "value": "4.82%"},
                ]
            },
            annual_data=annual_data,
            quarter_data=None,
            news_data=[],
            chart_data=None,
            price_list_data=None,
        )
        self.assertEqual(snap_deficit["perDisplay"], "미산출(적자)")
        self.assertIn("영업이익은 흑자", snap_deficit["perWarning"])
        self.assertIn("지배주주순손실", snap_deficit["perWarning"])
        self.assertIn("추정 PER 117.16배", snap_deficit["perWarning"])

        # Case 2: Missing PER but positive EPS and currentPrice -> calculated PER
        snap_calc = _build_live_snapshot(
            company_id="sample-pos",
            ticker="005930",
            basic_data={"stockName": "샘플기업", "closePrice": "50,000"},
            integration_data={
                "totalInfos": [
                    {"code": "per", "value": "-"},
                    {"code": "eps", "value": "5,000원"},
                    {"code": "pbr", "value": "1.2배"},
                ]
            },
            annual_data=None,
            quarter_data=None,
            news_data=[],
            chart_data=None,
            price_list_data=None,
        )
        self.assertIn("10.0배(산출)", snap_calc["perDisplay"])

    def test_p02_03_single_stock_price_and_earnings_query_returns_full_analysis(self):
        fin_rows = [
            {
                "period": "2024.12",
                "periodType": "annual",
                "basis": "CFS",
                "unit": "조 원",
                "revenue": 25.62,
                "operatingProfit": 0.58,
                "revenue100M": 256196,
                "operatingProfit100M": 5754,
                "controllingNetIncome100M": -12421,
                "revenueFormatted": "25.62조 원",
                "operatingProfitFormatted": "5,754억 원",
                "controllingNetIncomeFormatted": "-1.24조 원",
                "operatingMargin": 2.25,
            },
            {
                "period": "2025.12",
                "periodType": "annual",
                "basis": "CFS",
                "unit": "조 원",
                "revenue": 23.67,
                "operatingProfit": 1.35,
                "revenue100M": 236718,
                "operatingProfit100M": 13461,
                "controllingNetIncome100M": -12864,
                "revenueFormatted": "23.67조 원",
                "operatingProfitFormatted": "1.35조 원",
                "controllingNetIncomeFormatted": "-1.29조 원",
                "operatingMargin": 5.69,
            },
        ]
        evidence = {
            "companies": [{"id": "lg-energy-solution", "name": "LG에너지솔루션", "ticker": "373220", "roleTag": "배터리 셀"}],
            "financials": fin_rows,
            "annualFinancials": fin_rows,
            "financialSummary": calculate_financial_summary(fin_rows),
            "liveQuotes": {
                "lg-energy-solution": {
                    "ticker": "373220",
                    "companyId": "lg-energy-solution",
                    "companyName": "LG에너지솔루션",
                    "currentPrice": "399,500",
                    "changePrice": "-10,000",
                    "changeRate": "-2.44%",
                    "quoteAvailable": True,
                    "marketCap": "93조 4,830억",
                    "per": "N/A",
                    "perDisplay": "미산출(적자)",
                    "pbr": "4.68배",
                    "eps": "-5,503원",
                    "bps": "85,358원",
                    "roe": "-6.19%",
                    "debtRatio": "126.96%",
                    "foreignRate": "4.82%",
                    "fetchedAt": "2026.11.08 15:30",
                    "perWarning": "최근 결산 영업이익은 흑자(1.35조 원)이나, 지배주주순손실(-1.29조 원) 및 ROE(-6.19%) 적자로 인해 확정 PER은 산출되지 않습니다(미산출).",
                }
            },
            "news": [{"date": "2026.11.08", "title": "LG에너지솔루션 북미 ESS 수주", "summary": "ESS 공급 확대", "publisher": "한경"}],
            "sources": [],
        }
        ans = synthesize_dynamic_financial_answer("LG에너지솔루션 현재 주가와 실적 분석해줘", "analyze", False, evidence)
        self.assertIn("399,500원", ans)
        self.assertIn("실적 흐름:", ans)
        self.assertIn("23.67조 원", ans)
        self.assertIn("1.35조 원", ans)
        self.assertIn("지배주주순이익 -1.29조 원", ans)
        self.assertIn("미산출(적자)", ans)
        self.assertIn("최근 소식:", ans)


class Plan03EvaluateSectionsAndKpiTests(unittest.TestCase):
    """계획03: 투자 매력도 평가 '변화의 배경' 빈 상자 제거 및 지표 해석·3열 KPI 카드 정비."""

    def test_p03_01_empty_cause_boilerplate_section_is_removed(self):
        raw_text = (
            "삼성SDI는 배터리 셀 및 소재 사업을 영위하는 핵심 상장사입니다.\n\n"
            "실적 흐름:\n2024년 대비 2025년 매출과 영업이익 변동을 점검해야 합니다.\n\n"
            "밸류에이션:\n현재가 265,000원, PBR 1.15배, ROE 5.2%, 부채비율 82.1%입니다.\n\n"
            "사업상 원인:\n해당 기간의 사업상 원인은 확인되지 않았습니다."
        )
        sections = build_answer_sections(raw_text, "evaluate")
        titles = [s["title"] for s in sections]
        self.assertNotIn("변화의 배경", titles)
        self.assertIn("실적 흐름", titles)
        self.assertIn("지표 해석", titles)

    def test_p03_02_and_03_evaluate_renders_multi_metric_valuation_and_kpi_cards(self):
        fin_rows = [
            {"period": "2024", "periodType": "annual", "basis": "CFS", "revenue": 66.19, "operatingProfit": 23.47, "operatingMargin": 35.5, "revenue100M": 661900, "operatingProfit100M": 234700, "revenueFormatted": "66.19조 원", "operatingProfitFormatted": "23.47조 원"},
            {"period": "2025", "periodType": "annual", "basis": "CFS", "revenue": 97.15, "operatingProfit": 47.21, "operatingMargin": 48.6, "revenue100M": 971500, "operatingProfit100M": 472100, "revenueFormatted": "97.15조 원", "operatingProfitFormatted": "47.21조 원"},
        ]
        fs = calculate_financial_summary(fin_rows)
        quote = {
            "ticker": "000660",
            "companyId": "sk-hynix",
            "companyName": "SK하이닉스",
            "currentPrice": "195,000",
            "changePrice": "+5,000",
            "changeRate": "+2.63%",
            "quoteAvailable": True,
            "marketCap": "141조 9,604억",
            "per": "16.65배",
            "perDisplay": "16.65배",
            "pbr": "5.97배",
            "roe": "42.59%",
            "debtRatio": "46.88%",
            "foreignRate": "54.12%",
            "fetchedAt": "2026.11.08 15:30",
        }
        evidence = {
            "companies": [{"id": "sk-hynix", "name": "SK하이닉스", "ticker": "000660", "roleTag": "AI 메모리"}],
            "financials": fin_rows,
            "financialSummary": fs,
            "liveQuotes": {"sk-hynix": quote},
            "news": [{"date": "2026.11.08", "title": "SK하이닉스 HBM3E 출하 호조", "summary": "AI 서버향 공급 확대", "publisher": "매경"}],
        }
        eval_text = synthesize_dynamic_financial_answer("SK하이닉스 지금 투자 매력도 종합 평가해줘", "evaluate", False, evidence)
        sections = build_answer_sections(eval_text, "evaluate")
        titles = [s["title"] for s in sections]
        self.assertNotIn("변화의 배경", titles)
        self.assertIn("실적 흐름", titles)
        self.assertIn("지표 해석", titles)
        self.assertIn("함께 볼 점", titles)

        # Verify UI renders 3-column KPI cards with symmetric revenue YoY and op-profit YoY even when sections have numbers
        chat_labels = []
        fake_ui = MagicMock()
        fake_ui.label.side_effect = lambda text: chat_labels.append(str(text)) or MagicMock()
        ctrl = ChatViewController(Mock(), Mock())
        with patch("frontend.components.chat_view.ui", fake_ui):
            ctrl._render_assistant_card({
                "intent": "evaluate",
                "content": eval_text,
                "answerSections": sections,
                "companies": evidence["companies"],
                "financialSummary": fs,
                "liveQuotes": evidence["liveQuotes"],
            })
        self.assertTrue(any("조회된 투자 지표" in lbl for lbl in chat_labels))
        self.assertTrue(any("매출 97.15조 원 (+46.8%)" in lbl for lbl in chat_labels), chat_labels)


class Plan04PeerComparisonTableAndBasisTests(unittest.TestCase):
    """계획04: 기업비교 3열 표 UI 및 회계기준 비교 차단 해체."""

    def test_p04_01_dart_two_account_match_for_real_ticker_without_net_income(self):
        # Rainbow Robotics (277810) reports 매출액 and 영업이익(손실) in fnlttSinglAcnt without 당기순이익
        dart_data = {
            "status": "000",
            "list": [
                {
                    "rcept_no": "20260319000123",
                    "reprt_code": "11011",
                    "bsns_year": "2025",
                    "corp_code": "01409666",
                    "stock_code": "277810",
                    "fs_div": "CFS",
                    "fs_nm": "연결재무제표",
                    "sj_div": "CIS",
                    "account_nm": "매출액",
                    "thstrm_dt": "2025.01.01 ~ 2025.12.31",
                    "thstrm_amount": "19300000000",
                    "frmtrm_dt": "2024.01.01 ~ 2024.12.31",
                    "frmtrm_amount": "15200000000",
                    "bfefrmtrm_dt": "2023.01.01 ~ 2023.12.31",
                    "bfefrmtrm_amount": "13500000000",
                    "currency": "KRW",
                },
                {
                    "rcept_no": "20260319000123",
                    "reprt_code": "11011",
                    "bsns_year": "2025",
                    "corp_code": "01409666",
                    "stock_code": "277810",
                    "fs_div": "CFS",
                    "fs_nm": "연결재무제표",
                    "sj_div": "CIS",
                    "account_nm": "영업이익(손실)",
                    "thstrm_dt": "2025.01.01 ~ 2025.12.31",
                    "thstrm_amount": "-3900000000",
                    "frmtrm_dt": "2024.01.01 ~ 2024.12.31",
                    "frmtrm_amount": "-2400000000",
                    "bfefrmtrm_dt": "2023.01.01 ~ 2023.12.31",
                    "bfefrmtrm_amount": "-1900000000",
                    "currency": "KRW",
                },
            ],
        }
        rows = [
            {
                "period": "2025.12",
                "periodType": "annual",
                "currency": "KRW",
                "basis": "UNKNOWN",
                "companyId": "rainbow-robotics",
                "ticker": "277810",
                "isConsensus": False,
                "kind": "actual",
                "revenue100M": 193.0,
                "operatingProfit100M": -39.0,
                "netIncome100M": None,
                "amountPrecision100M": {"revenue": "1", "operatingProfit": "1", "netIncome": None},
                "basisEvidence": {"status": "unknown", "companyId": "rainbow-robotics", "ticker": "277810"},
            }
        ]
        res = dart_basis.apply_dart_basis(rows, dart_data, "277810", "rainbow-robotics", "01409666", "src-dart-277810")
        self.assertEqual(res["financials"][0]["basis"], "CFS")

    def test_p04_02_to_04_live_comparison_never_refuses_and_removes_developer_text(self):
        b1 = {
            "company": {"id": "doosan-robotics", "name": "두산로보틱스", "ticker": "454910", "themeId": "robotics"},
            "financials": [
                {"period": "2025.12", "periodType": "annual", "basis": "CFS", "currency": "KRW", "revenue": 468.0, "operatingProfit": -412.0, "revenue100M": 468.0, "operatingProfit100M": -412.0, "revenueFormatted": "468억 원", "operatingProfitFormatted": "-412억 원", "operatingMargin": -88.0, "unit": "억 원"},
            ],
            "liveSnapshot": {
                "currentPrice": "62,000", "changeRate": "+1.2%", "quoteAvailable": True,
                "marketCap": "4조 188억", "foreignRate": "3.1%", "per": "N/A", "perDisplay": "미산출(적자)",
                "pbr": "9.1배", "roe": "-9.5%", "fetchedAt": "2026.11.08 15:00",
            },
            "sources": [{"sourceId": "s1"}],
            "isLive": True,
        }
        b2 = {
            "company": {"id": "rainbow-robotics", "name": "레인보우로보틱스", "ticker": "277810", "themeId": "robotics"},
            "financials": [
                {"period": "2025.12", "periodType": "annual", "basis": "UNKNOWN", "currency": "KRW", "revenue": 193.0, "operatingProfit": -39.0, "revenue100M": 193.0, "operatingProfit100M": -39.0, "revenueFormatted": "193억 원", "operatingProfitFormatted": "-39억 원", "operatingMargin": -20.2, "unit": "억 원"},
            ],
            "liveSnapshot": {
                "currentPrice": "148,000", "changeRate": "+2.1%", "quoteAvailable": True,
                "marketCap": "2조 8,700억", "foreignRate": "5.4%", "per": "N/A", "perDisplay": "미산출(적자)",
                "pbr": "12.4배", "roe": "-3.2%", "fetchedAt": "2026.11.08 15:00",
            },
            "sources": [{"sourceId": "s2"}],
            "isLive": True,
        }
        comp = _build_dynamic_comparison(
            b1, b2,
            calculate_financial_summary(b1["financials"]),
            calculate_financial_summary(b2["financials"]),
            "로봇 · 스마트팩토리",
            request_message="두산로보틱스와 레인보우로보틱스 비교해줘",
        )
        self.assertTrue(comp["comparable"])
        self.assertNotIn("직접 비교를 보류합니다", comp["summary"])
        self.assertIn("실적 흐름:", comp["summary"])
        self.assertIn("밸류에이션:", comp["summary"])

        metric_names = [m["metricName"] for m in comp["metrics"]]
        self.assertFalse(any("각 비교 기간 명시" in name for name in metric_names), metric_names)

        tview = build_comparison_table_view(
            comp,
            message="두산로보틱스와 레인보우로보틱스 비교해줘",
            live_quotes={"doosan-robotics": b1["liveSnapshot"], "rainbow-robotics": b2["liveSnapshot"]},
            companies=[b1["company"], b2["company"]],
        )
        row_names = [r["metricName"] for r in tview["rows"]]
        self.assertIn("현재 주가 (등락률)", row_names)
        self.assertIn("시가총액", row_names)
        self.assertIn("외국인 지분율", row_names)
        self.assertIn("PER", row_names)
        self.assertIn("PBR", row_names)
        self.assertIn("ROE", row_names)


class Plan05ThemeExploreUiAndConcisenessTests(unittest.TestCase):
    """계획05: 테마 탐색 본문 간결화, 기업 카드 중복 제거, 캔버스 버튼 숨김, 출처 배지 정비."""

    def test_p05_01_to_04_explore_body_cards_canvas_button_and_badges(self):
        from backend.adapters.catalog import THEMES, COMPANIES_LIST
        theme = next(t for t in THEMES if t["id"] == "secondary-battery")
        comps = [dict(c) for c in COMPANIES_LIST if c.get("themeId") == "secondary-battery" and not c.get("isVirtual")][:4]
        evidence = {
            "intent": "explore",
            "theme": theme,
            "companies": comps,
            "previousCompanies": [],
            "isFollowUpExplore": False,
            "candidateExhausted": False,
            "liveQuotes": {
                c["id"]: {
                    "ticker": c["ticker"],
                    "companyName": c["name"],
                    "currentPrice": "250,000",
                    "changeRate": "+1.5%",
                    "quoteAvailable": True,
                    "marketCap": "18조 원",
                }
                for c in comps
            },
            "sources": [
                {"sourceId": f"s-{c['id']}", "companyName": c["name"], "shortLabel": f"{c['name']} · 재무/시세 (2026.11.08)", "date": "2026.11.08"}
                for c in comps
            ],
        }
        ans = synthesize_dynamic_financial_answer("2차전지 테마 대표 상장주 알려줘", "explore", False, evidence)
        self.assertIn("배터리 셀 제조사", ans)
        self.assertIn("배터리 소재사", ans)
        self.assertNotIn("테마 편입 근거:", ans)
        self.assertNotIn("카드 선택 안내", ans)
        self.assertNotIn("아래 2x2 카드에서", ans)
        self.assertNotIn("아래 카드에서", ans)
        # Verify LLM output containing '대표 상장주' or '카드 선택 안내\n아래 2x2 카드에서 원하는 기업을 선택해 주세요.' is stripped
        raw_llm = (
            "대표 상장주\n"
            "전력 인프라 테마에서 대표 상장주는 HD현대일렉트릭, LS ELECTRIC, 효성중공업, 제룡전기입니다.\n\n"
            "카드 선택 안내\n"
            "아래 2x2 카드에서 원하는 기업을 선택해 주세요."
        )
        refined_explore = verify_and_refine_answer(raw_llm, "전력 인프라 테마 대표 상장주 알려줘", "explore", evidence)
        self.assertNotIn("대표 상장주\n", refined_explore)
        self.assertNotIn("카드 선택 안내", refined_explore)
        self.assertNotIn("아래 2x2 카드에서 원하는 기업을 선택해 주세요", refined_explore)
        # Validate generated explore text passes answer_validation
        self.assertEqual(validate_generated_answer(ans, evidence), [])

        chat_labels = []
        chat_buttons = []
        fake_ui = MagicMock()
        fake_ui.label.side_effect = lambda text: chat_labels.append(str(text)) or MagicMock()
        fake_ui.button.side_effect = lambda *args, **kwargs: (chat_buttons.append(str(args[0])) if args else None) or MagicMock()
        ctrl = ChatViewController(Mock(), Mock())
        with patch("frontend.components.chat_view.ui", fake_ui):
            ctrl._render_assistant_card({
                "intent": "explore",
                "resultId": "res-explore-1",
                "canvasAvailable": True,
                "content": ans,
                "companies": comps,
                "liveQuotes": evidence["liveQuotes"],
                "sources": evidence["sources"],
                "suggestions": build_suggestions("explore", evidence),
            })
        self.assertNotIn("상세 캔버스 열기", chat_buttons)
        self.assertIn("네이버 증권 조회 자료", chat_labels)
        self.assertFalse(any("실시간 시세" in label for label in chat_labels), chat_labels)
        self.assertFalse(any("테마 편입 근거:" in lbl for lbl in chat_labels), chat_labels)
        self.assertTrue(any("재무/시세" in btn for btn in chat_buttons), chat_buttons)

        # Verify new landing hero renders Recommendation Set A (4 core questions)
        landing_labels = []
        with patch("frontend.components.chat_view.ui", fake_ui):
            fake_ui.label.side_effect = lambda text: landing_labels.append(str(text)) or MagicMock()
            ctrl._render_landing_hero()
        self.assertIn("주식 정보, 궁금한 것부터 물어보세요", landing_labels)
        self.assertIn("요즘 주목받는 AI 반도체 대표주 알려줘", landing_labels)
        self.assertIn("HD현대일렉트릭 요즘 투자 매력도 어때?", landing_labels)
        self.assertIn("삼성전자와 SK하이닉스 실적을 비교해줘", landing_labels)
        self.assertIn("주식할 때 보는 PER·PBR이 뭐야?", landing_labels)


class Plan06FollowUpExploreUnlistedBlockAndSummaryTests(unittest.TestCase):
    """계획06: 후속 추가 탐색 이력 보존, 비상장사('한화에너지' 등) 차단, 3줄 요약 및 추천 질문 문맥 정비."""

    def test_p06_01_explored_company_ids_preserved_across_single_company_analysis(self):
        # Step 1: Initial 2차전지 theme exploration -> 4 companies
        r1 = resolve_context("2차전지 테마 대표 상장주 알려줘", {})
        self.assertEqual(r1["intent"], "explore")
        initial_4 = r1["targetCompanyIds"]
        self.assertEqual(len(initial_4), 4)

        # Step 2: Single-stock drilldown into LG에너지솔루션
        r2 = resolve_context("LG에너지솔루션 현재 주가와 실적 분석해줘", r1["nextContext"])
        self.assertEqual(r2["intent"], "analyze")
        self.assertEqual(r2["targetCompanyIds"], ["lg-energy-solution"])
        for cid in initial_4:
            self.assertIn(cid, r2["nextContext"]["exploredCompanyIds"])

        # Step 3: "이거말고 더 없어?" -> must return 5th & 6th candidates (엘앤에프, 에코프로), NOT initial 4
        r3 = resolve_context("이거말고 더 없어?", r2["nextContext"])
        self.assertEqual(r3["intent"], "explore")
        self.assertTrue(r3["isFollowUpExplore"])
        for cid in r3["targetCompanyIds"]:
            self.assertNotIn(cid, initial_4)

        # Step 4: "그것들 말고 다른 기업은?" -> must return 7th & 8th candidates (SK이노베이션, 롯데에너지머티리얼즈)
        r4 = resolve_context("그것들 말고 다른 기업은?", r3["nextContext"])
        self.assertEqual(r4["intent"], "explore")
        self.assertTrue(r4["isFollowUpExplore"])
        for cid in r4["targetCompanyIds"]:
            self.assertNotIn(cid, initial_4)
            self.assertNotIn(cid, r3["targetCompanyIds"])

    def test_p06_02_unlisted_company_names_are_rejected_by_validator(self):
        evidence = {
            "intent": "explore",
            "companies": [
                {"id": "l-and-f", "name": "엘앤에프"},
                {"id": "ecopro", "name": "에코프로"},
            ],
            "previousCompanies": [
                {"id": "samsung-sdi", "name": "삼성SDI"},
            ],
        }
        hallucinated = "엘앤에프, 에코프로와 함께 비상장사인 한화에너지, SK온도 관련 기업입니다."
        findings = validate_generated_answer(hallucinated, evidence)
        self.assertIn("unverified_explore_company:한화에너지", findings)
        self.assertIn("unverified_explore_company:SK온", findings)

    def test_p06_03_and_04_three_line_summary_and_peer_aware_suggestions(self):
        fin_rows = [
            {"period": "2024", "periodType": "annual", "basis": "CFS", "revenue": 66.19, "operatingProfit": 23.47, "operatingMargin": 35.5, "revenue100M": 661900, "operatingProfit100M": 234700, "revenueFormatted": "66.19조 원", "operatingProfitFormatted": "23.47조 원"},
            {"period": "2025", "periodType": "annual", "basis": "CFS", "revenue": 97.15, "operatingProfit": 47.21, "operatingMargin": 48.6, "revenue100M": 971500, "operatingProfit100M": 472100, "revenueFormatted": "97.15조 원", "operatingProfitFormatted": "47.21조 원"},
        ]
        evidence = {
            "theme": {"id": "semiconductor", "name": "AI · 반도체"},
            "companies": [{"id": "sk-hynix", "name": "SK하이닉스", "ticker": "000660"}],
            "financials": fin_rows,
            "financialSummary": calculate_financial_summary(fin_rows),
            "liveQuotes": {
                "sk-hynix": {
                    "ticker": "000660",
                    "companyName": "SK하이닉스",
                    "currentPrice": "195,000",
                    "changeRate": "+2.63%",
                    "quoteAvailable": True,
                    "marketCap": "141조 9,604억",
                    "foreignRate": "54.12%",
                    "per": "16.65배",
                    "perDisplay": "16.65배",
                    "pbr": "5.97배",
                    "roe": "42.59%",
                    "debtRatio": "46.88%",
                }
            },
            "news": [{"date": "2026.11.08", "title": "SK하이닉스 HBM3E 공급 확대", "summary": "AI 서버 수요 강세"}],
        }
        summary_text = summarize_previous_answer("SK하이닉스 핵심 내용 세 줄로 요약해줘", evidence)
        lines = [line.strip() for line in summary_text.splitlines() if line.strip()]
        self.assertEqual(len(lines), 3)
        self.assertIn("[시세 · 밸류에이션]", lines[0])
        self.assertIn("[핵심 실적 추이]", lines[1])
        self.assertIn("[최근 이슈 · 점검점]", lines[2])

        for intent in ("analyze", "evaluate", "summary"):
            sugs = build_suggestions(intent, evidence)
            sug_texts = " | ".join(s["text"] for s in sugs)
            self.assertNotIn("두산로보틱스", sug_texts)
            self.assertNotIn("동종 업계 경쟁사", sug_texts)
            self.assertIn("삼성전자", sug_texts)


class Plan07NewsSummarizationAndValidationTests(unittest.TestCase):
    """계획07: 최근 주요 소식 뉴스 요약 브리핑 생성, 중복 기사 통합, 말줄임표(...) 스니펫 날것 노출 및 검증기 오탐 해소."""

    def test_p07_01_and_02_duplicate_wire_news_clustered_into_complete_briefing_without_ellipsis(self):
        leeno_news = [
            {
                "date": "2026.11.08",
                "publisher": "파이낸셜뉴스",
                "title": "상장사 10곳 중 3곳 '연중 최저가'",
                "summary": "지난주 증시 상장사 10곳 중 3곳이 장중 연중 최저가를 기록했다. 코스피가 장중 5000선 아래로 밀린 6일에는 720개 상장사의 주가가 올해 들어 가장 낮은 수준까지 떨어졌다. 8일 한국거래소에 따르면 지난 2~6일 코스피·코스닥 상장사 2659곳...",
                "companyName": "리노공업",
            },
            {
                "date": "2026.11.08",
                "publisher": "데일리안",
                "title": "지금이 바닥일까…코스피 급락에 상장사 3곳 중 1곳 ‘연중 최저가’",
                "summary": "코스피가 장중 5000선 밑으로 떨어진 11월 첫째 주, 국내 증시 상장사 중 3분의 1이 올해 가장 낮은 주가를 기록했다. 8일 한국거래소에 따르면 지난주(2~6일) 국내 증시 상장사 2659곳(코스피 911곳·코스닥 1748곳) 중 올해 최저가를 장중...",
                "companyName": "리노공업",
            },
            {
                "date": "2026.11.08",
                "publisher": "조세일보",
                "title": "상장사 3곳 중 1곳 연중 '최저'...외국인 삼전·닉스 투매에 지분율 '뚝...",
                "summary": "국내 증시가 급격한 조정 국면에 접어들면서 개별 종목은 물론 상장지수펀드(ETF)까지 동반 충격을 받고 있다. 외국인의 반도체 매도세까지 더해져 투자심리도 빠르게 위축되는 모습이다. 8일 한국거래소에 따르면 지난 2~6일 국내 증시...",
                "companyName": "리노공업",
            },
        ]
        summary_briefing = summarize_news_articles(leeno_news, "리노공업")
        self.assertIn("2026.11.08", summary_briefing)
        self.assertIn("파이낸셜뉴스·데일리안 등 주요 보도에 따르면", summary_briefing)
        self.assertIn("기록했습니다.", summary_briefing)
        self.assertNotIn("...", summary_briefing)
        self.assertNotIn("…", summary_briefing)
        self.assertNotIn("• [", summary_briefing)
        self.assertEqual(summary_briefing.count("연중 최저가"), 1)

        # Verify evaluate & analyze responses use the clean briefing and pass answer validation
        fin_rows = [
            {"period": "2024.12", "periodType": "annual", "basis": "CFS", "unit": "억 원", "revenue": 2782.0, "operatingProfit": 1242.0, "operatingMargin": 44.65, "revenue100M": 2782.0, "operatingProfit100M": 1242.0, "revenueFormatted": "2,782억 원", "operatingProfitFormatted": "1,242억 원"},
            {"period": "2025.12", "periodType": "annual", "basis": "CFS", "unit": "억 원", "revenue": 3725.0, "operatingProfit": 1770.0, "operatingMargin": 47.51, "revenue100M": 3725.0, "operatingProfit100M": 1770.0, "revenueFormatted": "3,725억 원", "operatingProfitFormatted": "1,770억 원", "controllingNetIncomeFormatted": "1,520억 원"},
        ]
        evidence = {
            "companies": [{"id": "leeno-industrial", "name": "리노공업", "ticker": "058470", "roleTag": "반도체 검사용 소켓·핀"}],
            "financials": fin_rows,
            "annualFinancials": fin_rows,
            "financialSummary": calculate_financial_summary(fin_rows),
            "liveQuotes": {
                "leeno-industrial": {
                    "ticker": "058470",
                    "companyName": "리노공업",
                    "fetchedAt": "2026.11.09 07:33",
                    "currentPrice": "48,000",
                    "changePrice": "-2,300",
                    "changeRate": "-4.57%",
                    "quoteAvailable": True,
                    "marketCap": "3조 6,582억",
                    "foreignRate": "26.21%",
                    "per": "19.47배",
                    "perDisplay": "19.47배",
                    "pbr": "4.69배",
                    "roe": "22.45%",
                    "debtRatio": "8.3%",
                }
            },
            "news": leeno_news,
        }
        eval_ans = synthesize_dynamic_financial_answer("리노공업 종합 투자 매력도 평가해줘", "evaluate", False, evidence)
        self.assertNotIn("• [2026.11.08", eval_ans)
        self.assertNotIn("2659곳...", eval_ans)
        self.assertEqual(validate_generated_answer(eval_ans, evidence), [])

        # Also verify raw LLM bullet dump under 최근 소식 is refined into a clean summary
        raw_llm_eval = (
            "리노공업은 수익성이 개선되었습니다.\n\n"
            "최근 소식:\n"
            "• [2026.11.08 · 파이낸셜뉴스] 상장사 10곳 중 3곳 '연중 최저가': 지난주 증시 상장사 2659곳...\n"
            "• [2026.11.08 · 데일리안] 코스피 급락에 연중 최저가...\n"
        )
        refined = verify_and_refine_answer(raw_llm_eval, "리노공업 평가해줘", "evaluate", evidence)
        self.assertNotIn("• [2026.11.08", refined)
        self.assertNotIn("2659곳...", refined)
        self.assertIn("파이낸셜뉴스·데일리안 등 주요 보도에 따르면", refined)

    def test_company_news_keeps_the_company_event_and_drops_a_quoted_name_drop(self):
        news = [
            {
                "date": "2026.11.10",
                "publisher": "노컷뉴스",
                "title": "2026 C팁 스타트업 데모데이",
                "summary": (
                    "삼성전자가 10일 서울 서초구 삼성전자 서울R&D캠퍼스에서 '2026 C팁 스타트업 데모데이'를 개최했다. "
                    "삼성전자가 육성한 스타트업의 기술과 성과를 공유하고, 투자 유치와 사업 협력 기회를 제공하기 위해 마련된 행사다."
                ),
            },
            {
                "date": "2026.11.10",
                "publisher": "연합뉴스",
                "title": "디지털자산 정책 콘퍼런스 디콘 개최",
                "summary": (
                    "김형년 두나무 부회장은 10일 \"우리나라 대표 주식인 삼성전자와 하이닉스가 "
                    "해외 거래소에서 거래된다는 것 자체가 굉장히 가슴 아프다\"라고..."
                ),
            },
        ]
        briefing = summarize_news_articles(news, "삼성전자")
        self.assertIn("데모데이", briefing)
        self.assertIn("개최했습니다", briefing)
        self.assertNotIn("가슴 아프다", briefing)
        self.assertNotIn("관련 소식이 보도되었습니다", briefing)
        self.assertNotIn("디콘", briefing)


if __name__ == "__main__":
    unittest.main()
