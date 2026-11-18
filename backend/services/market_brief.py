"""Explain three equity-market flows with fresh, attributable evidence."""
from __future__ import annotations

import asyncio
from collections import defaultdict
from datetime import datetime
from decimal import Decimal
import re

from backend.adapters.world_market import (
    IndexMove, MarketArticle, fetch_domestic_indices, fetch_domestic_market_news, fetch_world_market,
)
from backend.services.conversation_history import KST
from backend.services.domestic_market_issues import select_domestic_issues

LABELS = {"us": "미국", "eu": "유럽", "asia": "아시아·한국"}
WORLD_BRIEF_PROMPT = "세계 증시 브리핑 보여줘"
MARKET_INTENTS = ("market_summary", "market_brief")
MARKET_TERMS = {
    "us": r"뉴욕\s*증시|미국\s*증시|미\s*증시|나스닥|S&P\s*500|월가|월스트리트",
    "eu": r"유럽\s*(?:증시|개장|마감|주식)|유로스톡스|독일\s*증시|\bDAX\b|\bFTSE\b",
    "asia": r"아시아\s*증시|일본\s*증시|닛케이|코스피|항셍|상하이종합|\bAsia(?:오전|마감)?\b",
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
    market_request = re.search(
        r"(?:오늘|금일|지금|최신)(?:의)?(?:국내|한국)?(?:주식|증권)?(?:시장|증시|시황|주식장)"
        r"|^(?:(?:오늘|금일|지금|최신)(?:의)?)?(?:국내|한국)?(?:주요|핵심)?(?:증권|주식)(?:의)?(?:주요|핵심)?(?:이슈|뉴스|소식)"
        r"|^(?:증시|시장)?시황(?:좀)?(?:알려|보여|정리|분석|어때|요약|$)"
        r"|^(?:국내|한국)(?:증시|시황)(?:좀)?(?:알려|보여|정리|어때|요약|$)"
        r"|^(?:오늘|금일)(?:의)?장(?:어때|흐름|상황|요약)", compact
    )
    if market_request:
        return "market_summary"
    if previous_intent in MARKET_INTENTS and compact in {"새로고침", "더최근자료없어", "최신자료로다시봐줘"}:
        return previous_intent
    if previous_intent == "market_summary" and compact in {"다시요약해줘", "세줄로요약해줘"}:
        return "market_summary"
    return None


def build_domestic_summary(moves: list[IndexMove], articles: list[MarketArticle], now: datetime) -> dict:
    issues = select_domestic_issues(articles, now)
    if not moves and not issues:
        lead = "국내 증시 자료를 불러오지 못했습니다. 잠시 뒤 다시 확인해 주세요."
    elif not issues:
        lead = "시장 움직임과 직접 연결해 설명할 보도는 아직 확인되지 않았습니다."
    else:
        lead = ""
    return {
        "lead": lead,
        "metrics": _describe_moves(moves)[0] if moves else "",
        "issues": issues,
        "sources": [{"label": f"{move.name} 지수", "url": move.url} for move in moves],
    }


async def load_domestic_summary() -> dict:
    now = datetime.now(KST)
    moves, articles = await asyncio.gather(fetch_domestic_indices(now), fetch_domestic_market_news(now))
    return build_domestic_summary(moves, articles, now)


def _select_article(region: str, articles: list[MarketArticle], used: set[str]) -> MarketArticle | None:
    market = re.compile(MARKET_TERMS[region], re.I)
    candidates = []
    for article in articles:
        if article.url in used or len(article.title) > 150 or article.title.endswith(("...", "…")):
            continue
        has_market = bool(market.search(article.title))
        us_earnings = region == "us" and bool(re.search(
            r"엔비디아.*(?:실적|매출|가이던스).*(?:상회|예상|발표)|AI 관련 매도세", article.title
        ))
        if not has_market and not us_earnings:
            continue
        driver = any(re.search(pattern, article.title, re.I) for pattern, _ in NEWS_LENSES)
        # Prefer a catalyst or a broad session recap over tangential mentions.
        recap = bool(re.search(r"마감|개장|동반|일제히", article.title))
        score = 3 * has_market + 4 * us_earnings + 2 * driver + recap
        candidates.append((score, article.published, article))
    return max(candidates, key=lambda item: item[:2])[2] if candidates else None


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
    for (_, is_open), group in sorted(groups.items(), reverse=True):
        label = "장중" if is_open else "최근 마감" if len(groups) == 1 else "마감 거래"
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


def _news_copy(article: MarketArticle) -> str:
    title = article.title
    if ("엔비디아" in title and re.search(r"실적|매출", title)
            and re.search(r"예상.*상회|예상을 웃돌|예상을 넘|실적 서프라이즈|실적, 예상치를 상회", title)):
        if re.search(r"4분기.{0,25}(?:매출|실적).{0,40}(?:상회|웃돌)", article.excerpt):
            return "엔비디아는 시장 예상을 웃돈 실적과 함께, 컨센서스보다 높은 다음 분기 매출 전망을 제시한 것으로 보도됐습니다."
        return "엔비디아 실적이 시장 예상을 웃돌았다는 보도가 나왔습니다."
    opening_story = re.search(r"유럽\s*개장", title) and re.search(r"하락세 출발|상승세 출발", title)
    if opening_story:
        direction = "하락" if "하락세 출발" in title else "상승"
        return f"최근 유럽 개장 보도에서도 주요 지수가 {direction}세로 출발했다고 전했습니다."
    if "코스피" in title:
        level = re.search(r"\b([1-9][\d,]{2,6})\s*선 아래(?:에서)? 마감", article.excerpt)
        if level:
            number = int(level.group(1).replace(",", ""))
            return f"앞선 거래에서 코스피가 {number:,}선을 밑돌아 마감했다는 보도가 나왔습니다."
    return f"{article.publisher} 보도에서는 ‘{title}’을 다뤘습니다."


def build_market_brief(
    regions: dict[str, list[IndexMove]], articles: list[MarketArticle],
) -> dict:
    issues = []
    used = set()
    for key, region in LABELS.items():
        moves = regions.get(key, [])
        article = _select_article(key, articles, used)
        metrics, observation = _describe_moves(moves)
        news, watch = "", ""
        sources = [
            {"label": f"{move.name} 지수", "url": move.url}
            for move in moves
        ]
        if article:
            used.add(article.url)
            news = _news_copy(article)
            watch = next((note for pattern, note in NEWS_LENSES if re.search(pattern, article.title, re.I)), "")
            sources.append({"label": article.publisher, "url": article.url})
        if not news and moves:
            news = "이번 흐름을 설명할 만한 관련 보도는 확인되지 않았습니다."
        issues.append({
            "region": region,
            "title": _flow_title(moves) if moves else "관련 뉴스" if article else "확인된 자료 부족",
            "metrics": metrics,
            "analysis": " ".join(part for part in (observation, news, watch) if part),
            "sources": sources,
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
    return {"lead": lead, "issues": issues}


def market_brief_text(brief: dict) -> str:
    return "\n\n".join(filter(None, [
        brief["lead"],
        brief.get("metrics", ""),
        *("\n".join(filter(None, (f"{item['region']} · {item['title']}", item["metrics"], item["analysis"])))
          for item in brief["issues"]),
    ]))


async def load_market_brief() -> dict:
    regions, articles = await fetch_world_market(datetime.now(KST))
    return build_market_brief(regions, articles)
