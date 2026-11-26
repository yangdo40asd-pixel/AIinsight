"""
7-Section Pivoted Excel / UTF-8 BOM CSV Report Exporter.
Supports both `.xlsx` (via `openpyxl`) and `.csv` (UTF-8 with BOM `\ufeff` for Korean Excel).
"""
from __future__ import annotations
import csv
import io
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from backend.services.finance.result_data import percent_value, resolve_company_view, source_http_url, source_type_label
from backend.core.time import KST
from backend.services.finance.basis_presentation import basis_label, basis_source_label
from backend.adapters.market_client import quote_change_fields

try:
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    HAS_OPENPYXL = True
except ImportError:
    HAS_OPENPYXL = False


def build_report_rows(result: Dict[str, Any], company_id: Optional[str] = None) -> List[List[str]]:
    rows: List[List[str]] = []
    exported_at = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
    analyzed_at = result.get("createdAt")
    if analyzed_at:
        try:
            created = datetime.fromisoformat(str(analyzed_at))
            analyzed_at = (created if created.tzinfo else created.replace(tzinfo=timezone.utc)).astimezone(KST).strftime("%Y-%m-%d %H:%M")
        except ValueError:
            analyzed_at = None
    theme_name = (result.get("theme") or {}).get("name", "-")
    companies = result.get("companies") or []
    active = resolve_company_view(result, company_id=company_id)
    target_comp = active["company"] if companies else {}
    comp_name = target_comp.get("name", "분석 대상") if target_comp else "분석 대상"
    quote = active["quote"]

    # 1. 리포트 헤더
    rows.append(["[1. AI 금융 리서치 인사이트 리포트 헤더]"])
    rows.append(["항목", "내용"])
    rows.append(["분석 일시 (한국 시간)" if analyzed_at else "내보내기 일시 (한국 시간)", analyzed_at or exported_at])
    rows.append(["분석 의도(Intent)", str(result.get("intent", "-"))])
    rows.append(["분석 테마", theme_name])
    rows.append(["분석 대상 기업", ", ".join(c.get("name", "") for c in companies)])
    if len(companies) > 1 and target_comp:
        rows.append(["선택 내보내기 종목", f"{comp_name} ({target_comp.get('id', '-')})"])
    rows.append(["결과 식별자(resultId)", str(result.get("resultId", "-"))])
    rows.append([])

    # 2. 조회 시세 및 밸류에이션
    rows.append(["[2. 조회 시세 및 밸류에이션]"])
    if quote:
        quote_avail = bool(quote.get("quoteAvailable", quote.get("currentPrice") not in (None, "", "-", "0")))
        changes = quote_change_fields(quote)
        rows.append(["종목명(종목코드)", str(quote.get("quoteLabel") or "조회 시세"), "전일대비", "등락률",
                     "시가총액", "PER", "PBR", "ROE", "부채비율", "외국인소진율"])
        rows.append([
            f"{quote.get('companyName', comp_name)} ({quote.get('ticker', '-')})",
            f"{quote.get('currentPrice')}원" if quote_avail else "현재가 미확인",
            f"{changes['changePrice']}원" if quote_avail and changes['changePrice'] is not None else "미확인",
            str(changes['changeRate']) if quote_avail and changes['changeRate'] is not None else "미확인",
            str(quote.get("marketCap", "-")),
            str(quote.get("per", "-")),
            str(quote.get("pbr", "-")),
            str(quote.get("roe", "-")),
            str(quote.get("debtRatio", "-")),
            str(quote.get("foreignRate", "-")),
        ])
    else:
        rows.append(["구분", "핵심 사업 영역", "실적 하이라이트"])
        target_list = [target_comp] if (company_id and target_comp) else companies
        for c in target_list:
            rows.append([c.get("name", "-"), c.get("SelectReason", "-"), c.get("financialHighlight", "-")])
    rows.append([])

    # 3. 연간 실적 추이 (피벗 테이블)
    annual = active["annualFinancials"]
    rows.append([f"[3. {comp_name} 연간 실적 추이]"])
    if annual:
        periods = [str(f.get("period", "")) for f in annual]
        rows.append(["지표명 \\ 기간"] + periods)
        rows.append(["매출액"] + [str(f.get("revenueFormatted") or f.get("revenue", "-")) for f in annual])
        rows.append(["영업이익"] + [str(f.get("operatingProfitFormatted") or f.get("operatingProfit", "-")) for f in annual])
        rows.append(["당기순이익"] + [str(f.get("netIncomeFormatted") or f.get("netIncome", "-")) for f in annual])
        rows.append(["영업이익률 (%)"] + [f"{margin:g}%" if (margin := percent_value(f.get("operatingMargin"))) is not None
                                         else "미확인" for f in annual])
        rows.append(["회계 기준"] + [basis_label(f.get('basis')) for f in annual])
        rows.append(["기준 근거 출처"] + [basis_source_label(f) for f in annual])
    else:
        rows.append(["연간 재무 데이터가 없습니다."])
    rows.append([])

    # 4. 분기별 실적 추이 (피벗 테이블)
    quarterly = active["quarterlyFinancials"]
    rows.append([f"[4. {comp_name} 최근 분기별 실적 추이]"])
    if quarterly:
        q_periods = [str(f.get("period", "")) for f in quarterly]
        rows.append(["지표명 \\ 분기"] + q_periods)
        rows.append(["매출액"] + [str(f.get("revenueFormatted") or f.get("revenue", "-")) for f in quarterly])
        rows.append(["영업이익"] + [str(f.get("operatingProfitFormatted") or f.get("operatingProfit", "-")) for f in quarterly])
        rows.append(["당기순이익"] + [str(f.get("netIncomeFormatted") or f.get("netIncome", "-")) for f in quarterly])
        rows.append(["영업이익률 (%)"] + [f"{margin:g}%" if (margin := percent_value(f.get("operatingMargin"))) is not None
                                         else "미확인" for f in quarterly])
        rows.append(["회계 기준"] + [basis_label(f.get('basis')) for f in quarterly])
        rows.append(["기준 근거 출처"] + [basis_source_label(f) for f in quarterly])
    else:
        rows.append(["분기 재무 데이터가 없습니다."])
    rows.append([])

    # 5. 경쟁사 비교 분석
    comparison = result.get("comparison")
    if comparison:
        rows.append(["[5. 경쟁사 핵심 지표 비교]"])
        selection = comparison.get('selection') or {}
        if selection:
            target_period = str(selection.get('toPeriod') or '미확인')
            start_period = selection.get('fromPeriod')
            rows.append(['비교 기준 기간', f'{start_period} → {target_period}' if start_period else target_period])
            rows.append(['비교 회계 기준', basis_label(selection.get('basis'))])
            period_type = {'annual': '연간', 'quarter': '분기'}.get(selection.get('periodType'), '미확인')
            rows.append(['비교 자료 종류·통화', f"{period_type} / {selection.get('currency') or '미확인'}"])
        rows.append(["비교 지표", comparison.get("company1Name", "기업1"), comparison.get("company2Name", "기업2")])
        for m in comparison.get("metrics") or []:
            rows.append([m.get("metricName", "-"), m.get("comp1Value", "-"), m.get("comp2Value", "-")])
        rows.append([])

    # 6. 관련 뉴스 및 공시 내역
    news = active["news"]
    rows.append(["[6. 최근 핵심 뉴스 및 공시 내역]"])
    rows.append(["일자", "언론사/출처", "제목", "핵심 요약", "원문 링크"])
    for n in news:
        rows.append([
            str(n.get("date", "-")),
            str(n.get("publisher", "공시/뉴스")),
            str(n.get("title", "-")),
            str(n.get("summary", "-")),
            str(n.get("articleUrl", "-")),
        ])
    rows.append([])

    # 7. 검증 출처(Sources) 및 산출 공식
    sources = active["sources"]
    rows.append(["[7. 데이터 출처 및 계산 근거(Evidence Links)]"])
    rows.append(["출처 ID", "분류", "문서명", "발행기관", "기준일", "산출 공식 / 비고", "참조 URL"])
    for s in sources:
        rows.append([
            str(s.get("sourceId", "-")),
            str(s.get("type", "-")),
            str(s.get("title", "-")),
            str(s.get("publisher", "-")),
            str(s.get("date", "-")),
            str(s.get("formula") or s.get("snippet") or "-"),
            str(s.get("url", "-")),
        ])

    return rows


