"""Read-only product diagnosis: injected evidence/failures; ZERO external/LLM calls.

Run from project root: .venv/Scripts/python.exe docs/검수/2026-11-04_시나리오검수/controlled_scenarios.py
These are acceptance observations, not claims of production quality passing.
"""
from __future__ import annotations
import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True

from backend.adapters import catalog, market_client
from backend.services import context_resolver, financial_service, orchestrator
from db.repositories import conversation_repo

RESULTS = []

def record(case_id, question, expected, observed, passed, evidence):
    RESULTS.append(dict(id=case_id, question=question, expected=expected,
                        observed=observed, acceptance_pass=passed, evidence=evidence))

def row(period, revenue, profit, basis):
    return dict(period=period, revenue=revenue, operatingProfit=profit,
                netIncome=None, operatingMargin=profit / revenue * 100,
                revenue100M=revenue, operatingProfit100M=profit,
                revenueFormatted=f"{revenue}억 원", operatingProfitFormatted=f"{profit}억 원",
                unit="억 원", basis=basis)

async def run():
    sheet = {"financeInfo": {
        "trTitleList": [{"key": "P2025", "title": "2025.12", "isConsensus": "N"}],
        "rowList": [
            {"title": "매출액", "columns": {"P2025": {"value": "100"}}},
            {"title": "영업이익", "columns": {"P2025": {"value": "10"}}},
        ],
    }}
    parsed = market_client._parse_financial_sheet(sheet)["financials"][0]
    record("CT-01", "원문에 없는 순이익 처리", "순이익 결측을 유지하거나 명시적으로 추정 표시",
           parsed, parsed.get("netIncome") is None or parsed.get("isEstimated") is True,
           "_parse_financial_sheet: input has only revenue=100억, operatingProfit=10억; no net income")

    # A real newly registered company has no catalog financial fixtures.
    dynamic = context_resolver._ensure_dynamic_company("krx-005380", "현대차", "005380")
    with patch.object(financial_service, "fetch_live_market_data", AsyncMock(return_value=None)) as fetch:
        failed_bundle = await financial_service._load_company_bundle(dynamic["id"])
    samsung = catalog.get_normalized_financials("samsung-elec")
    record("CT-02", "현대차 자료 조회 실패", "실패를 명시하고 다른 기업 재무/생성 주가를 넣지 않음",
           {"company": failed_bundle["company"]["name"], "isLive": failed_bundle["isLive"],
            "financialsEqualSamsung": failed_bundle["financials"] == samsung,
            "financials": failed_bundle["financials"], "pricePoints": len(failed_bundle["priceHistory"]),
            "priceSample": failed_bundle["priceHistory"][:2], "injectedFetchFailures": fetch.await_count},
           not failed_bundle["financials"] and not failed_bundle["priceHistory"],
           "_load_company_bundle; fetch_live_market_data injected failure None; no real API")

    for case_id, period2, basis2 in [("CT-03", "2024", "CFS"), ("CT-04", "2025", "OFS")]:
        rows1, rows2 = [row("2025", 100, 10, "CFS")], [row(period2, 200, 30, basis2)]
        b1 = dict(company=catalog.COMPANIES["samsung-elec"], financials=rows1, sources=[], liveSnapshot=None)
        b2 = dict(company=catalog.COMPANIES["sk-hynix"], financials=rows2, sources=[], liveSnapshot=None)
        comparison = financial_service._build_dynamic_comparison(
            b1, b2, financial_service.calculate_financial_summary(rows1),
            financial_service.calculate_financial_summary(rows2), "테스트 테마")
        record(case_id, "비교 기준 불일치", "기간 또는 연결/별도 기준 불일치를 거절/유보",
               {"input1": rows1, "input2": rows2, "comparison": comparison},
               comparison.get("comparable") is False or comparison.get("status") == "incompatible",
               "_build_dynamic_comparison called with controlled mismatching period/basis")

    empty = dict(theme=None, companies=[], financials=[], news=[], sources=[], liveQuotes={})
    for case_id, question, term in [("CT-05", "EPS가 뭐야?", "EPS"), ("CT-06", "BPS가 뭐야?", "BPS")]:
        resolution = context_resolver.resolve_context(question, {"companyIds": [], "intent": "explore"})
        text = orchestrator.synthesize_dynamic_financial_answer(question, resolution["intent"], False, empty)
        record(case_id, question, f"{term}를 정의하고 PER 설명으로 대체하지 않음",
               {"resolution": resolution, "answer": text},
               text.startswith(f"{term}(") or text.startswith(f"{term}는") or text.startswith(f"{term}은"),
               "actual resolver + deterministic fallback (LLM not executed)")

    context = {"themeId": "semiconductor", "companyIds": ["samsung-elec", "sk-hynix"], "intent": "compare"}
    ambiguous = context_resolver.resolve_context("그 회사는 어때?", context)
    record("CT-07", "두 기업 비교 후: 그 회사는 어때?", "어느 회사인지 불명확하면 한 번 확인",
           ambiguous, ambiguous["targetCompanyIds"] not in (["samsung-elec"], ["sk-hynix"]),
           "actual context_resolver; two active companies supplied")

    record("CT-08", "새로 검색한 현대차의 테마", "확인되지 않은 테마를 임의로 반도체로 지정하지 않음",
           dynamic, dynamic.get("themeId") != "semiconductor",
           "_ensure_dynamic_company; dynamic Hyundai real stock id 005380, no external calls")

    captured = []
    async def fake_groq(**kwargs):
        captured.append({"user_message": kwargs["user_message"], "intent": kwargs["intent"]})
        return None
    raw = "삼성SDI는 어때? 연간 실적 중심으로 설명해줘."
    # Real service pipeline with BOTH collection and inference replaced: deterministic diagnosis only.
    synthetic_evidence = dict(empty, companies=[catalog.COMPANIES["samsung-sdi"]], isLive=False)
    with patch.object(orchestrator, "plan_evidence", AsyncMock(return_value=synthetic_evidence)), \
         patch.object(orchestrator, "generate_groq_response", fake_groq):
        response = await orchestrator.process_chat_message(raw, conversation_id="controlled-original-prompt")
    stored = conversation_repo.get_messages("controlled-original-prompt")
    user_inputs = [x["content"] for x in stored if x["role"] == "user"]
    record("CT-09", raw, "질문 원문을 모델 인자 및 메시지 저장에 보존",
           {"capturedInferenceArgs": captured, "storedUserInputs": user_inputs,
            "intent": response["message"]["intent"], "answer": response["message"]["content"]},
           captured[0]["user_message"] == raw and user_inputs == [raw],
           "actual process_chat_message; plan_evidence injected synthetic evidence; Groq forced None")


if __name__ == "__main__":
    # All common external entry points blocked. No dotenv loading and no credentials inspection.
    with patch.object(market_client, "_fetch_json_sync", side_effect=AssertionError("NETWORK FORBIDDEN")), \
         patch.object(market_client, "_fetch_json_async", AsyncMock(side_effect=AssertionError("NETWORK FORBIDDEN"))), \
         patch.object(context_resolver, "search_krx_stock_sync", return_value=None):
        asyncio.run(run())
    payload = dict(
        generatedAt=datetime.now(timezone.utc).isoformat(),
        method="Controlled offline counterexamples; injected failures/data; no external or LLM calls; product unchanged",
        acceptancePass=sum(r["acceptance_pass"] for r in RESULTS), total=len(RESULTS), results=RESULTS,
    )
    output = Path(__file__).with_suffix(".json")
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"file": str(output), "total": payload["total"], "acceptancePass": payload["acceptancePass"],
                      "cases": [{"id": r["id"], "pass": r["acceptance_pass"]} for r in RESULTS]}, ensure_ascii=False))
