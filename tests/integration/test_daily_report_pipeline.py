import asyncio
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch

from backend.adapters.world_market import HBM_NEWS_QUERIES, IndexMove, MarketArticle, MarketNewsBatch, fetch_market_news
from backend.report_worker import run_due_report
from backend.core.time import KST
from backend.services.reporting.daily_report import ReportCollectionError, build_daily_report
from db.daily_reports import DailyReportStore


CUTOFF = datetime(2026, 11, 20, 16, tzinfo=KST)
REPORT_ID = "2026-11-20-semiconductor"
INDICES = [
    IndexMove("코스피", Decimal("1.2"), CUTOFF.date(), False, "https://example.com/kospi"),
    IndexMove("코스닥", Decimal("-0.2"), CUTOFF.date(), False, "https://example.com/kosdaq"),
]
NEWS = MarketNewsBatch([
    MarketArticle("삼성전자, HBM4 양산 출하", "", "검수 매체 1", CUTOFF, "https://example.com/first"),
    MarketArticle("삼성전자가 HBM4 양산 시작", "", "검수 매체 2", CUTOFF, "https://example.com/second"),
])


class DailyReportPipelineTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "reports.sqlite3"
        self.store = DailyReportStore(self.path)

    async def test_empty_news_response_is_distinct_from_a_failed_request(self):
        with patch("backend.adapters.world_market._fetch_json_async", AsyncMock(side_effect=[{"items": []}, None])):
            news = await fetch_market_news(CUTOFF, HBM_NEWS_QUERIES)
        self.assertEqual(news.articles, [])
        self.assertEqual(news.failed_queries, HBM_NEWS_QUERIES[1:])
        with self.assertRaisesRegex(ReportCollectionError, "insufficient_news_coverage"):
            build_daily_report(CUTOFF, INDICES, news)
        self.assertEqual(build_daily_report(CUTOFF, INDICES, MarketNewsBatch([]))["issues"], [])

    async def test_weekends_before_close_and_previous_day_are_not_published(self):
        previous_indices = [IndexMove("코스피", Decimal("1"), CUTOFF.date() - timedelta(days=1), False, "https://example.com/kospi")]
        with (
            patch("backend.report_worker.fetch_domestic_indices", AsyncMock(return_value=previous_indices)) as indices,
            patch("backend.report_worker.fetch_market_news", AsyncMock()) as news,
        ):
            self.assertEqual(await run_due_report(self.store, CUTOFF - timedelta(minutes=1)), "not_due")
            self.assertEqual(await run_due_report(self.store, CUTOFF + timedelta(days=1)), "not_due")
            self.assertEqual(await run_due_report(self.store, CUTOFF), "collection_failed")
        indices.assert_awaited_once()
        news.assert_not_awaited()
        self.assertEqual(self.store.recent_runs()[0]["last_error"], "market_close_unconfirmed")
        self.assertEqual(self.store.list_inbox(), [])

    async def test_same_day_concurrent_and_restarted_runs_publish_one_report(self):
        with (
            patch("backend.report_worker.fetch_domestic_indices", AsyncMock(return_value=INDICES)) as indices,
            patch("backend.report_worker.fetch_market_news", AsyncMock(return_value=NEWS)) as news,
        ):
            await asyncio.gather(run_due_report(self.store, CUTOFF), run_due_report(DailyReportStore(self.path), CUTOFF))
            self.assertEqual(await run_due_report(DailyReportStore(self.path), CUTOFF + timedelta(hours=1)), "delivered")
        indices.assert_awaited_once()
        news.assert_awaited_once()
        report, = DailyReportStore(self.path).list_inbox()
        self.assertEqual(report["id"], REPORT_ID)
        self.assertEqual(report["indices"][0]["change"], "+1.20%")
        issue, = report["issues"]
        self.assertEqual(len(issue["sources"]), 2)
        self.assertEqual({item["status"] for item in issue["companyAssessments"]}, {"direct", "indirect", "hold"})
        self.assertEqual(report["deliveredAt"], CUTOFF.isoformat())

    async def test_delivery_failure_retries_saved_report_without_collecting_again(self):
        with (
            patch("backend.report_worker.fetch_domestic_indices", AsyncMock(return_value=INDICES)) as indices,
            patch("backend.report_worker.fetch_market_news", AsyncMock(return_value=NEWS)) as news,
        ):
            with patch.object(self.store, "publish_to_inbox", side_effect=OSError("simulated inbox error")):
                with self.assertLogs("backend.report_worker", level="ERROR"):
                    self.assertEqual(await run_due_report(self.store, CUTOFF), "delivery_failed")
            self.assertEqual(self.store.list_inbox(), [])
            self.assertEqual(self.store.recent_runs()[0]["last_error"], "inbox_write_failed")
            self.assertEqual(await run_due_report(DailyReportStore(self.path), CUTOFF + timedelta(minutes=1)), "delivered")
        indices.assert_awaited_once()
        news.assert_awaited_once()
        report, = self.store.list_inbox()
        self.assertEqual(report["cutoff"], CUTOFF.isoformat())
        self.assertEqual(report["deliveredAt"], (CUTOFF + timedelta(minutes=1)).isoformat())

    async def test_partial_collection_publishes_only_when_it_has_an_issue(self):
        batch = MarketNewsBatch(NEWS.articles, HBM_NEWS_QUERIES[1:])
        report = build_daily_report(CUTOFF, INDICES, batch)
        self.assertEqual(report["coverage"], "partial")
        self.assertEqual(report["failedQueries"], list(HBM_NEWS_QUERIES[1:]))
        with self.assertRaises(ReportCollectionError):
            build_daily_report(CUTOFF, INDICES, MarketNewsBatch(NEWS.articles, HBM_NEWS_QUERIES))

    async def test_expired_collection_claim_cannot_replace_new_result(self):
        later = CUTOFF + timedelta(minutes=16)
        self.assertTrue(self.store.claim(REPORT_ID, "prior", CUTOFF, 900))
        self.assertFalse(self.store.claim(REPORT_ID, "early", CUTOFF + timedelta(minutes=5), 900))
        self.assertTrue(self.store.claim(REPORT_ID, "new", later, 900))
        self.assertFalse(self.store.save(build_daily_report(CUTOFF, INDICES, NEWS), "prior"))
        self.assertTrue(self.store.save(build_daily_report(later, INDICES, NEWS), "new"))
        self.store.publish_to_inbox(REPORT_ID, later)
        self.assertEqual(self.store.list_inbox()[0]["cutoff"], later.isoformat())
