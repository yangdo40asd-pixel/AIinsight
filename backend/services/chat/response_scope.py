"""Resolve and apply the requested scope without changing stored evidence.

Financial calculations/compatibility remain owned by financial_service. The
provider validates generated output against original evidence, not this view.
"""
from __future__ import annotations

from copy import deepcopy
import re
from typing import Any

from backend.services.finance.financial_service import (
    calculate_financial_summary, _is_confirmed, _period_order, _basis, _period_type, calculate_interval_summary,
    _comparison_values,
)
from backend.services.finance.financial_periods import requested_periods as _periods, row_matches_period as _row_matches


FINANCIAL = re.compile(r'실적|재무|매출|영업이익|이익률|손익|순이익|수익성')
NEWS = re.compile(r'뉴스|소식|기사|이슈|공시')
_CLOSE_PRICE = r'종가|마감가'
_PRICE = r'주가(?!\s*(?:수익\s*비율|순자산\s*비율))|시세|현재가|얼마에\s*거래|' + _CLOSE_PRICE
_METRIC_NAMES = r'주가\s*(?:수익\s*비율|순자산\s*비율)|자기자본\s*이익률|주당\s*(?:순이익|순자산)'
_QUOTE_FIELD_CUES = (
    (_PRICE, ('currentPrice',)),
    (r'등락(?:액|폭)|전일\s*대비(?!\s*(?:등락률|변동률|몇\s*%))', ('changePrice', 'changeRate')),
    (r'등락률|변동률', ('changeRate',)),
    (r'시총|시가총액', ('marketCap',)),
    (r'(?<![a-z])PER(?![a-z])|주가\s*수익\s*비율', ('per', 'perWarning')),
    (r'(?<![a-z])PBR(?![a-z])|주가\s*순자산\s*비율', ('pbr',)),
    (r'(?<![a-z])ROE(?![a-z])|자기자본\s*이익률', ('roe',)),
    (r'(?<![a-z])EPS(?![a-z])|주당\s*순이익', ('eps',)),
    (r'(?<![a-z])BPS(?![a-z])|주당\s*순자산', ('bps',)),
    (r'부채비율', ('debtRatio',)),
    (r'외국인\s*(?:지분|보유|소진)(?:율|률)?', ('foreignRate',)),
)
QUOTES = re.compile('|'.join(pattern for pattern, _ in _QUOTE_FIELD_CUES) + r'|밸류|벨류', re.I)
DETAIL = re.compile(r'자세히|자세하게|상세|연도별|년도별|모든\s*(?:기간|연도|지표)|전체\s*(?:기간|실적|지표)')
_PRICE_HISTORY = re.compile(
    r'흐름|추이|차트|그래프|기간|과거|어제|그제|전날|전일(?!\s*대비)|지난|작년|재작년|월별|일별|주별|'
    r'\d+\s*(?:개월|주간|일간|월|일)'
)
_PRICE_ANALYSIS = re.compile(r'왜|이유|원인|전망|변동성|예상|예측|분석|평가|해석|의미')
NEWS_COUNT = re.compile(r'(?:\d+|한|두|세|네|다섯|여섯|일곱|여덟|아홉|열)\s*(?:개|건|가지|장)')
NAME_PARTICLE = r'(?:은|는|이|가|을|를|의|와|과|도|에|에서|에게|로|으로|만|까지|부터|보다|처럼|하고|랑|이랑)*'


def is_forecast_row(row: dict[str, Any]) -> bool:
    """Use the calculation service's classification for source-row labels too."""
    return not _is_confirmed(row)


def _select_financials(rows: list[dict[str, Any]], message: str, detailed: bool) -> list[dict[str, Any]]:
    requested = _periods(message)
    wants_forecast = bool(re.search(r'예상|전망|컨센서스|추정', message))
    confirmed = sorted((row for row in rows if _is_confirmed(row)), key=_period_order)
    candidates = sorted(rows, key=_period_order) if wants_forecast else confirmed
    if detailed and not requested:
        return candidates
    if requested:
        if len(requested) >= 2 and re.search(r'연도별|년도별|부터.+까지|전체\s*기간', message):
            first, last = sorted((requested[-2][:4], requested[-1][:4]))
            return [row for row in candidates if first <= str(row.get('period', ''))[:4] <= last]
        return [row for row in candidates if any(_row_matches(row, period) for period in requested[-2:])]
    if not confirmed:
        return []
    summary = calculate_financial_summary(confirmed)
    selected_periods = {summary.get('prevPeriod'), summary.get('latestPeriod')}
    latest = confirmed[-1]
    return [row for row in confirmed if row.get('period') in selected_periods
            and _basis(row) == _basis(latest) and _period_type(row) == _period_type(latest)
            and row.get('currency', 'KRW') == latest.get('currency', 'KRW')]