def export_report_csv(result: Dict[str, Any], company_id: Optional[str] = None) -> Tuple[bytes, str, str]:
    active = resolve_company_view(result, company_id=company_id)
    rows = build_report_rows(result, company_id=company_id)
    buf = io.StringIO()
    writer = csv.writer(buf)
    for row in rows:
        writer.writerow(row)
    csv_bytes = ("\ufeff" + buf.getvalue()).encode("utf-8")
    comp_name = (active.get("company") or {}).get("name") or "AI인사이트"
    if comp_name == "분석 대상":
        comp_name = "AI인사이트"
    date_tag = datetime.now().strftime("%Y%m%d")
    filename = f"AI인사이트_{comp_name}_분석리포트_{date_tag}.csv"
    return csv_bytes, filename, "text/csv; charset=utf-8"


def export_report_excel_or_csv(
    result: Dict[str, Any],
    prefer_xlsx: bool = True,
    company_id: Optional[str] = None,
) -> Tuple[bytes, str, str]:
    active = resolve_company_view(result, company_id=company_id)
    if prefer_xlsx and HAS_OPENPYXL:
        rows = build_report_rows(result, company_id=company_id)
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "AI 금융 분석 리포트"

        header_fill = PatternFill(start_color="008E96", end_color="008E96", fill_type="solid")
        header_font = Font(color="FFFFFF", bold=True, size=11)
        section_font = Font(color="0F172A", bold=True, size=12)
        sources_by_id = {source.get("sourceId"): source for source in active["sources"] if source.get("sourceId")}
        basis_states = {"미확인", "근거 미기록", "근거 불일치"}
        link_column = None

        for r_idx, row in enumerate(rows, start=1):
            is_header = len(row) >= 2 and row[0] in ("항목", "종목명(종목코드)", "지표명 \\ 기간",
                                                    "지표명 \\ 분기", "비교 지표", "일자", "출처 ID")
            if is_header:
                link_column = {"일자": 5, "출처 ID": 7}.get(row[0])
                if link_column == 7:
                    row = ["출처", *row[1:]]
            elif not row or len(row) == 1:
                link_column = None
            urls = {}
            if not is_header and link_column:
                if url := source_http_url(row[link_column - 1]):
                    urls[link_column] = url
                if link_column == 7:
                    row = [row[3], source_type_label(row[1]), *row[2:]]
            if row and row[0] == "기준 근거 출처":
                row = row.copy()
                for index, label in enumerate(row[1:], start=1):
                    if label in basis_states:
                        continue
                    source = sources_by_id.get(label) or {}
                    row[index] = str(source.get("shortLabel") or source.get("title") or source.get("publisher") or "근거 미기록")
                    if url := source_http_url(source.get("url")):
                        urls[index + 1] = url
            ws.append(row)
            for c_idx, value in enumerate(row, start=1):
                cell = ws.cell(row=r_idx, column=c_idx)
                if isinstance(value, str) and cell.data_type == "f":
                    cell.data_type = "s"
                if c_idx in urls:
                    cell.hyperlink = urls[c_idx]
            if len(row) == 1 and row[0].startswith("["):
                cell = ws.cell(row=r_idx, column=1)
                cell.font = section_font
            elif is_header:
                for c_idx in range(1, len(row) + 1):
                    c = ws.cell(row=r_idx, column=c_idx)
                    c.fill = header_fill
                    c.font = header_font
                    c.alignment = Alignment(horizontal="center", vertical="center")

        for col in ws.columns:
            max_len = max((len(str(cell.value or "")) for cell in col), default=12)
            col_letter = col[0].column_letter
            ws.column_dimensions[col_letter].width = min(max(max_len + 5, 14), 55)

        out = io.BytesIO()
        wb.save(out)
        comp_name = (active.get("company") or {}).get("name") or "AI인사이트"
        if comp_name == "분석 대상":
            comp_name = "AI인사이트"
        date_tag = datetime.now().strftime("%Y%m%d")
        filename = f"AI인사이트_{comp_name}_분석리포트_{date_tag}.xlsx"
        return (
            out.getvalue(),
            filename,
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )

    return export_report_csv(result, company_id=company_id)

