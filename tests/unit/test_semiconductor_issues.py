from dataclasses import replace
from datetime import datetime, timedelta
import unittest

from backend.adapters.semiconductor_business_sources import HBM_BUSINESS_SOURCES
from backend.adapters.world_market import MarketArticle
from backend.core.time import KST
from backend.services.market.semiconductor_issues import (
    assess_semiconductor_companies,
    collect_semiconductor_events,
    select_semiconductor_issue,
)


NOW = datetime(2026, 11, 20, 16, 0, tzinfo=KST)


def news(title, slug, excerpt="", *, posted=NOW):
    return MarketArticle(title, excerpt, f"검사용 매체 {slug}", posted, f"https://example.com/{slug}")


class SemiconductorIssueTests(unittest.TestCase):
    def test_group_reports_on_same_milestone_and_keep_distinct_links(self):
        first = news("삼성전자, HBM4 양산 출하", "first", posted=NOW - timedelta(minutes=8))
        second = news("[증시] 삼성전자가 HBM 4 양산을 시작", "second")
        # Naver search can return different excerpts for the same article URL.
        duplicate = replace(second, excerpt="동일 기사 URL의 다른 발췌입니다.")
        sources = [first, second, duplicate]
        issue = select_semiconductor_issue(sources, NOW)
        self.assertEqual(len(collect_semiconductor_events(sources, NOW)), 1)
        self.assertEqual([source["url"] for source in issue["sources"]], [second.url, first.url])
        self.assertEqual(issue["event"]["firstPublishedAt"], first.published.isoformat())
        self.assertEqual(issue["event"]["id"], select_semiconductor_issue(list(reversed(sources)), NOW)["event"]["id"])

    def test_issuer_product_and_milestone_remain_distinct(self):
        articles = [
            news("삼성전자, HBM4 양산 시작", "samsung-production"),
            news("삼성전자, HBM4 샘플 출하", "samsung-sampling"),
            news("삼성전자, HBM4E 샘플 공급", "samsung-next"),
            news("SK하이닉스, HBM4 양산 시작", "hynix-production"),
        ]
        self.assertEqual(len(collect_semiconductor_events(articles, NOW)), 4)

    def test_forecast_negation_ambiguous_subject_and_stale_news_are_excluded(self):
        articles = [
            news("삼성전자, HBM4 양산 시작 예정", "forecast"),
            news("삼성전자, SK하이닉스 HBM4 양산 시작에 긴장", "other-company"),
            news("삼성전자 HBM4E 샘플 공급용 소재", "different-action"),
            news("삼성전자, HBM4E 샘플 출하 차질", "delay"),
            news("SK하이닉스, HBM4 양산 시작", "excerpt-conflict", "HBM4 양산 시작 여부는 아직 확인되지 않았다."),
            news("SK하이닉스, HBM4 양산 시작", "stale", posted=NOW - timedelta(hours=37)),
            news("SK하이닉스, HBM4 양산 시작", "future", posted=NOW + timedelta(minutes=1)),
        ]
        self.assertIsNone(select_semiconductor_issue(articles, NOW))

    def test_event_company_proof_distinguishes_product_equipment_ownership_and_peer(self):
        article = news("삼성전자, HBM4 양산 시작", "samsung")
        event = next(iter(collect_semiconductor_events([article], NOW)))
        by_id = {company["companyId"]: company for company in assess_semiconductor_companies(event)}
        self.assertEqual({company: row["status"] for company, row in by_id.items()}, {
            "samsung-elec": "direct", "hanmi-semi": "indirect", "samsung-cnt": "indirect", "sk-hynix": "hold",
        })
        self.assertIn("납품 여부", by_id["hanmi-semi"]["reason"])
        self.assertIn("지분", by_id["samsung-cnt"]["reason"])
        self.assertIn("참여했다는 근거", by_id["sk-hynix"]["reason"])
        for row in by_id.values():
            self.assertTrue(row["sources"][0]["url"].startswith("https://"))
            self.assertLessEqual(row["sources"][0]["date"], NOW.date().isoformat())

    def test_removing_evidence_holds_candidate_and_ownership_does_not_cross_issuers(self):
        event = next(iter(collect_semiconductor_events([news("삼성전자, HBM4 양산 시작", "samsung")], NOW)))
        evidence = dict(HBM_BUSINESS_SOURCES)
        del evidence["samsung-elec"]
        evidence["hanmi-semi"] = (replace(evidence["hanmi-semi"][0], published_on=NOW.date() + timedelta(days=1)),)
        by_id = {company["companyId"]: company for company in assess_semiconductor_companies(event, evidence)}
        for company_id in ("samsung-elec", "hanmi-semi"):
            self.assertEqual(by_id[company_id]["status"], "hold")
            self.assertEqual(by_id[company_id]["sources"], [])

        event = replace(event, issuer_id="sk-hynix", product="HBM4E")
        by_id = {company["companyId"]: company for company in assess_semiconductor_companies(event)}
        self.assertEqual(by_id["sk-hynix"]["status"], "direct")
        self.assertEqual(by_id["samsung-cnt"]["status"], "hold")
        self.assertEqual(by_id["hanmi-semi"]["status"], "hold")
