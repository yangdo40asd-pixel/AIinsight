"""Adapt explicit answer headings into optional, backward-compatible UI sections."""
import re
from typing import Any

HEADINGS = {
    '실적 흐름': ('financials', '실적 흐름'), '최근 실적': ('financials', '실적 흐름'),
    '재무 분석': ('financials', '실적과 수익성'), '실적': ('financials', '실적 흐름'),
    '최근 소식': ('news', '최근 주요 소식'), '주요 뉴스': ('news', '최근 주요 소식'),
    '뉴스': ('news', '최근 주요 소식'), '밸류에이션': ('valuation', '지표 해석'),
    '지표 해석': ('valuation', '지표 해석'), '시세와 지표': ('valuation', '시세와 지표'),
    '시세': ('valuation', '시세와 지표'), '강점': ('context', '살펴볼 강점'),
    '위험 요인': ('context', '함께 볼 점'), '리스크': ('context', '함께 볼 점'),
    '함께 볼 점': ('context', '함께 볼 점'), '종합 점검': ('context', '함께 볼 점'),
    '사업상 원인': ('context', '변화의 배경'), '종합 분석': ('conclusion', ''),
    '핵심 결론': ('conclusion', ''),
}
HEADING = re.compile(r'^\s*(?:[•*-]\s*)?(' + '|'.join(map(re.escape, HEADINGS)) + r')(?:\s*[:：]\s*(.*)|\s*)$')
_EMPTY_CAUSE_BOILERPLATE = re.compile(
    r'(?:사업상\s*원인|경영\s*원인|세부\s*원인)[은이]?\s*(?:현재\s*|제공된\s*자료에서\s*|공시에서\s*)?(?:확인되지\s*않|미확인)',
    re.IGNORECASE,
)


def build_reading_blocks(text: str, *, comparison: bool = False) -> list[dict[str, Any]]:
    """Expose existing paragraphs/lists as reading units, without creating facts.

    This optional contract is independent of financial sections. A short reply
    stays short; older saved messages without it retain their original renderer.
    """
    blocks: list[dict[str, Any]] = []
    for paragraph in re.split(r'\n\s*\n', text.strip()):
        lines = [line.strip() for line in paragraph.splitlines() if line.strip()]
        prose: list[str] = []
        items: list[str] = []

        def flush_prose() -> None:
            if prose:
                body = '\n'.join(prose)
                # Emphasize the conclusion, not a whole introductory essay.
                first_sentence = re.split(r'(?<=[.!?])\s+', body, maxsplit=1)
                if not blocks and len(first_sentence) == 2:
                    blocks.append({'kind': 'lead', 'text': first_sentence[0]})
                    body = first_sentence[1]
                kind = 'lead' if not blocks and len(body) <= 180 else 'paragraph'
                sentences = re.split(r'(?<=[.!?])\s+', body)
                if kind == 'paragraph' and len(body) > 240 and len(sentences) > 2:
                    # Readability only: preserve every sentence and its order.
                    for start in range(0, len(sentences), 2):
                        blocks.append({'kind': 'paragraph', 'text': ' '.join(sentences[start:start + 2])})
                else:
                    blocks.append({'kind': kind, 'text': body})
                prose.clear()

        def flush_items() -> None:
            if items:
                kind = 'comparison' if comparison and len(items) == 2 else 'list'
                blocks.append({'kind': kind, 'items': list(items)})
                items.clear()

        for line in lines:
            if re.match(r'^(?:[•*-]|\d+[.)])\s+', line):
                flush_prose()
                items.append(re.sub(r'^(?:[•*-]|\d+[.)])\s+', '', line))
            else:
                flush_items()
                prose.append(line)
        flush_prose()
        flush_items()
    return blocks


def build_answer_sections(text: str, intent: str, reason: str = '') -> list[dict[str, str]]:
    """Only parse declared format; never infer financial facts in the UI.

    Unknown/plain legacy formats remain one intact section, without deleting
    unrecognised paragraphs. Calculated replies have an explicit known layout.
    """
    if intent not in {'analyze', 'evaluate', 'compare'} or not text.strip():
        return []
    if reason == 'calculated_financial_change':
        parts = text.strip().split('\n\n', 1)
        sections = [{'role': 'conclusion', 'title': '', 'text': parts[0]}]
        if len(parts) > 1:
            sections.append({'role': 'financials', 'title': '실적 변화의 의미', 'text': parts[1]})
        return sections

    sections, body = [], []
    role, title = 'conclusion', ''
    for line in text.splitlines():
        heading = HEADING.fullmatch(line)
        if heading:
            if '\n'.join(body).strip():
                sections.append({'role': role, 'title': title, 'text': '\n'.join(body).strip()})
            role, title = HEADINGS[heading[1]]
            body = [heading[2]] if heading[2] else []
        else:
            body.append(line)
    if '\n'.join(body).strip():
        sections.append({'role': role, 'title': title, 'text': '\n'.join(body).strip()})
    # 계획03 D01: Remove empty '변화의 배경' boilerplate section when no actual business cause is present
    filtered_sections = [
        sec for sec in sections
        if not (sec.get('title') == '변화의 배경' and _EMPTY_CAUSE_BOILERPLATE.search(sec.get('text', '')))
    ]
    return filtered_sections or sections


