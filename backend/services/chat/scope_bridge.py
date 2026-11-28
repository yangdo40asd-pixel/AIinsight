"""Natural empathetic scope guidance and optional industry bridge with pendingAction."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any


WEATHER_FORECAST_URL = "https://www.weather.go.kr/w/index.do"

_COLD_WEATHER = re.compile(r"추워|춥다|춥네|추웠|쌀쌀|한파|겨울|영하|눈|얼어|손\s*시려")
_HEAT_WEATHER = re.compile(r"폭염|무더위|고온|열대야|냉방|더워|덥다|덥네|더웠|찜통|기온.{0,12}(?:오르|높아|상승)")
_DUST_WEATHER = re.compile(r"미세먼지|초미세먼지|황사")
_RAIN_WEATHER = re.compile(r"장마|태풍|폭우|비\s*(?:가|도)?\s*(?:많이|너무|계속|쏟아)")


@dataclass(frozen=True)
class ScopeBridgePlan:
    text: str
    suggestions: list[dict[str, str]] = field(default_factory=list)
    pending_action: dict[str, Any] | None = None
    category: str = ""


def _resume_addon(text: str, suggestions: list[dict[str, str]]) -> ScopeBridgePlan:
    return ScopeBridgePlan(
        text=text + "\n\n원하시면 앞서 살펴본 분석의 핵심을 한 줄로 정리해 드릴게요.",
        suggestions=[
            *suggestions,
            {
                "id": "scope-resume",
                "label": "직전 분석 한 줄 요약",
                "text": "방금 분석한 내용을 한 줄로 요약해줘.",
                "intent": "summary",
            },
        ],
        pending_action=None,
    )


def _discover_pending(topic: str, *, listed_only: bool = True, label: str = "") -> tuple[dict[str, Any], dict[str, str]]:
    effective = f"{topic} 관련 국내 상장사 알려줘" if listed_only else f"{topic} 관련 기업 알려줘"
    pending = {
        "type": "discover_industry",
        "topic": topic,
        "listedOnly": listed_only,
        "role": "direct",
        "effectiveMessage": effective,
    }
    suggestion = {
        "id": f"scope-bridge-{topic}",
        "label": label or f"{topic} 관련 기업 보기",
        "text": effective,
        "intent": "general",
    }
    return pending, suggestion


def build_scope_bridge(
    category: str,
    message: str,
    *,
    can_resume_analysis: bool = False,
    has_financial: bool = False,
    mentioned_company: dict[str, Any] | None = None,
) -> ScopeBridgePlan:
    """Build natural scope guidance with optional empathetic bridge and follow-up pendingAction."""
    if category == "weather":
        base = "이 채팅에서는 날씨 예보를 바로 확인할 수 없어요. 기상청 날씨누리에서 지역을 검색하면 현재 날씨와 시간별 예보를 볼 수 있어요."
        suggestions = [{"id": "scope-weather-forecast", "label": "기상청 날씨누리에서 확인", "url": WEATHER_FORECAST_URL}]
        if can_resume_analysis:
            plan = _resume_addon(base, suggestions)
            return ScopeBridgePlan(plan.text, plan.suggestions, None, category)
        if _HEAT_WEATHER.search(message):
            suggestions.append({
                "id": "scope-weather-impact",
                "label": "기온과 전력설비주 관계 보기",
                "text": "기온이 오르면 전력설비 업종에는 어떤 영향이 있어?",
                "intent": "concept",
            })
            return ScopeBridgePlan(
                base + "\n\n증시 쪽이 궁금하다면, 기온 변화가 전력 수요와 전력설비 기업에 어떻게 이어지는지 설명해 드릴까요?",
                suggestions,
                {
                    "type": "concept_followup",
                    "effectiveMessage": "기온이 오르면 전력설비 업종에는 어떤 영향이 있어?",
                },
                category,
            )
        return ScopeBridgePlan(
            base + "\n\n증시 동향이나 관심 있는 상장사의 실적이 궁금하다면 그 내용을 살펴볼 수 있어요.",
            suggestions,
            None,
            category,
        )

    if category == "weather_casual":
        if _COLD_WEATHER.search(message):
            empathy = "날씨가 많이 춥죠! 따뜻하게 챙겨 입으시고 감기 조심하세요."
            bridge_topic, bridge_label = "난방", "난방·도시가스 관련 기업 보기"
            bridge_q = "혹시 추운 날씨와 관련해 난방·도시가스나 방한의류 같은 계절 산업 상장사를 살펴볼까요?"
        elif _HEAT_WEATHER.search(message):
            empathy = "날씨가 많이 덥죠! 수분 섭취 잘 챙기시고 시원하게 보내세요."
            bridge_topic, bridge_label = "냉방", "냉방·전력설비 관련 기업 보기"
            bridge_q = "혹시 더운 날씨와 관련해 냉방기기나 전력설비 같은 계절 산업 상장사를 살펴볼까요?"
        elif _DUST_WEATHER.search(message):
            empathy = "공기가 답답해서 외출하기 불편하시겠어요."
            bridge_topic, bridge_label = "공기청정", "공기청정·환경 관련 기업 보기"
            bridge_q = "혹시 공기청정기나 환경설비 관련 국내 상장사가 궁금하신가요?"
        elif _RAIN_WEATHER.search(message):
            empathy = "비 소식이 잦아 이동하기 번거로우시겠어요."
            bridge_topic, bridge_label = "수처리", "기상·수처리 관련 기업 보기"
            bridge_q = "혹시 수처리·인프라 관련 산업 기업을 살펴볼까요?"
        else:
            empathy = "요즘 날씨 변화가 크게 느껴지죠."
            bridge_topic, bridge_label = "에너지", "계절·에너지 관련 기업 보기"
            bridge_q = "혹시 날씨·계절 수요와 연관된 에너지나 의류·가전 산업 상장사를 살펴볼까요?"

        base = f"{empathy} 저는 국내 증시와 산업·기업 정보를 살펴보는 서비스라 일상 날씨 대화보다는 관련 산업 쪽으로 도와드릴 수 있어요."
        if can_resume_analysis:
            plan = _resume_addon(base, [])
            return ScopeBridgePlan(plan.text, plan.suggestions, None, category)
        pending, chip = _discover_pending(bridge_topic, listed_only=True, label=bridge_label)
        return ScopeBridgePlan(f"{base}\n\n{bridge_q}", [chip], pending, category)

    if category == "company_service_career":
        base = "고객센터 연락처, 제품 A/S, 채용·면접이나 제품 사용 문의는 테마주 인사이트의 지원 범위 밖이에요."
        if can_resume_analysis:
            plan = _resume_addon(base, [])
            return ScopeBridgePlan(plan.text, plan.suggestions, None, category)
        if mentioned_company and mentioned_company.get("name"):
            name = str(mentioned_company["name"])
            effective = f"{name} 최근 실적과 주가 알려줘"
            return ScopeBridgePlan(
                f"{base}\n\n대신 {name}의 최근 실적이나 주가·사업 현황을 함께 살펴볼까요?",
                [{"id": "scope-bridge-company", "label": f"{name} 실적·주가 보기", "text": effective, "intent": "analyze"}],
                {"type": "analyze_company", "companyId": mentioned_company.get("id"), "effectiveMessage": effective},
                category,
            )
        return ScopeBridgePlan(
            base + "\n\n대신 관심 있는 상장사의 최근 실적이나 주가·사업 현황은 함께 살펴볼 수 있어요. 어떤 기업이 궁금하신가요?",
            [],
            None,
            category,
        )

    if category == "travel_place":
        base = "여행지 추천이나 관광 코스 안내는 이 서비스의 지원 범위 밖이에요."
        if can_resume_analysis:
            plan = _resume_addon(base, [])
            return ScopeBridgePlan(plan.text, plan.suggestions, None, category)
        pending, chip = _discover_pending("여행", listed_only=True, label="여행·항공 관련 기업 보기")
        return ScopeBridgePlan(
            base + "\n\n혹시 여행·항공·레저 관련 국내 상장사나 업종 흐름을 살펴볼까요?",
            [chip],
            pending,
            category,
        )

    if category == "food_everyday":
        base = "식품 칼로리나 일상 식단 정보는 이 서비스의 지원 범위 밖이에요."
        if can_resume_analysis:
            plan = _resume_addon(base, [])
            return ScopeBridgePlan(plan.text, plan.suggestions, None, category)
        pending, chip = _discover_pending("제과", listed_only=True, label="식품·제과 관련 기업 보기")
        return ScopeBridgePlan(
            base + "\n\n혹시 제과·식품 제조 관련 국내 상장사나 업종을 살펴볼까요?",
            [chip],
            pending,
            category,
        )

    if category == "tech_everyday":
        base = "기기 사용법, 배터리 점검이나 가전 제품 추천은 이 서비스의 지원 범위 밖이에요."
        if can_resume_analysis:
            plan = _resume_addon(base, [])
            return ScopeBridgePlan(plan.text, plan.suggestions, None, category)
        if "배터리" in message:
            pending, chip = _discover_pending("2차전지", listed_only=True, label="배터리 산업 기업 보기")
            bridge_q = "혹시 휴대폰 점검 대신 배터리·2차전지 제조 산업의 상장사가 궁금하신가요?"
        elif "로봇" in message:
            pending, chip = _discover_pending("가전", listed_only=True, label="가전·로봇 관련 기업 보기")
            bridge_q = "혹시 제품 추천 대신 가전·로봇 제조 산업의 상장사를 살펴볼까요?"
        else:
            return ScopeBridgePlan(
                base + "\n\n관련 IT·전자 부품을 만드는 국내 상장사나 실적이 궁금하시면 말씀해 주세요.",
                [],
                None,
                category,
            )
        return ScopeBridgePlan(f"{base}\n\n{bridge_q}", [chip], pending, category)

    if category == "health_casual":
        base = "컨디션이 안 좋으시군요. 건강 관리 잘 챙기시길 바라요. 의료·건강 상담은 이 서비스의 지원 범위 밖이에요."
        if can_resume_analysis:
            plan = _resume_addon(base, [])
            return ScopeBridgePlan(plan.text, plan.suggestions, None, category)
        pending, chip = _discover_pending("제약", listed_only=True, label="제약·바이오 관련 기업 보기")
        return ScopeBridgePlan(
            base + "\n\n혹시 제약·바이오나 헬스케어 관련 국내 상장사를 살펴볼까요?",
            [chip],
            pending,
            category,
        )

    if category == "trivia_weak":
        base = "역사·일반 상식, 번역이나 콘텐츠 추천은 테마주 인사이트의 지원 범위 밖이에요."
        if can_resume_analysis:
            plan = _resume_addon(base, [])
            return ScopeBridgePlan(plan.text, plan.suggestions, None, category)
        return ScopeBridgePlan(
            base + "\n\n국내 증시 흐름, 상장사 실적·뉴스, 산업별 관련 기업이 궁금하실 때 말씀해 주세요.",
            [],
            None,
            category,
        )

    if category == "casual_chat":
        base = "그런 날도 있죠. 편하게 쉬시다가 궁금한 기업이나 산업이 떠오르면 언제든 말씀해 주세요."
        if can_resume_analysis:
            plan = _resume_addon(base, [])
            return ScopeBridgePlan(plan.text, plan.suggestions, None, category)
        return ScopeBridgePlan(base, [], None, category)

    # Classic structured task categories (preserved for backward compatibility)
    guidance = {
        "writing": "소설이나 가사 같은 창작 글은 이 서비스의 지원 범위 밖이에요.",
        "coding": "코드 작성이나 디버깅은 이 서비스의 지원 범위 밖이에요.",
        "cooking": "레시피와 조리법은 이 서비스의 지원 범위 밖이에요.",
        "dining": "식사 메뉴나 맛집 추천은 이 서비스의 지원 범위 밖이에요.",
        "shopping": "구매 방법이나 가까운 판매처는 이 서비스의 지원 범위 밖이에요.",
        "repair": "제품을 수리하는 방법은 이 서비스의 지원 범위 밖이에요.",
        "general_topic": "이 주제의 일반 개념 설명은 이 서비스의 지원 범위 밖이에요.",
    }
    base = guidance.get(category, "이 요청은 테마주 인사이트의 지원 범위 밖이에요.")
    if can_resume_analysis:
        plan = _resume_addon(base, [])
        return ScopeBridgePlan(plan.text, plan.suggestions, None, category)
    if category == "coding" and has_financial:
        return ScopeBridgePlan(
            base + "\n\n상장사 자료를 다루려는 거라면 분석 결과를 엑셀로 내려받을 수 있어요. 어떤 기업의 자료가 필요한가요?",
            [],
            None,
            category,
        )
    if category == "general_topic":
        return ScopeBridgePlan(
            base + "\n\n산업이나 상장사와 어떤 관련이 있는지 살펴볼 수 있어요. 관심 있는 산업이나 기업이 있나요?",
            [],
            None,
            category,
        )
    if category == "cooking":
        return ScopeBridgePlan(
            base + " 관련 식품을 만드는 기업이나 식품업계가 궁금하시면 살펴볼 수 있어요.",
            [],
            None,
            category,
        )
    return ScopeBridgePlan(
        base + "\n\n국내 상장사의 실적이나 최근 소식은 함께 살펴볼 수 있어요. 관심 있는 기업이 있나요?",
        [],
        None,
        category,
    )
