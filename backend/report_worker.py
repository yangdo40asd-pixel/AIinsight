"""Run the after-close report without a browser or a chat session."""
import argparse
import asyncio
from datetime import datetime, time
import json
import logging
import sqlite3
from uuid import uuid4

from backend.adapters.world_market import HBM_NEWS_QUERIES, fetch_domestic_indices, fetch_market_news
from backend.config import daily_report_path, load_project_environment
from backend.core.time import KST
from backend.services.reporting.daily_report import REPORT_THEME, ReportCollectionError, build_daily_report
from db.daily_reports import DailyReportStore


START_AFTER = time(16, 0)
RETRY_SECONDS = 15 * 60
POLL_SECONDS = 60
logger = logging.getLogger(__name__)


async def deliver_pending_reports(store: DailyReportStore, now: datetime) -> None:
    for report_id in await asyncio.to_thread(store.pending_delivery):
        try:
            await asyncio.to_thread(store.publish_to_inbox, report_id, now)
        except (sqlite3.Error, OSError):
            logger.exception("Report inbox delivery failed for %s", report_id)
            await asyncio.to_thread(store.delivery_failed, report_id)


async def run_due_report(store: DailyReportStore, now: datetime) -> str:
    now = now.astimezone(KST)
    await deliver_pending_reports(store, now)
    if now.weekday() >= 5 or now.time() < START_AFTER:
        return "not_due"

    report_id = f"{now.date().isoformat()}-{REPORT_THEME}"
    claim = uuid4().hex
    if not await asyncio.to_thread(store.claim, report_id, claim, now, RETRY_SECONDS):
        return await asyncio.to_thread(store.state, report_id) or "not_due"

    try:
        moves = await fetch_domestic_indices(now)
        if not any(move.name == "코스피" and move.session_date == now.date() and not move.is_open for move in moves):
            raise ReportCollectionError("market_close_unconfirmed")
        news = await fetch_market_news(now, HBM_NEWS_QUERIES)
        report = build_daily_report(now, moves, news)
    except ReportCollectionError as exc:
        await asyncio.to_thread(store.collection_failed, report_id, claim, str(exc))
        return "collection_failed"
    except Exception:
        logger.exception("Report collection failed for %s", report_id)
        await asyncio.to_thread(store.collection_failed, report_id, claim, "collection_exception")
        return "collection_failed"

    if await asyncio.to_thread(store.save, report, claim):
        await deliver_pending_reports(store, now)
    return await asyncio.to_thread(store.state, report_id) or "not_due"


async def watch_reports(store: DailyReportStore, interval: float = POLL_SECONDS) -> None:
    while True:
        try:
            await run_due_report(store, datetime.now(KST))
        except (sqlite3.Error, OSError):
            logger.exception("Report store unavailable. Waiting for the next check.")
        await asyncio.sleep(interval)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_mutually_exclusive_group()
    commands.add_argument("--once", action="store_true", help="check for a due report once (default)")
    commands.add_argument("--watch", action="store_true", help="keep checking on the scheduled interval")
    commands.add_argument("--status", action="store_true", help="show recent runs and delivery states")
    args = parser.parse_args()
    load_project_environment()
    store = DailyReportStore(daily_report_path())
    if args.status:
        print(json.dumps(store.recent_runs(), ensure_ascii=False, indent=2))
        return 0
    if args.watch:
        try:
            asyncio.run(watch_reports(store))
        except KeyboardInterrupt:
            pass
        return 0
    state = asyncio.run(run_due_report(store, datetime.now(KST)))
    print(state)
    return 1 if state in {"collection_failed", "delivery_failed"} else 0


if __name__ == "__main__":
    raise SystemExit(main())