def _quote_fields(message: str, intent: str, detailed: bool) -> list[str]:
    requested = []
    for pattern, fields in _QUOTE_FIELD_CUES:
        if re.search(pattern, message, re.I):
            requested.extend(fields)
    if detailed and re.search(r'지표|밸류|벨류', message):
        requested.extend(['currentPrice', 'changePrice', 'changeRate', 'marketCap', 'per', 'pbr',
                          'eps', 'bps', 'roe', 'debtRatio', 'foreignRate', 'perWarning'])
    elif intent == 'evaluate':
        requested.extend(['currentPrice', 'changePrice', 'changeRate', 'marketCap', 'per', 'pbr', 'roe', 'debtRatio', 'perWarning'])
    elif re.search(r'밸류|벨류|투자\s*매력', message):
        requested.extend(['per', 'pbr'])
    return list(dict.fromkeys(requested))


def _scoped_summary(rows: list[dict[str, Any]], message: str) -> dict[str, Any] | None:
    if not rows:
        return None
    summary = calculate_financial_summary(rows)
    requested = _periods(message)
    if len(requested) != 2 or len(rows) != 2 or requested[0] == requested[1]:
        return summary
    starts = [row for row in rows if _row_matches(row, requested[0])]
    ends = [row for row in rows if _row_matches(row, requested[1])]
    if len(starts) != 1 or len(ends) != 1:
        return summary
    before, after = starts[0], ends[0]
    if (_basis(before) != _basis(after) or _period_type(before) != _period_type(after)
            or before.get('currency', 'KRW') != after.get('currency', 'KRW')):
        return summary
    return calculate_interval_summary(before, after)


def _selected_comparison_rows(rows: list[dict[str, Any]], selection: dict[str, Any]) -> list[dict[str, Any]]:
    periods = [p for p in (selection.get('fromPeriod'), selection.get('toPeriod')) if p]
    selected, seen = [], set()
    for period in periods:
        for row in rows:
            if (str(row.get('period', '')).strip() != str(period).strip() or not _is_confirmed(row)
                    or _basis(row) != selection.get('basis') or _period_type(row) != selection.get('periodType')
                    or row.get('currency', 'KRW') != selection.get('currency')):
                continue
            key = (str(period).strip(), _comparison_values(row))
            if key not in seen:
                selected.append(row)
                seen.add(key)
    return selected


def _mentions_company(text: str, companies: list[dict[str, Any]]) -> bool:
    """Find whole company names/codes, not shared prefixes or route metadata.

    Korean particles may follow a name; another company's longer name may not.
    This is a prioritisation cue, not a semantic relevance certification.
    """
    for company in companies:
        name = str(company.get('name') or '').strip()
        if name:
            name_pattern = r'\s*'.join(re.escape(part) for part in name.split())
            if re.search(rf'(?<!\w){name_pattern}{NAME_PARTICLE}(?!\w)', text, re.I):
                return True
        ticker = str(company.get('ticker') or '')
        if re.fullmatch(r'\d{6}', ticker) and re.search(rf'(?<!\d){ticker}(?!\d)', text):
            return True
    return False


