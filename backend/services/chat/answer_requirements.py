"""Question-local presentation requirements, independent of routing and providers.

Easy language is an audience requirement, not a request for more detail.  No
preferences are read from or written to conversation state: a later question
without an explicit preference retains the ordinary response defaults.
"""
from __future__ import annotations

import re
from typing import Any


_BEGINNER = re.compile(
    r"초보(?:자)?|입문(?:자)?|비전공자|쉽게|쉬운\s*(?:말|표현|예|설명)|"
    r"어려운\s*(?:말|표현|용어).{0,8}(?:빼|없이|쓰지)|"
    r"처음\s*(?:보는|배우는|접하는|시작하는)\s*사람|"
    r"(?:아무것도|전혀)\s*모르|알기\s*쉽게"
)
_LENGTH = re.compile(
    r"(?P<brief>짧게|간단(?:히|하게)|간결(?:히|하게)|핵심(?:만|\s*위주)|요점만)|"
    r"(?P<detailed>자세(?:히|하게)|상세(?:히|하게)|구체적(?:으로|인)|깊이\s*있게|깊게)"
)
_LINES = re.compile(r"(?P<number>[1-5]|한|두|세|네|다섯)\s*(?:줄|문장)")
_KOREAN_NUMBERS = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5}
_CARD_FORMAT = re.compile(r"카드\s*(?:형(?:태|식)?(?:으로|로)?|로|형식)|카드에\s*나눠")
_BRIEFING_FORMAT = re.compile(r"브리핑|(?:이슈|주제|사안|항목)\s*별로")
_EXAMPLE = re.compile(r"예를?\s*들|예시|가상|가정(?:한|해서|하여)|비유")
_HYPOTHETICAL = re.compile(r"가상|가정(?:한|해서|하여)|(?:예시|예를?\s*들).{0,12}숫자|숫자.{0,12}(?:예시|예를?\s*들)")
_COMPARISON = re.compile(r"차이|비교|다른\s*점|어떻게\s*달라|뭐가\s*달라|구분|\bvs\b", re.I)
_INTERPRET = re.compile(
    r"해석|어떻게.{0,8}(?:봐|보|읽)|낮으면|높으면|무조건|"
    r"저평가|고평가|싼\s*(?:주식|종목)|비싼\s*(?:주식|종목)|"
    r"좋은\s*(?:거|것|지표)|나쁜\s*(?:거|것|지표)"
)


def extract_answer_requirements(message: str) -> dict[str, Any]:
    """Extract orthogonal requirements from the current user's original words.

    The financial/company intent remains the context resolver's responsibility.
    ``conceptTask`` only guides a turn that has already been routed as a concept;
    a company comparison is not converted into a definition here.
    """
    text = (message or "").strip()
    lengths = list(_LENGTH.finditer(text))
    verbosity = lengths[-1].lastgroup if lengths else "standard"
    lines = list(_LINES.finditer(text))
    requested_lines = None
    if lines:
        token = lines[-1].group("number")
        requested_lines = _KOREAN_NUMBERS.get(token)
        if requested_lines is None:
            requested_lines = int(token)
        verbosity = "brief"

    if _EXAMPLE.search(text):
        task = "example"
    elif _COMPARISON.search(text):
        task = "comparison"
    elif _INTERPRET.search(text):
        task = "interpret"
    else:
        task = "definition"

    return {
        "audience": "beginner" if _BEGINNER.search(text) else "general",
        "verbosity": verbosity,
        "requestedLines": requested_lines,
        "requestedLayout": "cards" if _CARD_FORMAT.search(text) else "briefing" if _BRIEFING_FORMAT.search(text) else "",
        "hypothetical": bool(_HYPOTHETICAL.search(text)),
        "conceptTask": task,
    }


def news_answer_layout(requirements: dict[str, Any], issue_count: int) -> str:
    """Choose the presentation from requested depth and the verified items."""
    if not issue_count:
        return "prose"
    if requirements.get("requestedLayout") == "cards":
        return "cards"
    if issue_count == 1:
        return "prose"
    if requirements.get("verbosity") == "brief":
        return "list"
    if requirements.get("verbosity") == "detailed" or requirements.get("requestedLayout") == "briefing":
        return "cards"
    return "list"
