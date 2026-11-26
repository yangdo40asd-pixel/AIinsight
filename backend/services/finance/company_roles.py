"""Group an already selected company set by its supplied business-role evidence.

This module never expands a candidate set or queries a catalog/provider.  A theme,
company name, price, or recent news story is not evidence of a business role.
"""
from __future__ import annotations

import re
from collections import OrderedDict
from typing import Any, Iterable


UNKNOWN_ROLE = "사업 역할 추가 확인 필요"

# The order distinguishes equipment that serves a memory company from the memory
# company itself, and test components from the machines that use them.
_ROLE_GROUPS: tuple[tuple[str, str], ...] = (
    (r"전력\s*지주|전구체.*지주|지주·|지주회사", "지주·복합 사업"),
    (r"소켓|검사용\s*핀|테스트\s*핀|검사\s*부품", "반도체 검사 부품"),
    (r"장비|본더|어닐링|다이싱|웨이퍼\s*(?:검사|세정)", "제조·검사 장비"),
    (r"(?:기판|패키징|후공정|osat)", "기판·패키징"),
    (r"반도체|메모리|\bhbm\b|종합\s*반도체|파운드리|팹리스", "반도체 제품"),
    (r"양극재|음극재|전구체|분리막|동박|배터리\s*소재|전지\s*소재", "배터리 소재"),
    (r"배터리\s*셀|전지\s*셀|각형\s*셀|원통형\s*셀|파우치.*셀", "배터리 셀"),
    (r"감속기|액추에이터|구동\s*부품|로봇\s*관절", "로봇 부품"),
    (r"자동화|스마트\s*물류|스마트팩토리|이송\s*로봇|이송로봇|\bagv\b|\bamr\b", "자동화·물류"),
    (r"협동\s*로봇|휴머노이드|로봇\s*(?:완제품|제조|제작)|로봇\s*플랫폼", "로봇 제품"),
    (r"케이블|전력선|전선", "전선·케이블"),
    (r"변압기|배전|차단기|전력\s*기기|전력기기", "전력기기"),
)

_GENERIC_ROLE = re.compile(
    r"^(?:[-—?]|미확인|정보\s*없음|확인\s*필요|핵심\s*기업|상장\s*기업|"
    r"(?:kospi|kosdaq|konex|krx|코스피|코스닥|코넥스)(?:\s*상장\s*기업)?|"
    r".*(?:관련|테마)\s*(?:기업|종목|상장기업)|.*(?:선도|대표|유망)\s*기업)$",
    re.IGNORECASE,
)
_BUSINESS_FIELDS = ("whatBusiness", "description", "businessSummary", "summary", "industry", "sector")


def wants_company_roles(message: str) -> bool:
    """Recognise regrouping by work/role, not adding candidates or sorting finance."""
    text = re.sub(r"\s+", "", str(message or "")).lower()
    has_role = any(cue in text for cue in ("하는일", "맡는일", "사업별", "업종별", "역할", "사업분야", "사업내용"))
    has_grouping = any(cue in text for cue in ("나눠", "나누", "나눌", "분류", "구분", "묶어", "묶을", "정리"))
    return has_role and has_grouping


def company_role_group(company: dict[str, Any]) -> str:
    supplied_role = str(company.get("roleTag") or "").strip()
    if supplied_role and not _GENERIC_ROLE.fullmatch(supplied_role):
        for pattern, label in _ROLE_GROUPS:
            if re.search(pattern, supplied_role, re.IGNORECASE):
                return label
        # A short explicit role outside the built-in industries is still supplied
        # evidence. Do not reproduce a sentence or financial figure as a role.
        if (
            len(supplied_role) <= 35
            and re.search(r"제조|생산|제작|개발|설계|공급|소재|부품|유통|서비스|콘텐츠|지주|건설|상사", supplied_role)
            and not re.search(r"\d|[<>\n]|매출|영업이익|주가|시가총액|PER|PBR", supplied_role, re.IGNORECASE)
        ):
            return supplied_role

    # Descriptions can mention customers, use cases or sectors without establishing
    # the company's own role. Require a matching noun and a business-action cue in
    # the same clause; never infer from only '반도체 고객사에 공급합니다'.
    for field in _BUSINESS_FIELDS:
        text = str(company.get(field) or "").strip()
        if not text:
            continue
        for clause in re.split(r"[.!?。\n]", text):
            if not re.search(r"제조|생산|제작|개발|설계|공급|업종|제조업|사업", clause):
                continue
            if re.search(r"(?:고객사|고객|제조사)(?:에|향|의|와|를|을)", clause):
                continue
            for pattern, label in _ROLE_GROUPS:
                if re.search(pattern, clause, re.IGNORECASE):
                    return label
    return UNKNOWN_ROLE


_ROLE_EXPLANATIONS = {
    "반도체 제품": "데이터를 기억하거나 처리하는 반도체 제품을 만듭니다.",
    "반도체 검사 부품": "반도체 칩의 동작을 검사하는 데 쓰는 소켓이나 핀 같은 부품을 공급합니다.",
    "배터리 셀": "전기를 저장하는 배터리의 기본 단위인 셀을 제조합니다.",
    "배터리 소재": "배터리 셀을 만드는 데 필요한 소재를 공급합니다.",
    "로봇 제품": "현장에서 반복 작업을 수행하는 로봇 제품을 개발하거나 제조합니다.",
    "로봇 부품": "로봇을 움직이고 제어하는 데 쓰는 부품을 개발하거나 제조합니다.",
    "지주·복합 사업": "여러 사업을 운영하거나 관련 기업의 지분을 보유합니다.",
}


def describe_company_role(company: dict[str, Any]) -> str:
    group = company_role_group(company)
    if group == UNKNOWN_ROLE:
        return "사업 역할을 확인할 수 있는 설명이 부족합니다."
    role = str(company.get("roleTag") or group).replace(" 선도", "")
    if "협동" in role and "로봇" in role:
        return "사람과 같은 작업 공간에서 물건을 옮기거나 조립하는 등의 작업을 돕는 협동로봇을 만듭니다."
    return _ROLE_EXPLANATIONS.get(group, f"{role} 분야의 사업을 합니다.")


def summarize_company_roles(companies: Iterable[dict[str, Any]]) -> str:
    """Return role groups for exactly the supplied named, non-virtual companies.

    Preserve source ordering within each group and deduplicate repeated entities.
    Financial/market fields and promotional descriptions are deliberately omitted.
    """
    groups: OrderedDict[str, list[str]] = OrderedDict()
    seen_ids: set[str] = set()
    seen_names: set[str] = set()
    for company in companies or []:
        if not isinstance(company, dict) or company.get("isVirtual"):
            continue
        name = str(company.get("name") or "").strip()
        entity_id = str(company.get("id") or "").strip()
        if not name or name in seen_names or (entity_id and entity_id in seen_ids):
            continue
        seen_names.add(name)
        if entity_id:
            seen_ids.add(entity_id)
        groups.setdefault(company_role_group(company), []).append(name)

    if not groups:
        return "먼저 살펴볼 기업을 알려주시면, 확인된 사업 설명을 기준으로 하는 일을 나눠 드리겠습니다."

    paragraphs = ["앞서 소개한 기업들을 제공된 사업 설명에 따라 나누면 다음과 같습니다."]
    for role, names in groups.items():
        paragraphs.append(f"**{role}**\n{' · '.join(names)}")
    if UNKNOWN_ROLE in groups:
        paragraphs.append("사업 역할을 판단할 설명이 부족한 기업은 임의로 다른 분야에 넣지 않았습니다.")
    return "\n\n".join(paragraphs)
