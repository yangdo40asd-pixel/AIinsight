"""DART basis enrichment at the market boundary; no external requests."""
import asyncio
from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, patch

from backend.adapters import market_client

SAVED = Path(__file__).resolve().parents[1] / 'docs/검수/2026-11-05_P03'


def snapshot():
    annual = json.loads((SAVED / '005930_annual_원자료.json').read_text(encoding='utf-8'))
    quarter = json.loads((SAVED / '005930_quarter_원자료.json').read_text(encoding='utf-8'))
    return market_client._build_live_snapshot('samsung-elec', '005930', {'stockName': '삼성전자', 'closePrice': '100'},
                                             None, annual, quarter, [], [], None)


def dart_report():
    return {'data': json.loads((SAVED / '005930_DART_2025_주요계정.json').read_text(encoding='utf-8')),
            'corpCode': '00126380', 'sourceId': 'dart-proof'}


class DartMarketIntegrationTests(unittest.TestCase):
    def test_duplicate_period_source_keys_never_replace_original_amounts(self):
        data = snapshot()
        duplicate = deepcopy(data['annualFinancials'][0])
        duplicate['revenue100M'] += 1  # Outside the source precision's matching tolerance.
        data['annualFinancials'].insert(1, duplicate)
        data['financials'].insert(1, deepcopy(duplicate))
        old = deepcopy(data)
        with patch.object(market_client, 'fetch_annual_basis', AsyncMock(return_value=dart_report())):
            asyncio.run(market_client._enrich_annual_basis(data))
        for series in ('financials', 'annualFinancials'):
            self.assertEqual(len(data[series]), len(old[series]))
            for before, after in zip(old[series], data[series]):
                self.assertEqual({key: value for key, value in before.items() if key not in {'basis', 'basisEvidence'}},
                                 {key: value for key, value in after.items() if key not in {'basis', 'basisEvidence'}})
        self.assertEqual([row['basis'] for row in data['financials']], ['CFS', 'UNKNOWN', 'CFS', 'CFS'])
        self.assertEqual([row['revenue100M'] for row in data['financials'][:2]],
                         [old['financials'][0]['revenue100M'], old['financials'][0]['revenue100M'] + 1])
        self.assertEqual(data['quarterlyFinancials'], old['quarterlyFinancials'])

    def test_exact_rows_gain_basis_without_altering_values_or_quarters(self):
        data = snapshot()
        old = deepcopy(data)
        async def run():
            with patch.object(market_client, 'fetch_annual_basis', AsyncMock(return_value=dart_report())) as fetch:
                await market_client._enrich_annual_basis(data)
                fetch.assert_awaited_once_with('005930', 2025)
        asyncio.run(run())
        self.assertEqual([r['basis'] for r in data['financials']], ['CFS'] * 3)
        self.assertEqual(data['annualFinancials'][-1]['basis'], 'UNKNOWN')
        self.assertEqual(data['quarterlyFinancials'], old['quarterlyFinancials'])
        self.assertEqual(data['currentPrice'], old['currentPrice'])
        for before, after in zip(old['annualFinancials'], data['annualFinancials']):
            for field in ('revenue100M', 'operatingProfit100M', 'netIncome100M', 'sourceId', 'period', 'kind'):
                self.assertEqual(before[field], after[field])
        self.assertEqual(data['financials'][0]['basisEvidence']['sourceId'], 'dart-proof')
        self.assertTrue(any(s['sourceId'] == 'dart-proof' for s in data['sources']))

    def test_provider_unavailable_preserves_snapshot(self):
        data = snapshot()
        old = deepcopy(data)
        with patch.object(market_client, 'fetch_annual_basis', AsyncMock(return_value=None)):
            asyncio.run(market_client._enrich_annual_basis(data))
        self.assertEqual(data, old)

    def test_explicit_conflict_or_incomplete_amounts_do_not_trigger_lookup(self):
        for change in ('conflict', 'net-missing', 'precision-missing', 'quarter-only', 'already-known'):
            with self.subTest(change=change):
                data = snapshot()
                for row in data['annualFinancials']:
                    if change == 'conflict':
                        row['basisEvidence']['status'] = 'conflict'
                    elif change == 'net-missing':
                        row['netIncome100M'] = None
                    elif change == 'precision-missing':
                        row.pop('amountPrecision100M')
                    elif change == 'already-known':
                        row['basis'] = 'OFS'
                if change == 'quarter-only':
                    data['annualFinancials'] = []
                with patch.object(market_client, 'fetch_annual_basis', AsyncMock()) as fetch:
                    asyncio.run(market_client._enrich_annual_basis(data))
                    fetch.assert_not_awaited()

    def test_existing_market_fetch_keeps_single_optional_lookup_and_cache(self):
        annual = json.loads((SAVED / '005930_annual_원자료.json').read_text(encoding='utf-8'))
        response = [dict(stockName='삼성전자', closePrice='100'), None, annual, None, [], [], None]
        async def run():
            with patch.dict(market_client._MARKET_CACHE, {}, clear=True), \
                 patch.object(market_client, '_fetch_json_async', AsyncMock(side_effect=response)) as original, \
                 patch.object(market_client, 'fetch_annual_basis', AsyncMock(return_value=dart_report())) as extra:
                first = await market_client.fetch_live_market_data('samsung-elec', '삼성전자')
                second = await market_client.fetch_live_market_data('samsung-elec', '삼성전자')
            self.assertIs(first, second)
            self.assertEqual(original.await_count, 7)
            self.assertEqual(extra.await_count, 1)
            self.assertEqual(first['financials'][-1]['basis'], 'CFS')
        asyncio.run(run())


if __name__ == '__main__':
    unittest.main()
