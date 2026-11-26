"""Build an evidence-backed, browser-independent Korean equity report."""
from datetime import datetime, timedelta
from itertools import islice

from backend.adapters.world_market import HBM_NEWS_QUERIES, IndexMove, MarketNewsBatch
from backend.core.time import KST
from backend.services.market.semiconductor_issues import build_semiconductor_issue, collect_semiconductor_events


REPORT_THEME = "semiconductor"


class ReportCollectionError(ValueError):
    """The collection is too incomplete to publish an absence of evidence."""


def build_daily_report(cutoff: datetime, moves: list[IndexMove], news: MarketNewsBatch) -> dict:
    cutoff = cutoff.astimezone(KST)
    trading_day = cutoff.date()
    closed = {move.name: move for move in moves if move.session_date == trading_day and not move.is_open}
    if "코스피" not in closed:
        raise ReportCollectionError("market_close_unconfirmed")

    issues = [
        build_semiconductor_issue(event, articles)
        for event, articles in islice(collect_semiconductor_events(news.articles, cutoff).items(), 3)
    ]
    if len(news.failed_queries) == len(HBM_NEWS_QUERIES) or (news.failed_queries and not issues):
        raise ReportCollectionError("insufficient_news_coverage")

    return {
        "id": f"{trading_day.isoformat()}-{REPORT_THEME}",
        "title": "반도체 마감 리포트",
        "theme": REPORT_THEME,
        "collectionScope": "HBM4·HBM4E 양산 또는 샘플 출하",
        "tradingDate": trading_day.isoformat(),
        "windowStart": (cutoff - timedelta(hours=36)).isoformat(),
        "cutoff": cutoff.isoformat(),
        "coverage": "partial" if news.failed_queries or "코스닥" not in closed else "complete",
        "failedQueries": list(news.failed_queries),
        "indices": [{"name": move.name, "change": f"{move.change:+.2f}%", "url": move.url} for move in closed.values()],
        "issues": issues,
    }
