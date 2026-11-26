"""Turn recent Korean market reports into sourced issue cards."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
import re

from backend.adapters.world_market import MarketArticle
from backend.core.time import KST
from backend.services.market.semiconductor_issues import select_semiconductor_issue

MARKET = re.compile(r"코스피|코스닥|유가증권시장|국내\s*증시|한국\s*증시")
MARKET_REPORT = re.compile(r"개장|장\s*초반|장중|출발|마감|거래[되 ]|거래를|지수")
REPRESENTATIVE_CHIPS = re.compile(r"삼성전자.{0,30}(?:SK\s*)?하이닉스|삼전닉스|삼전.{0,15}하이닉스", re.I)
FX_MOVE = re.compile(
    r"(?:원\s*[·/\-]?\s*달러|달러\s*[·/\-]?\s*원)\s*환율(?:은|이)?"
    r"[^.!?。]{0,100}?(?P<delta>\d[\d,]*(?:\.\d+)?)\s*원\s*"
    r"(?P<direction>내린|오른|하락한|상승한)\s*(?P<level>\d[\d,]*(?:\.\d+)?)\s*원"
)
INVESTOR_FLOW = re.compile(r"외국인(?:\s*투자자)?(?:이|은)\s+[^.!?。]{0,55}?(순매수|순매도)")
RECENT_SESSION = re.compile(r"장\s*초반|장중|오전\s*\d|개장\s*직후|현재")
EARLIER = re.compile(r"전날|전일|어제|지난\s*거래일|지난달|전\s*거래일")
SECTOR_MOVE = re.compile(
    r"(반도체|자동차|바이오|제약|은행|금융|증권|방산|조선|전력기기|2차전지|이차전지|배터리|철강|건설|원전|정유|화학)"
    r"(?:\s*업종|주)\s*(?:가|는|는\s+이날|는\s+장\s*초반)?\s+(강세|약세|상승|하락|반등)"
)

CLOSE = re.compile(r"마감|장[을이]?\s*(?:마쳤|종료)|거래를\s*(?:마쳤|마감)")
OTHER_PERIOD = re.compile(
    r"(?:전날|전일|어제|전\s*거래일)(?!\s*보다|\s*대비|\s*종가\s*대비)"
    r"|이번\s*(?:주|달|분기)|지난\s*(?:주|달|분기)"
)
CHIP_MOVES = {
    "하락": re.compile(r"하락|급락|폭락|약세|떨어졌|내렸|와르르"),
    "상승": re.compile(r"상승|급등|강세|반등|올랐"),
}
JOINT_FLOW = re.compile(r"외국인(?:과|·|ㆍ|\s*및)\s*기관[^…]{0,105}?(순매도|순매수)")
FX_DAY_CLOSE = re.compile(r"주간\s*(?:거래|마감)|오후\s*3시\s*(?:30분|반)|15\s*(?::|시\s*)\s*30")
NON_CLOSING = re.compile(r"장\s*초반|장중|개장|오전|전망|가능성|예상|기대")
CLOSE_CONTEXT = re.compile(r"배경|영향|여파|작용|압박|부담|악재|맞물|반영|끌어올|힘입|힘을 보탰|때문")
INDEX_LEVEL_AT_CLOSE = re.compile(
    r"(?P<index>코스피|코스닥)(?:(?!코스피|코스닥).){0,85}?(?:오른|내린|상승한|하락한)\s*"
    r"(?P<level>[\d,]+\.\d{2})(?!\d)\s*(?:에|으로|로)?\s*(?:장을\s*|거래를\s*)?(?:마감|마쳤)"
)
SECTOR_DRIVERS = (
    (r"(?:수출\s*(?:통제|규제)|무역\s*규제|대중(?:국)?.{0,18}반도체\s*규제).{0,28}(?:우려|불확실)",
     "수출 규제가 강화될 수 있다는 우려"),
    (r"(?:미국발?|\b미\s*).{0,27}(?:기술주|반도체주|AI주).{0,12}(?:하락|급락|약세|투매)", "미국 기술주 약세"),
    (r"(?:금리\s*(?:인상|상승)|국채\s*금리\s*상승).{0,20}(?:우려|경계)", "금리 상승에 대한 경계감"),
)
FX_DRIVERS = (
    (r"(?:달러|달러화)\s*강세|강달러", "달러 강세"),
    (r"(?:달러|달러화)\s*약세|약달러", "달러 약세"),
    (r"위험\s*회피\s*심리", "위험자산을 피하려는 움직임"),
)


@dataclass(frozen=True)
class CloseIssue:
    title: str
    analysis: str
    sources: tuple[MarketArticle, ...]
    detail_count: int = 0
    industry: str = ""
    names_market_leaders: bool = False


def _reported_drivers(clauses: list[str], patterns: tuple[tuple[str, str], ...]) -> list[str]:
    explanatory = [clause for clause in clauses if CLOSE_CONTEXT.search(clause)]
    return [label for pattern, label in patterns if any(re.search(pattern, clause, re.I) for clause in explanatory)]


def _sector_issue(article: MarketArticle) -> tuple[str, str] | None:
    title, excerpt = article.title, article.excerpt
    if re.search(r"엔비디아.{0,14}(?:호실적|깜짝 실적|실적 서프라이즈)", title) and MARKET.search(title):
        beat_estimates = re.search(r"(?:예상|기대).{0,17}(?:웃도|상회|뛰어넘)", f"{title} {excerpt}")
        earnings = "시장 예상을 웃도는 실적" if beat_estimates else "실적"
        if REPRESENTATIVE_CHIPS.search(excerpt) and re.search(r"동반\s*반등|동반\s*상승|강세|오른", excerpt):
            return (
                "엔비디아 실적 발표 뒤 국내 반도체 대형주 반등",
                f"보도에 따르면 엔비디아가 {earnings}을 발표한 뒤 삼성전자와 SK하이닉스가 함께 올랐습니다. "
                "두 종목은 코스피에서 비중이 커, 동반 상승하면 지수를 끌어올리는 힘이 커집니다. "
                "반등이 다른 업종으로 이어지는지도 함께 볼 만합니다.",
            )
        if re.search(r"코스피.{0,28}상승\s*출발|코스피.{0,20}상승세", excerpt):
            return (
                "엔비디아 실적 발표 뒤 코스피 상승",
                f"보도에 따르면 엔비디아가 {earnings}을 발표한 뒤 코스피는 상승 출발했습니다. "
                "국내 반도체주가 장 초반 상승 폭을 유지하는지 보면 지수 반등을 얼마나 뒷받침하는지 알 수 있습니다.",
            )
    if MARKET.search(title) and (move := SECTOR_MOVE.search(excerpt)) and RECENT_SESSION.search(excerpt):
        industry, direction = move.groups()
        after_move = excerpt[move.end():move.end() + 18]
        if re.search(r"전망|가능성|예상|기대|할[ \t]+것|할지|여부", after_move):
            return None
        return (
            f"{industry}주 {direction}, 지수와 업종 움직임에 주목",
            f"보도에 따르면 장중 {industry}주는 {direction} 흐름을 보였습니다. "
            "업종 움직임을 전체 지수와 함께 보면 시장의 방향이 일부 종목에 집중됐는지 가늠할 수 있습니다.",
        )
    return None


def _flow_issue(article: MarketArticle) -> tuple[str, str] | None:
    if not MARKET.search(article.title):
        return None
    # A search excerpt can contain both yesterday's close and today's open.
    # Take a flow only from the current-session clause, never the historical one.
    for match in INVESTOR_FLOW.finditer(article.excerpt):
        before = article.excerpt[:match.start()]
        session = before[max(0, len(before) - 140):]
        prefix = re.split(r"[.!?。](?=\s)|[;；]", session)[-1]
        if EARLIER.search(prefix) or EARLIER.search(match.group()):
            continue
        if not RECENT_SESSION.search(session) or re.search(r"코스닥", prefix):
            continue
        direction = match.group(1)
        effect = ("외국인 매수세가 이어지는지 보면 지수 흐름에 매수세가 얼마나 힘을 보태는지 가늠할 수 있습니다."
                  if direction == "순매수" else "매도세가 이어지면 시가총액이 큰 종목과 지수에 하방 압력이 커질 수 있습니다.")
        return (
            f"외국인, 장중 {direction}",
            f"장중 보도에서 외국인의 국내 주식 {direction}가 확인됐습니다. {effect}",
        )
    return None


def _currency_issue(article: MarketArticle) -> tuple[str, str] | None:
    if not MARKET.search(article.title) and not re.search(r"환율|외환", article.title):
        return None
    match = FX_MOVE.search(article.excerpt)
    if not match:
        return None
    down = match["direction"] in {"내린", "하락한"}
    level = Decimal(match["level"].replace(",", ""))
    delta = Decimal(match["delta"].replace(",", ""))
    movement = "하락" if down else "상승"
    effect = (
        "원화 강세는 수입 비용을 낮추는 데 도움이 될 수 있지만, 달러 매출을 원화로 환산하는 수출기업에는 부담이 될 수 있습니다."
        if down else
        "원화 약세는 달러 매출의 원화 환산액을 늘릴 수 있지만, 원재료를 수입하는 기업의 비용 부담도 커질 수 있습니다."
    )
    return (
        f"원·달러 환율 {movement}, 업종별 영향은 달라",
        f"외환시장 보도에 따르면 원·달러 환율은 {delta:,}원 {movement}한 {level:,}원에 거래됐습니다. {effect}",
    )


def _listing_issue(article: MarketArticle) -> tuple[str, str] | None:
    if not MARKET.search(article.title) or not re.search(r"기업공개|\bIPO\b|상장", article.title):
        return None
    if not re.search(r"대형", article.title + " " + article.excerpt):
        return None
    if not re.search(r"기업공개|\bIPO\b|상장", article.excerpt) or not re.search(
        r"자금\s*쏠림|매도\s*압력|자금\s*이탈|변동성", article.excerpt
    ):
        return None
    return (
        "대형 상장 앞두고 자금 이동에 주목",
        "관련 보도에서는 대형 기업공개를 앞두고 증시의 자금 이동과 변동성에 주목했습니다. "
        "공모를 위해 기존 주식을 줄이는 움직임이 늘면 단기 매도 압력이 생길 수 있습니다.",
    )


def _rates_issue(article: MarketArticle) -> tuple[str, str] | None:
    if not MARKET.search(article.title) or not re.search(r"금리|통화정책", article.title):
        return None
    match = re.search(r"(?:한국은행|한은|연준).{0,26}(?:기준\s*)?금리를?\s*(인상|인하|동결)", article.excerpt)
    if not match or re.search(r"전망|가능성|예상|기대|할[ \t]+것|할지|여부", article.excerpt[match.end():match.end() + 18]):
        return None
    direction = match.group(1)
    effects = {
        "인상": "금리 인상은 자금 조달 비용에 영향을 줍니다. 비용 부담이 큰 기업과 금리에 민감한 성장주의 반응을 볼 만합니다.",
        "인하": "금리 인하는 차입 비용을 낮출 수 있어 부채 부담이 큰 기업과 성장주의 반응을 살펴볼 만합니다.",
        "동결": "금리가 유지되면 다음 결정에 대한 기대가 관건입니다. 채권금리가 같은 방향으로 움직이는지도 함께 볼 만합니다.",
    }
    return (
        f"기준금리 {direction}, 금리에 민감한 업종에 주목",
        f"보도에 따르면 기준금리가 {direction}됐습니다. {effects[direction]}",
    )


def select_domestic_issues(articles: list[MarketArticle], now: datetime) -> list[dict]:
    """Take at most one sourced event per subject, using the freshest supporting report."""
    articles = sorted(articles, key=lambda article: article.published, reverse=True)
    today = now.astimezone(KST).date()
    subjects = (
        ("업종", _sector_issue),
        ("투자자 수급", _flow_issue),
        ("환율", _currency_issue),
        ("통화정책", _rates_issue),
        ("기업공개", _listing_issue),
    )
    semiconductor_issue = select_semiconductor_issue(articles, now)
    issues = [semiconductor_issue] if semiconductor_issue else []
    seen_urls = {source["url"] for issue in issues for source in issue["sources"]}
    for subject, extract in subjects:
        if subject == "업종" and semiconductor_issue:
            continue
        for article in articles:
            if article.url in seen_urls:
                continue
            if subject in {"투자자 수급", "환율"} and article.published.astimezone(KST).date() != today:
                continue
            event = extract(article)
            if event:
                title, analysis = event
                issues.append({"region": subject, "title": title, "analysis": analysis, "metrics": "",
                               "sources": [{"label": article.publisher, "url": article.url}]})
                seen_urls.add(article.url)
                break
        if len(issues) == 3:
            break
    return issues


def _closing_sector(article: MarketArticle, clauses: list[str], facts: list[str]) -> CloseIssue | None:
    paired_moves = {
        direction for clause in facts if REPRESENTATIVE_CHIPS.search(clause)
        for direction, pattern in CHIP_MOVES.items() if pattern.search(clause)
    }
    # Some reports give a separate closing sentence for each of the two stocks.
    if not paired_moves:
        stock_moves = [
            {direction for direction, pattern in CHIP_MOVES.items()
             if any(re.search(company, clause, re.I) and CLOSE.search(clause) and pattern.search(clause) for clause in facts)}
            for company in ("삼성전자", r"(?:SK\s*)?하이닉스")
        ]
        if stock_moves[0] == stock_moves[1]:
            paired_moves = stock_moves[0]
    names_market_leaders = len(paired_moves) == 1
    if names_market_leaders:
        direction = next(iter(paired_moves))
        industry = "반도체"
        title = f"반도체 대형주 동반 {direction}"
        analysis = (
            f"삼성전자와 SK하이닉스가 함께 {direction}했습니다. "
            f"코스피에서 비중이 큰 두 종목이 같은 방향으로 움직이면서 지수에 {direction} 압력으로 작용했습니다."
        )
    else:
        sector = next((match for clause in facts if (match := SECTOR_MOVE.search(clause))), None)
        if not sector:
            return None
        industry, direction = sector.groups()
        title = f"{industry}주 {direction}"
        analysis = f"마감 보도에 따르면 {industry}주는 {direction} 흐름을 보였습니다."
    drivers = _reported_drivers([clause for clause in clauses if industry in clause], SECTOR_DRIVERS)
    if drivers:
        analysis += f" 관련 보도에서 짚은 배경은 {', '.join(drivers[:2])}입니다."
    return CloseIssue(title, analysis, (article,), len(drivers), industry, names_market_leaders)


def _closing_flow(article: MarketArticle, facts: list[str], sidecar_source: MarketArticle | None) -> CloseIssue | None:
    flow = next((
        match[1] for clause in facts
        if re.search(r"유가증권시장|코스피", clause) and (match := JOINT_FLOW.search(clause))
        and len(set(re.findall(r"순매도|순매수", clause))) == 1
    ), "")
    if not flow:
        return None
    analysis = f"유가증권시장에서 외국인과 기관이 함께 {flow}했습니다."
    sources = (article,)
    if flow == "순매도" and sidecar_source:
        analysis += " 코스피와 코스닥 모두 장중 매도 사이드카가 발동해 프로그램 매도 주문의 효력이 잠시 정지됐습니다."
        if sidecar_source.url != article.url:
            sources += (sidecar_source,)
    return CloseIssue(f"코스피 외국인·기관 동반 {flow}", analysis, sources)


def _closing_currency(article: MarketArticle, clauses: list[str]) -> CloseIssue | None:
    fx = next((match for clause in clauses
               if FX_DAY_CLOSE.search(clause) and "야간" not in clause and (match := FX_MOVE.search(clause))), None)
    if not fx:
        return None
    delta = Decimal(fx["delta"].replace(",", ""))
    level = Decimal(fx["level"].replace(",", ""))
    down = fx["direction"] in {"내린", "하락한"}
    direction = "하락" if down else "상승"
    won_direction = "강세" if down else "약세"
    analysis = f"원·달러 환율은 주간 거래에서 전 거래일보다 {delta:,}원 {direction}한 {level:,}원에 마감해 원화가 {won_direction}를 보였습니다."
    fx_clauses = [clause for clause in clauses if re.search(r"환율", clause)]
    drivers = _reported_drivers(fx_clauses, FX_DRIVERS)
    if drivers:
        analysis += f" 외환시장 보도에서 짚은 배경은 {', '.join(drivers[:2])}입니다."
    return CloseIssue("원·달러 환율 주간 마감", analysis, (article,), len(drivers))


def _sector_background(
    industry: str, reports: list[tuple[MarketArticle, list[str]]], excluded_urls: set[str],
) -> tuple[MarketArticle, list[str]] | None:
    evidence = []
    for article, clauses in reports:
        if article.url in excluded_urls:
            continue
        relevant = [clause for clause in clauses if industry in clause and MARKET.search(clause)]
        if drivers := _reported_drivers(relevant, SECTOR_DRIVERS):
            evidence.append((article, drivers))
    return max(evidence, key=lambda item: (len(item[1]), item[0].published), default=None)


def select_domestic_close_issues(
    articles: list[MarketArticle], close_day: date, index_levels: dict[str, Decimal],
) -> list[dict]:
    """Rank same-session facts by how much sourced context they can support."""
    reports = []
    for article in articles:
        published = article.published.astimezone(KST)
        if published.date() != close_day or published.time() < time(15, 30):
            continue
        clauses = [article.title, *re.split(r"(?<=[.!?。])\s+|…+|\.{2,}", article.excerpt)]
        clauses = [clause for clause in clauses if not OTHER_PERIOD.search(clause)]
        if any(
            Decimal(match["level"].replace(",", "")) != index_levels[match["index"]]
            for clause in clauses if not NON_CLOSING.search(clause)
            for match in INDEX_LEVEL_AT_CLOSE.finditer(clause) if match["index"] in index_levels
        ):
            continue
        reports.append((article, clauses))

    sidecar_source = next((
        article for article, clauses in reports for clause in clauses
        if re.search(r"코스피.{0,20}코스닥|유가증권시장.{0,20}코스닥|양\s*시장", clause)
        and re.search(r"매도\s*사이드카.{0,12}발동", clause)
        and not re.search(r"예상|가능성|우려|요건", clause)
    ), None)
    candidates: dict[str, list[CloseIssue]] = {"업종": [], "투자자 수급": [], "환율": []}
    for article, clauses in reports:
        facts = [clause for clause in clauses if not NON_CLOSING.search(clause)]
        market_close = any(MARKET.search(clause) for clause in facts) and any(CLOSE.search(clause) for clause in facts)
        if market_close:
            if sector := _closing_sector(article, clauses, facts):
                candidates["업종"].append(sector)
            if flow := _closing_flow(article, facts, sidecar_source):
                candidates["투자자 수급"].append(flow)
        if fx := _closing_currency(article, clauses):
            candidates["환율"].append(fx)

    issues = []
    seen_urls: set[str] = set()
    for category, options in candidates.items():
        matching = (option for option in options if option.sources[0].url not in seen_urls)
        best = max(matching, key=lambda option: (option.names_market_leaders, option.detail_count, option.sources[0].published),
                   default=None)
        if best:
            analysis, sources = best.analysis, best.sources
            if best.industry and not best.detail_count:
                background = _sector_background(best.industry, reports, {source.url for source in sources})
                if background:
                    article, drivers = background
                    analysis += f" 별도 보도에서 짚은 시장 배경은 {', '.join(drivers[:2])}입니다."
                    sources += (article,)
            issues.append({"region": category, "title": best.title, "analysis": analysis, "metrics": "",
                           "sources": [{"label": source.publisher, "url": source.url, "date": close_day.isoformat()}
                                       for source in sources]})
            seen_urls.update(source.url for source in sources)
    return issues