def _concise_company_news(news: list[dict[str, Any]], companies: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Prefer readable target-company coverage, preserving selected source order.

    A title-only market-flow story remains in the stored snapshot and can still
    be selected when stronger summary coverage is unavailable. Other companies
    in an article do not disqualify cooperation or market-wide reporting.
    """
    ranked = []
    for index, item in enumerate(news):
        summary_match = _mentions_company(str(item.get('summary') or ''), companies)
        title_match = _mentions_company(str(item.get('title') or ''), companies)
        # Unclear snippets remain fallback candidates; absence of an explicit
        # mention is not proof that an otherwise collected article is unrelated.
        ranked.append((index, 2 if summary_match else 1 if title_match else 0))
    selected = {index for index, _ in sorted(ranked, key=lambda pair: (-pair[1], pair[0]))[:2]}
    return [item for index, item in enumerate(news) if index in selected]


def resolve_response_scope(message: str, intent: str) -> dict[str, Any]:
    financial_asked = bool(FINANCIAL.search(re.sub(_METRIC_NAMES, '', message)))
    news_asked = bool(NEWS.search(message))
    detailed = bool(DETAIL.search(message))
    news_only = news_asked and ((not financial_asked and not QUOTES.search(message)) or bool(re.search(r'(?:뉴스|소식|기사|이슈|공시)\s*(?:만|위주|중심)', message)))
    financial_only = financial_asked and bool(re.search(r'(?:실적|재무|매출|영업이익|이익률|순이익)\s*(?:만|위주|중심)', message)) and not news_asked
    # A historical financial comparison must not acquire today's news merely
    # because the stored snapshot also contains it. Explicit news requests stay.
    if intent == 'compare' and _periods(message) and financial_asked and not news_asked:
        financial_only = True
    quote_only = bool(QUOTES.search(message)) and not financial_asked and not news_asked and intent not in {'evaluate', 'compare', 'explore'}
    fields = _quote_fields(message, intent, detailed)
    periods = _periods(message)
    return {
        'newsOnly': news_only, 'financialOnly': financial_only,
        'quoteOnly': quote_only, 'detailed': detailed,
        'requestedPeriods': periods, 'quoteFields': fields,
        'quoteBasis': ('today_close' if re.search(rf'(?:오늘|당일)(?:의)?\s*(?:정규장\s*|장\s*)?(?:{_CLOSE_PRICE})', message)
                       else 'close' if re.search(_CLOSE_PRICE, message) else 'latest'),
        'pointQuote': (quote_only and bool(fields) and not periods
                       and not _PRICE_HISTORY.search(message) and not _PRICE_ANALYSIS.search(message)),
    }


def select_response_evidence(message: str, intent: str, evidence: dict[str, Any]) -> dict[str, Any]:
    """Return an independent view scoped to this question, never a new result."""
    view = deepcopy(evidence)
    scope = resolve_response_scope(message, intent)
    news_only, financial_only, quote_only = (scope[name] for name in ('newsOnly', 'financialOnly', 'quoteOnly'))
    detailed, fields = scope['detailed'], scope['quoteFields']
    financial_asked = bool(FINANCIAL.search(re.sub(_METRIC_NAMES, '', message)))
    news_asked = bool(NEWS.search(message))
    explore_role_only = intent == 'explore' and not financial_asked
    view['_responseScope'] = scope
    if news_only or quote_only or explore_role_only:
        for key in ('financials', 'annualFinancials', 'quarterlyFinancials', 'peerFinancials'):
            view[key] = []
        view['financialSummary'] = None
        view['peerFinancialSummary'] = None
    else:
        comparison = view.get('comparison') or {}
        selection = comparison.get('selection') if comparison.get('comparable') and intent in {'compare', 'summary'} else None
        for rows_key, summary_key in (('financials', 'financialSummary'), ('peerFinancials', 'peerFinancialSummary')):
            selected = (_selected_comparison_rows(view.get(rows_key) or [], selection) if selection
                        else _select_financials(view.get(rows_key) or [], message, detailed))
            view[rows_key] = selected
            view[summary_key] = (calculate_interval_summary(*selected) if selection and len(selected) == 2
                                 else calculate_financial_summary(selected) if selection and selected
                                 else _scoped_summary(selected, message))
        selected_periods = {row.get('period') for row in view.get('financials') or []}
        for key in ('annualFinancials', 'quarterlyFinancials'):
            view[key] = (_selected_comparison_rows(view.get(key) or [], selection) if selection
                         else [row for row in view.get(key) or [] if row.get('period') in selected_periods])
    if financial_only or quote_only or (intent == 'explore' and not news_asked):
        view['news'], view['primaryNews'], view['peerNews'] = [], [], []
    elif (intent in {'analyze', 'evaluate'} and view.get('companies')
          and not news_only and not detailed and not NEWS_COUNT.search(message)
          and not (news_asked and re.search(r'자세|전체|모두|전부|빠짐없이', message))):
        selected_news = _concise_company_news(view.get('news') or [], view['companies'])
        view['news'] = selected_news
        for key in ('primaryNews', 'peerNews'):
            if key in view:
                view[key] = [item for item in view[key] or [] if item in selected_news]
    if news_only or not fields:
        view['liveQuotes'] = {}
    # The shared comparison decision, IDs, source provenance and causal evidence
    # are copied unchanged, preserving downstream snapshot/validation contracts.
    return view

