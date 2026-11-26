"""Grounded concept-response instructions without provider or UI dependencies.

The glossary supplies facts, not a mandatory answer.  These helpers let the
existing Groq path adapt a verified definition to an explicit audience, question
task or length without adding stock data or weakening financial validation.
"""
from __future__ import annotations

import re
from typing import Any

from backend.services.chat.answer_requirements import extract_answer_requirements
from backend.services.chat.term_glossary import CONCEPT_COMPARISONS, TERM_GLOSSARY


def _without_proposal(text: str, entry: dict[str, Any]) -> str:
    proposal = str(entry.get("proposalText") or "").strip()
    value = (text or "").strip()
    if proposal and value.endswith(proposal):
        value = value[:-len(proposal)].rstrip()
    return value


def build_concept_grounding(concept_info: dict[str, Any] | None, requirements: dict[str, Any] | None = None) -> str:
    """Use only the resolved term(s), never every entry in the glossary.

    A custom comparison may have no dedicated comparison entry; its two member
    definitions still supply enough grounding for explaining their relationship.
    An unregistered term's unavailable fallback is not represented as evidence.
    """
    info = concept_info or {}
    key = str(info.get("conceptKey") or "")
    beginner = (requirements or {}).get('audience') == 'beginner' and (requirements or {}).get('verbosity') != 'detailed'
    basic_scope = bool(requirements is not None and requirements.get('verbosity') != 'detailed')
    entries: list[dict[str, Any]] = []
    if key in TERM_GLOSSARY:
        entries.append(TERM_GLOSSARY[key])
    elif key.startswith("compare:"):
        comparison = next((entry for entry in CONCEPT_COMPARISONS.values() if entry["key"] == key), None)
        if comparison is not None:
            entries.append(comparison)
        for member in key.split(":")[1:]:
            entry = TERM_GLOSSARY.get(member)
            if entry is not None:
                entries.append(entry)

    passages = []
    for entry in entries:
        definition = _without_proposal(str(entry.get("definition") or ""), entry)
        # Retrieval should respect the requested depth, not merely ask the
        # model to ignore a page of unrelated technical information.
        if (beginner or basic_scope) and not key.startswith('compare:'):
            basic_facts = entry.get('beginnerFacts') if beginner else entry.get('standardFacts') or entry.get('beginnerFacts')
            basic_facts = basic_facts or []
            definition = '\n'.join(str(fact) for fact in basic_facts) if basic_facts else (definition.splitlines()[0] if definition else '')
        elif basic_scope and entry.get('beginnerFacts'):
            definition = '\n'.join(str(fact) for fact in entry['beginnerFacts'])
        detail = '' if beginner or basic_scope else _without_proposal(str(entry.get("detail") or ""), entry)
        body = "\n".join(part for part in (definition, detail) if part)
        if body:
            passages.append(f"[{entry.get('title') or entry.get('key')}]\n{body}")
    if not passages and info.get("isKnownGlossaryTerm") and info.get("answerText"):
        passages.append(str(info["answerText"]).strip())
    return "\n\n".join(passages)


_VALUATION_EXAMPLES = {
    'per': '주가가 10,000원이고 주당순이익이 1,000원이면 PER은 10배입니다. 같은 주가에서 주당순이익이 500원으로 줄면 PER은 20배가 됩니다.',
    'pbr': '주가가 10,000원이고 장부상 주당순자산이 5,000원이면 PBR은 2배입니다.',
    'roe': '자기자본이 100억 원이고 한 해 순이익이 10억 원이면 ROE는 10%입니다.',
    'eps': '순이익이 1,000만 원이고 계산에 사용하는 주식 수가 1만 주라면 EPS는 1,000원입니다.',
    'bps': '장부상 보통주에 해당하는 순자산이 1억 원이고 보통주가 1만 주라면 BPS는 10,000원입니다.',
}


def approved_valuation_examples(concept_info: dict[str, Any]) -> list[str]:
    key = str(concept_info.get("conceptKey") or "")
    members = key.split(":")[1:] if key.startswith("compare:") else [key]
    return [_VALUATION_EXAMPLES[member] for member in members if member in _VALUATION_EXAMPLES]


