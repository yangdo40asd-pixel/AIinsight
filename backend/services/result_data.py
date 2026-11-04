"""Read snapshot fields without substituting a different reporting period."""
from typing import Any
import re


def annual_financial_rows(snapshot: dict[str, Any], legacy_key: str = 'financials') -> list[dict[str, Any]]:
    # An explicit empty annual array means annual data was not collected.
    rows = snapshot.get('annualFinancials') if 'annualFinancials' in snapshot else snapshot.get(legacy_key)
    return [row for row in rows or []
            if str(row.get('periodType', '')).lower() not in {'quarter', 'quarterly', '분기'}
            and not re.search(r'Q[1-4]|[1-4]Q|분기', str(row.get('period', '')), re.I)]