def summary_candidates(previous: str, sections: list[dict[str, Any]]) -> list[str]:
    """Choose conclusion, financial meaning and news before incidental detail."""
    def sentences(text):
        return [s.strip().lstrip('•*- ').strip() for s in re.split(r'\n+|(?<=[.!?])\s+', str(text)) if s.strip()]

    candidates, remaining = [], []
    has_explicit_roles = any(section.get('role') != 'conclusion' for section in sections)
    for role in ('conclusion', 'financials', 'news', 'valuation', 'context'):
        for section in sections:
            if section.get('role') != role:
                continue
            units = sentences(section.get('text', ''))
            if role == 'financials':
                units.sort(key=lambda s: bool(re.search(r'남는 비중|수익성|의미|이익 구조', s)), reverse=True)
            if units:
                candidates.append(units[0])
                remaining.extend(units[1:])
    # Legacy records and requests for more units still retain available facts.
    candidates.extend(remaining if has_explicit_roles else sentences(previous))
    selected = []
    for candidate in candidates:
        compact = re.sub(r'\s+', '', candidate)
        if compact and not any(compact == re.sub(r'\s+', '', old) for old in selected):
            selected.append(candidate)
    return selected


_QUOTE_METRIC_KEYWORDS = re.compile(
    r'주가|현재가|시세|시가총액|시총|밸류|멀티플|PER|PBR|ROE|외국인|지분율|투자지표',
    re.IGNORECASE,
)


def _strip_company_prefix(value: Any, company_name: str) -> str:
    text = str(value if value is not None else '-').strip()
    if not company_name:
        return text
    for prefix in (f"{company_name} : ", f"{company_name}: ", f"{company_name} "):
        if text.startswith(prefix):
            stripped = text[len(prefix):].strip()
            if stripped:
                return stripped
    return text


def _split_slash_or_dot_values(v1: str, v2: str, sub_labels: list[str]) -> list[dict[str, Any]]:
    sep = " / " if (" / " in v1 or " / " in v2) else ("/" if ("/" in v1 and "/" in v2) else None)
    if sep:
        parts1 = [p.strip() for p in v1.split(sep)]
        parts2 = [p.strip() for p in v2.split(sep)]
        if len(parts1) == len(sub_labels) and len(parts2) == len(sub_labels):
            out = []
            for label, p1, p2 in zip(sub_labels, parts1, parts2):
                for prefix in ("PER ", "PBR ", "ROE ", "외국인 ", "시가총액 "):
                    if p1.upper().startswith(prefix.upper()):
                        p1 = p1[len(prefix):].strip()
                    if p2.upper().startswith(prefix.upper()):
                        p2 = p2[len(prefix):].strip()
                out.append({
                    "metricName": label,
                    "comp1Value": p1 or "-",
                    "comp2Value": p2 or "-",
                    "isNumeric": True,
                })
            return out
    return []


