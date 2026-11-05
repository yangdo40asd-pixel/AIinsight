"""Adapt explicit answer headings into optional, backward-compatible UI sections."""
import re
from typing import Any

HEADINGS = {
    '실적 흐름': ('financials', '실적 흐름'), '최근 실적': ('financials', '실적 흐름'),
    '재무 분석': ('financials', '실적과 수익성'), '실적': ('financials', '실적 흐름'),
    '최근 소식': ('news', '최근 주요 소식'), '주요 뉴스': ('news', '최근 주요 소식'),
    '뉴스': ('news', '최근 주요 소식'), '밸류에이션': ('valuation', '지표 해석'),
    '시세': ('valuation', '시세와 지표'), '강점': ('context', '살펴볼 강점'),
    '위험 요인': ('context', '함께 볼 점'), '리스크': ('context', '함께 볼 점'),
    '사업상 원인': ('context', '변화의 배경'), '종합 분석': ('conclusion', ''),
    '핵심 결론': ('conclusion', ''),
}
HEADING = re.compile(r'^\s*(?:[•*-]\s*)?(' + '|'.join(map(re.escape, HEADINGS)) + r')(?:\s*[:：]\s*(.*)|\s*)$')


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
    return sections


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
