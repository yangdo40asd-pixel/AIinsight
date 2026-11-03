"""
금융 데이터 어댑터 패키지 (테마/종목 카탈로그, 네이버 증권, OpenDART, 뉴스 수집기)
"""

from .catalog import THEMES, COMPANIES, COMPANY_FINANCIALS, COMPANY_NEWS, DETAILED_SOURCES
from .market_client import fetch_live_market_data, is_real_stock, get_ticker_for_company

__all__ = [
    "THEMES",
    "COMPANIES",
    "COMPANY_FINANCIALS",
    "COMPANY_NEWS",
    "DETAILED_SOURCES",
    "fetch_live_market_data",
    "is_real_stock",
    "get_ticker_for_company",
]
