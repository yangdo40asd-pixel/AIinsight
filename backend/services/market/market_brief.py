"""Explain three equity-market flows with fresh, attributable evidence."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal
import re

from backend.adapters.world_market import (
    IndexMove, MarketArticle, fetch_domestic_indices, fetch_domestic_market_news, fetch_world_market,
)
from backend.core.time import KST
from backend.services.market.domestic_market_issues import select_domestic_close_issues, select_domestic_issues
from backend.services.market.semiconductor_issues import COMPANY_RELATION_LABELS, select_semiconductor_issue

LABELS = {"us": "미국", "eu": "유럽", "asia": "아시아·한국"}
WORLD_BRIEF_PROMPT = "세계 증시 브리핑 보여줘"
MARKET_INTENTS = ("market_summary", "market_brief")
MARKET_SOURCE_REQUEST = re.compile(
    r"(?:(?:직전|이전|방금)(?:답변|내용|브리핑)?(?:의)?)?(?:자료|데이터|뉴스|기사)?"
    r"출처(?:는|가|를|도)?(?:뭐야|뭐예요|뭔가요|어디야|어디예요|어딘가요|알려줘|알려주세요|보여줘|보여주세요)?"
)
MARKET_REFRESH_REQUEST = re.compile(
    r"새로고침|다시(?:조회|확인|검색)(?:해줘|해주세요)?"
    r"|(?:더)?(?:최근|최신)(?:자료|데이터|보도|뉴스|시황|정보)(?:는|가|도|로|를|으로)?"
    r"(?:없어|있어|없어요|있어요|없나요|있나요|다시봐줘|다시보여줘|알려줘|보여줘|확인해줘|조회해줘"
    r"|(?:있는지|없는지)(?:확인|조회)(?:해줘|해주세요))"
)
ARTICLE_SESSION_DAY = re.compile(r"(?<!\d)(?:(?P<month>\d{1,2})월\s*)?(?P<day>\d{1,2})일")
SESSION_REPORT = re.compile(r"마감|거래를\s*마쳤|장을\s*마쳤|(?:급락|폭락|하락|상승|급등)\s*(?:했다|했습니다)")
EARLY_SESSION = re.compile(r"장중|개장|장\s*초반|출발|전망|마감\s*앞두")
TECH_STOCK_WEAKNESS = re.compile(r"(?:AI\s*(?:관련주|주식|주)|기술주|반도체주).{0,22}(?:매도세|약세|급락)")
MOVE_UP = re.compile(r"상승|급등|반등|오름세|올랐|강세|폭등")
MOVE_DOWN = re.compile(r"하락|급락|폭락|내렸|약세|떨어졌|낙폭|매도세")
MARKET_DRIVER = re.compile(r"힘입어|영향을\s*받아|영향으로|여파(?:로|에)|등에\s*따라")
SECTOR_LEAD = re.compile(r"(?:상승|하락)세를\s*주도|상승을\s*이끌|낙폭을\s*키")
MARKET_SECTOR = re.compile(r"반도체|기술주|AI\s*(?:투자|관련주|주)|은행주|금융주|자동차주|에너지주|헬스케어|제약주|소비재|(금리|국채|유가|원유|관세|실적|정책|수급|외국인|인플레이션)", re.I)
FORECAST_OR_FUTURES = re.compile(r"지수\s*선물|나스닥\s*선물|S&P\s*500\s*선물|다우\s*선물|개장을\s*앞두|전망된|전망이다|예상된다|가능성이\s*있|에는.*전망")
MARKET_NEWS_LABELS = {"driver": "배경 설명", "background": "배경 보도", "recap": "지수 동향 보도"}
MARKET_TERMS = {
    "us": r"뉴욕\s*증시|미국\s*증시|미\s*증시|나스닥|S&P\s*500|월가|월스트리트",
    "eu": r"유럽\s*(?:증시|개장|마감|주식)|유로스톡스|스톡스\s*600|독일\s*증시|\bDAX\b|\bFTSE(?=\b|\d)",
    "asia": r"아시아\s*(?:주요\s*)?증시|亞\s*증시|일본\s*증시|홍콩\s*증시|닛케이|코스피|항셍|상하이종합|\bAsia(?:오전|마감)?\b",
}
NEWS_LENSES = (
    (r"엔비디아.*(?:실적|매출|가이던스)|(?:실적|매출).*엔비디아",
     "엔비디아 실적에 대한 반응이 AI·반도체주 전반으로 이어지는지 지수와 업종을 나눠 볼 만합니다."),
    (r"채권|국채|금리|연준|ECB|중앙은행",
     "채권금리와 주가가 함께 움직이는지 보면 금리 기대가 증시 전반에 반영되는지 가늠할 수 있습니다."),
    (r"반도체|기술주|AI주|인공지능",
     "반도체·기술주의 움직임이 다른 업종으로 번지는지 보면 지수 변화의 폭을 가늠할 수 있습니다."),
    (r"외국인|수급",
     "외국인 매매 방향과 대형주 흐름을 함께 보면 지수 움직임이 일부 종목에 집중됐는지 살펴볼 수 있습니다."),
    (r"관세|무역|수출",
     "정책 변화에 직접 노출된 수출주와 내수주의 반응이 갈리는지가 관전 포인트입니다."),
    (r"유가|원유|에너지",
     "유가 움직임에 대한 에너지주와 비용에 민감한 업종의 반응을 나눠 볼 필요가 있습니다."),
)


def resolve_market_intent(message: str, *, previous_intent: str = "") -> str | None:
    compact = re.sub(r"[\s?!？！.,]", "", message.lower())
    if re.search(r"관련주|테마주|수혜주|종목추천|종목찾|시장가|첨부|무슨뜻|뜻이뭐|뭐야정의", compact):
        return None
    if re.search(r"(?:세계|글로벌|해외|국내외)(?:주요)?(?:주식|증권)?(?:증시|시장|시황)", compact):
        return "market_brief"
    if market_follow_up_mode(message, previous_intent):
        return previous_intent
    market_request = re.search(
        r"(?:오늘|금일|지금|최신|요즘|최근)(?:의)?(?:국내|한국)?(?:주식|증권)?(?:시장|증시|시황|주식장)"
        r"|^(?:(?:오늘|금일|지금|최신|요즘|최근)(?:의)?)?(?:국내|한국)?(?:주요|핵심)?(?:증권|주식)(?:의)?(?:주요|핵심)?(?:이슈|뉴스|소식)"
        r"|^(?:증시|시장)?시황(?:좀)?(?:알려|보여|정리|분석|어때|요약|$)"
        r"|^(?:국내|한국)(?:증시|시황)(?:좀)?(?:알려|보여|정리|어때|요약|흐름|분위기|$)"
        r"|^(?:오늘|금일)(?:의)?장(?:어때|흐름|상황|요약|마감(?:요약|시황|어때|알려))", compact
    )
    if market_request:
        return "market_summary"
    if previous_intent == "market_summary" and compact in {"다시요약해줘", "세줄로요약해줘"}:
        return "market_summary"
    return None


def market_follow_up_mode(message: str, previous_intent: str) -> str:
    if previous_intent not in MARKET_INTENTS:
        return ""
    compact = re.sub(r"[\s?!？！.,]", "", message.lower())
    if MARKET_SOURCE_REQUEST.fullmatch(compact):
        return "market_sources"
    if MARKET_REFRESH_REQUEST.fullmatch(compact):
        return "market_refresh"
    return ""


def market_sources(brief: dict) -> dict:
    groups = ([{"sources": brief["compactSources"]}] if "compactSources" in brief
              else [brief, *brief.get("issues", [])])
    sources = {
        source["url"]: source for group in groups
        for source in group.get("sources", []) if source.get("url")
    }
    return {
        "title": "직전 브리핑 출처",
        "lead": ("직전 브리핑에 실제로 사용한 지수·보도 링크입니다." if sources
                 else "직전 브리핑에 연결된 출처를 확인할 수 없습니다."),
        "sources": list(sources.values()),
        "issues": [],
        "sourcesOnly": True,
    }


def market_refresh(brief: dict, previous: dict) -> dict:
    same_session = brief.get("sessionDate") and brief["sessionDate"] == previous.get("sessionDate")
    unchanged = all(brief.get(field) == previous.get(field) for field in ("metrics", "sources"))
    previous_issues = []
    for issue in previous.get("issues") or []:
        baseline = dict(issue)
        if "evidenceAnalysis" in baseline:
            baseline["analysis"] = baseline.pop("evidenceAnalysis")
        previous_issues.append(baseline)
    unchanged = unchanged and (brief.get("issues") or []) == previous_issues
    if same_session and unchanged:
        return {**brief, "lead": "다시 조회했습니다. 표시된 거래일 이후의 국내 마감 자료는 아직 확인되지 않았습니다.",
                "compactRepeat": True}
    return brief


def compact_domestic_summary(brief: dict, max_lines: int) -> dict:
    """Summarize verified evidence for an explicit line limit."""
    sources = {source["url"]: source for source in brief.get("sources", []) if source.get("url")}
    lines = [brief["metrics"]] if brief.get("metrics") else []
    for issue in brief.get("issues", []):
        if len(lines) >= max_lines:
            break
        if not issue.get("title"):
            continue
        detail = re.split(r"(?<=[다요])\.\s+|\n", issue.get("analysis") or "", maxsplit=1)[0].strip()
        evidence_detail = re.split(r"(?<=[다요])\.\s+|\n", issue.get("evidenceAnalysis") or "", maxsplit=1)[0].strip()
        if re.search(r"\d[\d,.]*\s*(?:원|%|포인트|억원|조원|억\s*원|조\s*원)", evidence_detail):
            detail = " ".join(filter(None, (evidence_detail, detail)))
        title = f"{issue['region']} · {issue['title']}" if issue.get("region") else issue["title"]
        lines.append(f"{title} — {detail.rstrip('.')}." if detail else title)
        for source in issue.get("sources", []):
            if source.get("url"):
                sources.setdefault(source["url"], source)
    if len(lines) < max_lines and brief.get("lead"):
        lines.append(brief["lead"])
    return {**brief, "compactLines": lines, "compactSources": list(sources.values())}


def _domestic_close_day(moves: list[IndexMove]) -> date | None:
    if any(move.is_open for move in moves):
        return None
    return max((move.session_date for move in moves), default=None)


def build_domestic_summary(moves: list[IndexMove], articles: list[MarketArticle], now: datetime) -> dict:
    close_day = _domestic_close_day(moves)
    if close_day is None:
        issues = select_domestic_issues(articles, now)
        metrics = _describe_moves(moves)[0] if moves else ""
    else:
        moves = [move for move in moves if move.session_date == close_day]
        index_levels = {move.name: move.value for move in moves if move.value is not None}
        issues = select_domestic_close_issues(articles, close_day, index_levels)
        if close_day == now.astimezone(KST).date() and not any(issue["region"] == "업종" for issue in issues):
            session_news = [article for article in articles if article.published.astimezone(KST).date() == close_day]
            if event := select_semiconductor_issue(session_news, now):
                issues.insert(0, event)
        levels = " · ".join(
            f"{move.name} {move.value:,.2f} ({move.change:+.2f}%)"
            if move.value is not None else f"{move.name} {move.change:+.2f}%"
            for move in moves
        )
        metrics = f"{close_day.month}월 {close_day.day}일 마감 — {levels}"
    if not moves and not issues:
        lead = "국내 증시 자료를 불러오지 못했습니다. 잠시 뒤 다시 확인해 주세요."
    elif not issues:
        lead = ("직전 거래일 마감 흐름을 설명할 보도를 확인하지 못했습니다." if close_day
                else "시장 움직임과 직접 연결해 설명할 보도는 아직 확인되지 않았습니다.")
    else:
        lead = ""
    return {
        "lead": lead,
        "metrics": metrics,
        "issues": issues,
        "sources": [{"label": f"{move.name} 지수", "url": move.url} for move in moves],
        "sessionDate": close_day.isoformat() if close_day else None,
        "indexMoves": _market_index_facts(moves),
    }


async def load_domestic_summary() -> dict:
    now = datetime.now(KST)
    moves = await fetch_domestic_indices(now)
    close_day = _domestic_close_day(moves)
    articles = await fetch_domestic_market_news(now, close_day=close_day)
    return build_domestic_summary(moves, articles, now)


def _article_clauses(article: MarketArticle) -> list[str]:
    return re.split(r"(?<=[.!?。])\s+|…+|\.{2,}", article.excerpt)


def _matches_market_session(article: MarketArticle, move: IndexMove, market: re.Pattern) -> bool:
    venue = move.traded_at.tzinfo if move.traded_at else KST
    published_day = article.published.astimezone(venue).date()
    if published_day < move.session_date:
        return False
    opening_only = re.search(r"마감\s*(?:전망|앞두)", article.title) or (
        "마감" not in article.title and re.search(r"개장|장\s*초반|출발", article.title)
    )
    if not move.is_open and opening_only:
        return False
    reported_days = [
        match
        for clause in _article_clauses(article)
        if market.search(clause) and SESSION_REPORT.search(clause) and not EARLY_SESSION.search(clause)
        for match in ARTICLE_SESSION_DAY.finditer(clause)
    ]
    if published_day == move.session_date and not reported_days:
        return True
    return (published_day == move.session_date or not move.is_open) and any(
        int(match["day"]) == move.session_date.day
        and (not match["month"] or int(match["month"]) == move.session_date.month)
        for match in reported_days
    )


def _select_article(
    region: str, articles: list[MarketArticle], used: set[str], moves: list[IndexMove],
) -> tuple[MarketArticle, str, str] | None:
    market = re.compile(MARKET_TERMS[region], re.I)
    latest = max(moves, key=lambda move: (move.session_date, move.is_open), default=None)
    candidates = []
    for article in articles:
        if article.url in used or len(article.title) > 150:
            continue
        has_market = bool(market.search(article.title))
        us_earnings = region == "us" and bool(re.search(
            r"엔비디아.*(?:실적|매출|가이던스).*(?:상회|예상|발표)|AI 관련 매도세", article.title
        ))
        if latest and not _matches_market_session(article, latest, market):
            continue
        reason = _reported_market_reason(article, market, moves)
        if reason:
            candidates.append((12, article.published, article, reason, "driver"))
            continue
        news = _news_copy(article, region)
        if news and not FORECAST_OR_FUTURES.search(article.title):
            candidates.append((7 if us_earnings else 8, article.published, article, news, "background"))
            continue
        if not has_market or FORECAST_OR_FUTURES.search(article.title) or article.title.endswith(("...", "…")):
            continue
        driver = any(re.search(pattern, article.title, re.I) for pattern, _ in NEWS_LENSES)
        if driver and not EARLY_SESSION.search(article.title):
            candidates.append((5, article.published, article, f"같은 거래일에 ‘{article.title}’ 관련 보도가 나왔습니다. 지수 변화와의 직접적인 연결은 확인하기 어렵습니다.", "background"))
        elif latest and _matches_move_direction(article.title, moves) and re.search(r"마감|동반|일제히", article.title):
            candidates.append((3, article.published, article, "", "recap"))
    return max(candidates, key=lambda item: item[:2])[2:] if candidates else None


def _matches_move_direction(text: str, moves: list[IndexMove]) -> bool:
    positive, negative = MOVE_UP.search(text), MOVE_DOWN.search(text)
    return bool((positive and any(move.change > 0 for move in moves))
                or (negative and any(move.change < 0 for move in moves)))


def _reported_market_reason(article: MarketArticle, market: re.Pattern, moves: list[IndexMove]) -> str:
    if not moves or FORECAST_OR_FUTURES.search(article.title):
        return ""
    # Match the trading state of the region's latest data; an opening move is
    # not a reason for the close and a later article must date the old session.
    latest = max(moves, key=lambda move: (move.session_date, move.is_open))
    comparable = [move for move in moves if (move.session_date, move.is_open) == (latest.session_date, latest.is_open)]
    for sentence in re.split(r"(?<=[.!?。])\s+", article.excerpt):
        sentence = sentence.strip()
        if not 18 <= len(sentence) <= 190 or not re.search(r"[다요][.!]$", sentence):
            continue
        if connector := MARKET_DRIVER.search(sentence):
            driver, outcome = sentence[:connector.start()], sentence[connector.end():]
            outcome = re.split(r",|[고며]\s+", outcome, maxsplit=1)[0]
        elif SECTOR_LEAD.search(sentence):
            driver = outcome = sentence
        else:
            continue
        if (not market.search(outcome) or not MARKET_SECTOR.search(driver)
                or not _matches_move_direction(outcome, comparable) or FORECAST_OR_FUTURES.search(sentence)
                or (not latest.is_open and EARLY_SESSION.search(outcome))):
            continue
        if any(int(match['day']) != latest.session_date.day
               or (match['month'] and int(match['month']) != latest.session_date.month)
               for match in ARTICLE_SESSION_DAY.finditer(sentence)):
            continue
        return f"{article.publisher}는 다음과 같이 시장 움직임을 설명했습니다. {sentence}"
    return ""


def _flow_title(moves: list[IndexMove]) -> str:
    if not moves:
        return "확인된 지수 자료 부족"
    if len(moves) == 1:
        change = moves[0].change
        direction = "상승" if change > 0 else "하락" if change < 0 else "보합"
        return f"{moves[0].name} {direction}"
    if len({(move.session_date, move.is_open) for move in moves}) > 1:
        return "장중 흐름과 최근 마감" if any(move.is_open for move in moves) else "시장별 최근 마감 흐름"
    if all(move.change < 0 for move in moves):
        weakest = min(moves, key=lambda move: move.change)
        return f"지수 동반 하락, {weakest.name} 낙폭 가장 커"
    if all(move.change > 0 for move in moves):
        strongest = max(moves, key=lambda move: move.change)
        return f"지수 동반 상승, {strongest.name} 상승 폭 가장 커"
    if all(move.change == 0 for move in moves):
        return "주요 지수 보합"
    return "지수별 방향이 엇갈림"


def _describe_moves(moves: list[IndexMove]) -> tuple[str, str]:
    if not moves:
        return "최근 거래의 지수 등락을 확인할 수 없습니다.", ""
    groups = defaultdict(list)
    for move in moves:
        groups[move.session_date, move.is_open].append(move)
    lines = []
    for (session_day, is_open), group in sorted(groups.items(), reverse=True):
        label = "장중" if is_open else f"{session_day.month}월 {session_day.day}일 마감"
        changes = " · ".join(
            f"{move.name} {move.change:+.2f}%" if move.change else f"{move.name} 0.00%"
            for move in group
        )
        lines.append(f"{label} — {changes}")
    if len(groups) > 1:
        return "\n".join(lines), "시장별 거래 시점이 달라 같은 장의 등락으로 직접 비교하기 어렵습니다."
    if len(moves) < 2:
        return "\n".join(lines), "한 지수만 확인돼 이 지역 증시 전체로 해석하기는 어렵습니다."
    strongest = max(moves, key=lambda move: move.change)
    weakest = min(moves, key=lambda move: move.change)
    gap = strongest.change - weakest.change
    if gap >= Decimal("0.30"):
        if strongest.change < 0:
            observation = f"{weakest.name}의 낙폭이 {strongest.name}보다 {gap:.2f}%p 컸습니다."
        elif weakest.change > 0:
            observation = f"{strongest.name}의 상승 폭이 {weakest.name}보다 {gap:.2f}%p 컸습니다."
        else:
            observation = f"두 지수의 등락률 차이는 {gap:.2f}%p입니다."
    else:
        observation = f"지수 간 등락률 차이는 최대 {gap:.2f}%p로 서로 비슷한 흐름이었습니다."
    return "\n".join(lines), observation


def _market_index_facts(moves: list[IndexMove]) -> list[dict]:
    return [
        {
            "name": move.name,
            "sessionDate": move.session_date.isoformat(),
            "state": "open" if move.is_open else "closed",
            "changePct": str(move.change),
            "value": str(move.value) if move.value is not None else None,
        }
        for move in moves
    ]


def _news_copy(article: MarketArticle, region: str) -> str:
    title = article.title
    if (region == "us" and "엔비디아" in title and re.search(r"실적|매출", title)
            and re.search(r"예상.*상회|예상을 웃돌|예상을 넘|실적 서프라이즈|실적, 예상치를 상회", title)):
        if re.search(r"4분기.{0,25}(?:매출|실적).{0,40}(?:상회|웃돌)", article.excerpt):
            return "엔비디아는 시장 예상을 웃돈 실적과 함께, 컨센서스보다 높은 다음 분기 매출 전망을 제시한 것으로 보도됐습니다."
        return "엔비디아 실적이 시장 예상을 웃돌았다는 보도가 나왔습니다."
    opening_story = re.search(r"유럽\s*개장", title) and re.search(r"하락세 출발|상승세 출발", title)
    if region == "eu" and opening_story:
        direction = "하락" if "하락세 출발" in title else "상승"
        return f"최근 유럽 개장 보도에서도 주요 지수가 {direction}세로 출발했다고 전했습니다."
    if region == "us" and any(
        re.search(MARKET_TERMS["us"], clause) and TECH_STOCK_WEAKNESS.search(clause)
        and SESSION_REPORT.search(clause) and not EARLY_SESSION.search(clause)
        for clause in _article_clauses(article)
    ):
        return "미국 증시 보도는 기술주 약세가 두드러졌다고 전했습니다."
    if region == "asia" and any(
        re.search(MARKET_TERMS["asia"], clause) and TECH_STOCK_WEAKNESS.search(clause)
        and re.search(r"미국|뉴욕\s*증시|美", clause) and re.search(r"여파|영향|부담|압박", clause)
        for clause in _article_clauses(article)
    ):
        return "아시아 증시 보도는 앞선 미국 기술주 약세가 현지 투자심리에 부담을 줬다고 설명했습니다."
    if region == "asia" and "코스피" in title:
        level = re.search(r"\b([1-9][\d,]{2,6})\s*선 아래(?:에서)? 마감", article.excerpt)
        if level:
            number = int(level.group(1).replace(",", ""))
            return f"앞선 거래에서 코스피가 {number:,}선을 밑돌아 마감했다는 보도가 나왔습니다."
    return ""


def build_market_brief(
    regions: dict[str, list[IndexMove]], articles: list[MarketArticle],
) -> dict:
    issues = []
    used = set()
    for key, region in LABELS.items():
        moves = regions.get(key, [])
        selected = _select_article(key, articles, used, moves)
        metrics, observation = _describe_moves(moves)
        news, watch = "", ""
        sources = [
            {"label": f"{move.name} 지수", "url": move.url}
            for move in moves
        ]
        if selected:
            article, news, kind = selected
            used.add(article.url)
            if kind == "background" and "직접적인 연결" not in news and moves:
                news += " 이 보도만으로 지수 등락의 원인을 단정하기는 어렵습니다."
            if news:
                watch = next((note for pattern, note in NEWS_LENSES if re.search(pattern, news, re.I)), "")
            sources.append({
                "label": f"{MARKET_NEWS_LABELS[kind]} · {article.publisher}",
                "url": article.url,
                "date": article.published.astimezone(KST).date().isoformat(),
            })
        if not news and moves:
            observation = observation or "확인한 자료는 지수 움직임까지입니다."
        issues.append({
            "region": region,
            "title": _flow_title(moves) if moves else "관련 뉴스" if selected else "확인된 자료 부족",
            "metrics": metrics,
            "analysis": " ".join(part for part in (observation, news, watch) if part),
            "sources": sources,
            "evidenceLevel": selected[2] if selected else "index_only" if moves else "unavailable",
            "indexMoves": _market_index_facts(moves),
            "reportedContext": news,
        })
    checked = [move for moves in regions.values() for move in moves]
    if not any(issue["sources"] for issue in issues):
        lead = "세계 증시 자료를 불러오지 못했습니다. 잠시 뒤 다시 확인해 주세요."
    elif all(len(regions.get(key, [])) >= 2 for key in LABELS) and all(move.change < 0 for move in checked):
        lead = "최근 확인한 주요 지수가 세 지역에서 모두 하락했습니다. 지역별로 낙폭이 큰 시장과 주목할 이슈를 살펴봤습니다."
    elif all(len(regions.get(key, [])) >= 2 for key in LABELS) and all(move.change > 0 for move in checked):
        lead = "최근 확인한 주요 지수가 세 지역에서 모두 상승했습니다. 지역별로 상승 폭과 주목할 이슈를 살펴봤습니다."
    else:
        lead = ""
    if checked and not any(issue["evidenceLevel"] == "driver" for issue in issues):
        lead = "최근 거래의 지수 흐름을 정리했습니다. 이번 등락을 직접 설명할 보도는 확보하지 못했습니다."
        if any(issue["evidenceLevel"] == "background" for issue in issues):
            lead += " 관련 배경 보도는 해당 권역에서 확인할 수 있습니다."
    elif any(issue["evidenceLevel"] in {"recap", "index_only"} for issue in issues):
        lead = " ".join(filter(None, (lead, "직접 연결된 보도를 확인한 권역을 중심으로 배경을 설명하고, 나머지는 지수 흐름을 정리했습니다.")))
    return {"lead": lead, "issues": issues}


def market_brief_text(brief: dict) -> str:
    if "compactLines" in brief:
        return "\n".join(brief["compactLines"])
    sections = [brief["lead"], brief.get("metrics", "")]
    if brief.get("sourcesOnly"):
        sections.extend(f"{source['label']} — {source['url']}" for source in brief["sources"])
    for issue in (() if brief.get("compactRepeat") else brief["issues"]):
        lines = [f"{issue['region']} · {issue['title']}", issue["metrics"], issue["analysis"]]
        for company in issue.get("companyAssessments", []):
            relation = COMPANY_RELATION_LABELS[company["status"]]
            lines.append(f"{relation} · {company['name']} · {company['reason']}")
        sections.append("\n".join(filter(None, lines)))
    return "\n\n".join(filter(None, sections))


async def load_market_brief() -> dict:
    regions, articles = await fetch_world_market(datetime.now(KST))
    return build_market_brief(regions, articles)