def build_comparison_table_view(
    comparison: dict[str, Any] | None,
    message: str = '',
    live_quotes: dict[str, Any] | None = None,
    companies: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Build a 3-column, 1-metric-per-row comparison table model for chat rendering."""
    if not isinstance(comparison, dict) or not comparison:
        return None

    from backend.services.finance.basis_presentation import basis_label

    comp1_name = str(comparison.get('company1Name') or '기업 1').strip()
    comp2_name = str(comparison.get('company2Name') or '기업 2').strip()
    selection = comparison.get('selection') if isinstance(comparison.get('selection'), dict) else {}
    message = message or str(selection.get('requestMessage') or '')

    if selection:
        to_period = str(selection.get('toPeriod') or '미확인')
        from_period = selection.get('fromPeriod')
        period_text = f"{from_period} → {to_period}" if from_period and from_period != to_period else to_period
        period_type_text = {'annual': '연간', 'quarter': '분기'}.get(str(selection.get('periodType') or ''), '기간 미확인')
        basis_text = basis_label(selection.get('basis'))
        row1 = selection.get('company1Row') if isinstance(selection.get('company1Row'), dict) else {}
        row2 = selection.get('company2Row') if isinstance(selection.get('company2Row'), dict) else {}
        unit_text = selection.get('unit') or row1.get('unit') or row2.get('unit')
        unit_caption = f"단위: {unit_text}" if unit_text else f"통화: {selection.get('currency') or '미확인'} · 금액 단위는 각 셀 표기"
        scope_caption = f"선택 기간: {period_text} · {period_type_text} · 회계 기준: {basis_text} · {unit_caption}"
    else:
        scope_caption = "선택 기간·회계 기준·통화: 저장 자료에서 확인 필요"

    wants_quote = bool(_QUOTE_METRIC_KEYWORDS.search(message or ''))
    is_fin_only_query = bool(re.search(r'실적|재무|매출|영업이익|순이익', message or '')) and not wants_quote
    has_structured_selection = bool(selection)

    raw_metrics = comparison.get('metrics') or []
    rows: list[dict[str, Any]] = []

    for m in raw_metrics:
        if not isinstance(m, dict):
            continue
        m_name = str(m.get('metricName') or '-').strip()
        if m_name == '핵심 비교 결론':
            continue

        is_quote = bool(_QUOTE_METRIC_KEYWORDS.search(m_name)) or '부채비율' in m_name
        if is_quote and has_structured_selection and is_fin_only_query:
            continue

        c1_val = _strip_company_prefix(m.get('comp1Value', '-'), comp1_name)
        c2_val = _strip_company_prefix(m.get('comp2Value', '-'), comp2_name)

        if m_name == '시가총액 · 외국인 지분율':
            # Older saved results used "market cap (외인 percentage)".
            c1_val = re.sub(r'\s*\(외인\s+([^)]*)\)$', r' / 외국인 \1', c1_val)
            c2_val = re.sub(r'\s*\(외인\s+([^)]*)\)$', r' / 외국인 \1', c2_val)
            split_rows = _split_slash_or_dot_values(c1_val, c2_val, ['시가총액', '외국인 지분율'])
            if split_rows:
                rows.extend(split_rows)
                continue
        elif all(name in m_name.upper() for name in ('PER', 'PBR', 'ROE')):
            split_rows = _split_slash_or_dot_values(c1_val, c2_val, ['PER', 'PBR', 'ROE'])
            if split_rows:
                rows.extend(split_rows)
                continue

        rows.append({
            'metricName': m_name,
            'comp1Value': c1_val,
            'comp2Value': c2_val,
            'isNumeric': True,
        })

    return {
        'title': f"{comp1_name} vs {comp2_name} 핵심 지표 비교",
        'company1Name': comp1_name,
        'company2Name': comp2_name,
        'columns': ['지표', comp1_name, comp2_name],
        'scopeCaption': scope_caption,
        'quoteCaption': ('시세·투자지표는 재무 비교 기간과 별도입니다. ' + ' / '.join(
            f"{company.get('name', '-')}: 조회 시각 {(live_quotes or {}).get(company.get('id'), {}).get('fetchedAt') or '미확인'}"
            for company in (companies or [])[:2])) if any(_QUOTE_METRIC_KEYWORDS.search(r['metricName']) for r in rows) else '',
        'summary': str(comparison.get('summary') or '').strip(),
        'rows': rows,
    }


_NEWS_QUERY_KEYWORDS = re.compile(r'뉴스|소식|보도|기사|이슈|모멘텀', re.IGNORECASE)


def partition_turn_sources(msg: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Partition snapshot sources into (used_in_turn, additional_snapshot_sources) without dropping snapshot data."""
    raw_sources = [s for s in (msg.get('sources') or []) if isinstance(s, dict)]
    selected_news = msg.get('newsSourceIds')
    if isinstance(selected_news, list):
        by_id = {src.get('sourceId'): src for src in raw_sources if src.get('sourceId')}
        used = [by_id[source_id] for source_id in selected_news if source_id in by_id]
        extra = [src for src in raw_sources if src.get('sourceId') not in selected_news]
        return used, extra
    if len(raw_sources) <= 1:
        return raw_sources, []

    content = str(msg.get('content') or '')
    question = str(msg.get('question') or '')
    sections = msg.get('answerSections') if isinstance(msg.get('answerSections'), list) else []
    has_news_section = any(isinstance(sec, dict) and sec.get('role') == 'news' for sec in sections) or ('최근 소식:' in content)
    wants_news = bool(_NEWS_QUERY_KEYWORDS.search(question))

    comparison = msg.get('comparison') if isinstance(msg.get('comparison'), dict) else {}
    selection = comparison.get('selection') if isinstance(comparison.get('selection'), dict) else {}
    basis_sids = set()
    for r_key in ('company1Row', 'company2Row'):
        r_obj = selection.get(r_key)
        if isinstance(r_obj, dict) and isinstance(r_obj.get('basisEvidence'), dict):
            sid = r_obj['basisEvidence'].get('sourceId')
            if sid:
                basis_sids.add(sid)

    used: list[dict[str, Any]] = []
    extra: list[dict[str, Any]] = []

    for src in raw_sources:
        stype = str(src.get('type') or 'report').lower()
        sid = str(src.get('sourceId') or '')
        title = str(src.get('title') or '')
        if stype == 'news':
            title_mentioned = bool(title and len(title) >= 4 and title[:10] in content)
            if has_news_section or wants_news or title_mentioned or (sid and sid in content):
                used.append(src)
            else:
                extra.append(src)
        else:
            used.append(src)

    if not used:
        return raw_sources, []
    return used, extra


