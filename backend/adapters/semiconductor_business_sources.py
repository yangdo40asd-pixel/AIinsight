"""Reviewed company documents for the initial HBM candidate set."""
from dataclasses import dataclass
from datetime import date
from typing import Literal


@dataclass(frozen=True)
class BusinessSource:
    relationship: Literal["product", "equipment", "ownership"]
    products: tuple[str, ...]
    title: str
    published_on: date
    url: str
    fact: str
    linked_company_id: str | None = None


HBM_CANDIDATES = ("samsung-elec", "sk-hynix", "hanmi-semi", "samsung-cnt")

HBM_BUSINESS_SOURCES = {
    "samsung-elec": (
        BusinessSource(
            "product", ("HBM4",), "삼성전자 뉴스룸 · HBM4 양산 출하", date(2026, 2, 12),
            "https://news.samsung.com/global/samsung-ships-industry-first-commercial-hbm4-with-ultimate-performance-for-ai-computing",
            "삼성전자는 공식 뉴스룸에서 HBM4 제조와 상용 제품 출하를 발표했습니다.",
        ),
        BusinessSource(
            "product", ("HBM4E",), "삼성전자 뉴스룸 · FMS 2026 메모리 발표", date(2026, 8, 5),
            "https://news.samsung.com/global/samsung-unveils-next-gen-3d-memory-vision-at-fms-2026-charting-the-future-of-ai-infrastructure",
            "삼성전자 공식 자료에서 HBM4E 샘플 출하 사업을 확인했습니다.",
        ),
    ),
    "sk-hynix": (
        BusinessSource(
            "product", ("HBM4",), "SK하이닉스 뉴스룸 · HBM4 개발과 양산 준비", date(2025, 9, 12),
            "https://news.skhynix.com/en/sk-hynix-completes-worlds-first-hbm4-development-and-readies-mass-production/",
            "SK하이닉스는 공식 뉴스룸에서 HBM4 개발 완료와 생산 체계 준비를 공개했습니다.",
        ),
        BusinessSource(
            "product", ("HBM4E",), "SK하이닉스 뉴스룸 · HBM4E 샘플 출하", date(2026, 6, 18),
            "https://news.skhynix.com/en/sk-hynix-ships-samples-of-12-layer-next-gen-hbm4e-2/",
            "SK하이닉스 공식 자료에서 HBM4E 샘플 출하 사업을 확인했습니다.",
        ),
    ),
    "hanmi-semi": (
        BusinessSource(
            "equipment", ("HBM4",), "한미반도체 2026년 2분기 IR · 한국거래소 KIND", date(2026, 7, 16),
            "https://kind.krx.co.kr/corpgeneral/irschedule.do?irSeq=45162&method=searchIRScheduleDetail",
            "한미반도체 IR에서 HBM4 설비 투자에 대응하는 TC 본더 사업을 확인했습니다. 이번 사건의 납품 여부는 확인되지 않았습니다.",
        ),
    ),
    "samsung-cnt": (
        BusinessSource(
            "ownership", (), "삼성전자 2025년 3분기 보고서 · 주주 현황", date(2025, 11, 14),
            "https://images.samsung.com/is/content/samsung/assets/global/ir/docs/2025_3Q_Interim_Report.pdf",
            "삼성전자 분기보고서에 삼성물산의 삼성전자 지분 보유가 기재돼 있습니다. 확인 근거는 공시 기준일의 지분 관계입니다.",
            linked_company_id="samsung-elec",
        ),
    ),
}
