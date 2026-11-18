"""Turn recent Korean market reports into sourced issue cards."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
import re

from backend.adapters.world_market import MarketArticle
from backend.services.conversation_history import KST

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
    issues, seen_urls = [], set()
    for subject, extract in subjects:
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