def concept_fallback_text(concept_info: dict[str, Any], requirements: dict[str, Any]) -> str:
    """On provider failure retain requested depth without inventing a reply.

    Optional beginner facts are reusable knowledge entries, not a matched-prompt
    script. Unknown terms keep their explicit unavailable notice.
    """
    if requirements.get('conceptTask') == 'example':
        if examples := approved_valuation_examples(concept_info):
            return '가상 숫자로 예를 들어볼게요.\n\n' + '\n\n'.join(examples)
    if requirements.get('verbosity') == 'detailed' or (
        requirements.get('audience') != 'beginner' and requirements.get('conceptTask', 'definition') != 'definition'
    ):
        return str(concept_info.get('answerText') or '')
    entry = TERM_GLOSSARY.get(str(concept_info.get('conceptKey') or ''))
    if entry:
        facts = entry.get('beginnerFacts') or []
        if requirements.get('verbosity') == 'standard' and requirements.get('audience') != 'beginner':
            facts = entry.get('standardFacts') or facts
        text = '\n\n'.join(str(fact) for fact in facts) if facts else str(entry.get('definition', '')).splitlines()[0]
        if not requirements.get('requestedLines') and entry.get('proposalText'):
            text += '\n\n' + entry['proposalText']
        return text.strip()
    return str(concept_info.get('answerText') or '')


def industry_impact_background(theme_id: str, message: str) -> str:
    """Conditional industry mechanisms that can be explained without live company data."""
    if theme_id == "power-infra" and re.search(
        r"폭염|무더위|고온|열대야|냉방|기온.{0,12}(?:오르|높아|상승)", message,
    ):
        return (
            "기온이 높아지면 냉방에 쓰는 전기가 늘어 전력망의 최대 부하가 커질 수 있습니다. "
            "전력망 운영사가 그 부하에 대응해 설비 교체나 증설을 실제 발주하면 "
            "변압기·차단기 공급사에 수주 기회가 생깁니다.\n\n"
            "발주와 납품 사이에는 시차가 있습니다. 고온이 실제 수주·실적·주가에 미친 영향은 "
            "전력 수요 기록과 기업의 수주 공시를 대조해야 확인할 수 있습니다."
        )
    return ""


def build_concept_prompt(
    message: str,
    concept_info: dict[str, Any] | None,
    requirements: dict[str, Any] | None = None,
) -> str:
    """Return a prompt fragment for the existing single generation/validation path."""
    info = concept_info or {}
    req = requirements if requirements is not None else extract_answer_requirements(message)
    instructions = [
        "[용어 답변 작성 기준]",
        "사용자 질문에 첫 문장부터 직접 답합니다. 아래 자료는 사실의 근거이며 그대로 복사할 완성 답안이 아닙니다.",
        "한국어 '합니다/입니다'체로 설명합니다. 질문에 필요하지 않은 용어·제품 목록이나 같은 뜻의 문장을 반복하지 않습니다.",
        "정의·예시·차이·해석 중 질문에 필요한 부분만 구성합니다. 모든 답변에 동일한 제목·카드·주의사항을 강제로 붙이지 않습니다.",
        "기업을 임의로 추천하거나 현재 주가·실제 실적·확인하지 않은 출처를 만들지 않습니다. 원문의 수치 검증과 근거 대조는 유지합니다.",
        "참고 자료에 없는 기술적 제약이나 필수 조건을 덧붙이지 않습니다. 일반적인 제품을 특정 구조로만 한정하거나 가능성을 보장으로 바꾸지 않습니다.",
    ]
    if req.get("audience") == "beginner":
        instructions.append(
            "처음 배우는 사람의 눈높이에 맞춥니다. 쉬운 말로 직접 설명하고, 꼭 필요한 전문 용어만 즉시 쉬운 뜻과 함께 씁니다. "
            "약어를 연달아 나열하거나 쉬운 설명 요청을 더 어려운 심화 설명으로 바꾸지 않습니다."
        )
        if any(word in message for word in ('주식', '투자')):
            instructions.append(
                "사용자는 주식을 이해하기 위해 개념을 묻고 있습니다. 기술 원리를 더 늘어놓는 대신, "
                "이 개념을 다루는 기업들이 맡는 일이 다를 수 있다는 정도의 사업 관점을 마지막에 짧게 연결합니다. "
                "특정 종목이나 수혜를 추천하지 않습니다."
            )
        instructions.append(
            "설명 후 기업 탐색을 제안한다면 자연스러운 한 문장으로 질문합니다. "
            "'선택적으로 고려하세요', '필요하다면 탐색하는 것도 좋습니다'처럼 기능 안내문 같은 말투는 쓰지 않습니다."
        )
        instructions.append(
            "입문 설명은 짧은 정의와 질문에 꼭 필요한 설명·차이 정도로 충분합니다. "
            "예시는 사용자가 요청했거나 이해에 실제 도움이 될 때만 덧붙입니다. "
            "생활 예시·비유·두 가지 분류·주의사항을 고정 순서로 강제하지 않습니다. "
            "상세 설명을 별도로 요청하지 않았다면 짧은 문단 3~4개, 전체 5~8문장 안에서 설명합니다. "
            "참고 자료의 제품명·약어·산업 공정 목록을 답변에 모두 복사하지 않습니다. "
            "산업 구조나 전문 약어를 직접 묻지 않았다면 확장하지 않습니다. "
            "대상의 정의를 혼동하지 않습니다. 물질, 이를 이용한 부품, 그 부품을 만드는 기술은 구별해서 설명합니다."
        )
    if req.get("requestedLines"):
        instructions.append(
            f"답변 본문은 정확히 {req['requestedLines']}줄로 작성합니다. 줄마다 완결된 문장 하나를 쓰고 별도 도입·제목·마무리를 추가하지 않습니다."
        )
    elif req.get("verbosity") == "brief":
        instructions.append("요청한 핵심만 짧게 설명합니다. 불필요한 산업 구조·제품 목록·반복 주의사항은 생략합니다.")
    elif req.get("verbosity") == "detailed" or info.get("isDeepDive"):
        instructions.append("기본 정의를 반복하는 대신 질문한 작동 원리·차이·해석을 더 구체적으로 설명합니다. 쉬운 말 요청도 있으면 난이도는 올리지 않습니다.")
    else:
        instructions.append("기본 질문은 정의로 시작하고 그 개념이나 지표를 실제로 어떻게 읽는지 설명합니다. 해석이 달라지는 조건이 중요하면 한 가지 짚습니다. 불필요한 전문 용어나 반복 결론을 늘어놓지 않습니다.")

    task = req.get("conceptTask", "definition")
    if task == "comparison" or str(info.get("conceptKey") or "").startswith("compare:"):
        instructions.append("먼저 두 개념의 관계와 핵심 차이를 밝힌 뒤 같은 기준으로 비교합니다. 부분집합 관계라면 서로 별개인 동급 개념처럼 설명하지 않습니다.")
    elif task == "interpret":
        instructions.append("정의를 다시 나열하기보다 사용자의 판단 질문에 직접 답하고, 그 판단이 성립하는 조건을 설명합니다. 낮은 배수를 저평가나 매수 근거로 단정하지 않습니다.")
    elif task == "example":
        instructions.append("직전 개념을 예시로 설명하되 예시의 가정과 실제 관측 자료를 구분합니다. 예시를 요청했다고 새로운 기업 분석을 시작하지 않습니다.")
    if req.get("hypothetical"):
        instructions.append(
            "가상 숫자는 실제 기업의 조회값과 분리하고 '가상 예시'라고 표시합니다. "
            "별도로 제공된 교육용 수치와 검증된 계산이 있으면 그 범위만 사용하며, 임의의 숫자로 공식 금융 근거 검사를 우회하지 않습니다."
        )
    if task == "example" and (examples := approved_valuation_examples(info)):
        instructions.append("아래 계산을 사용할 경우 숫자 관계를 그대로 유지하고 '가상 예시'라고 표시합니다.\n" + "\n".join(examples))
    else:
        instructions.append("수치를 요청하지 않은 용어 질문은 배수가 뜻하는 관계를 말로 설명하고 가상의 금액이나 특정 배수를 넣지 않습니다.")
    if (info.get("pendingAction") or {}).get("type") == "explore_theme" and not req.get("requestedLines"):
        instructions.append("설명이 끝난 뒤 관련 기업 탐색을 선택사항으로 한 번만 제안할 수 있습니다. 기업 목록을 먼저 출력하지 않습니다.")
    instructions.append(
        "출력은 읽기 단위별로 빈 줄을 두어 문단을 나눕니다. "
        "서로 다른 역할 두 가지를 설명할 때만 '• 명칭: 쉬운 설명' 형태의 짧은 목록을 사용합니다. "
        "질문에서 묻지 않은 산업 전망·기술 세대·생산 공정까지 확장하지 않습니다."
    )
    grounding = build_concept_grounding(info, req)
    if grounding:
        instructions.extend(["[해당 용어의 참고 자료]", grounding])
    return "\n".join(instructions)
