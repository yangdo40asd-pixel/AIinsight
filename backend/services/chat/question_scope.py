"""Lightweight request cues used before financial data collection."""
from __future__ import annotations

import re
import unicodedata


from backend.services.chat.scope_bridge import ScopeBridgePlan, WEATHER_FORECAST_URL, build_scope_bridge
from backend.services.chat.scope_guard import (
    classify_non_financial_category,
    is_non_financial_place_query,
)


SCOPE_NOTICES = {
    "out_of_scope": "이 요청은 테마주 인사이트의 지원 범위 밖이에요.",
    "intent_unavailable": "지금은 질문을 해석하지 못했어요. 잠시 후 같은 질문을 다시 보내주세요.",
    "scope_clarification": "증시, 상장사, 산업 테마 중 어떤 관점으로 살펴볼까요? 궁금한 금융 용어나 지표를 말씀해 주셔도 돼요.",
}

# These cues describe the requested subject or work. They do not match a
# reference to weather, food, or code inside an otherwise financial question.
_GENERAL_TASK = re.compile(
    r"(?P<writing>(?:소설|시조|동화|가사|(?<!\w)시)\s*(?:을|를|도|하나)?\s*(?:써|지어|만들|작성))"
    r"|(?P<coding>(?:코드|프로그램|스크립트|함수)\s*(?:을|를|도)?\s*(?:써|짜|작성|구현|디버깅|고쳐|만들어))"
    r"|(?P<visual>(?:그림|이모티콘|캐릭터|아이콘|일러스트(?:레이션)?|이미지)(?:를|을|도)?"
    r"\s*(?:(?:\d+|한|두|세|네)\s*(?:개|장)(?:를|을)?\s*)?(?:그려|만들어|생성해))"
    r"|(?P<dining>(?:(?:저녁|점심|아침)\s*메뉴|맛집)(?:을|를|도|이|가)?\s*(?:알려|추천|적어|가르쳐|뭐))"
    r"|(?P<cooking>(?:레시피|조리법|요리법)(?:을|를|도|이|가|은|는)?\s*(?:알려|추천|적어|가르쳐|뭐|무엇|어떤\s*게|어떻게|궁금|[?？.!]?$)"
    r"|(?:어떻게\s*)?(?:끓여|끓이(?:는|려면)|삶아|삶는|볶아|볶는|굽는|구워))"
)
_WEATHER = re.compile(
    r"(?:날씨|기온|강수\s*확률|일기예보)(?:이|가|은|는|을|를|도)?\s*(?:알려|보여|확인|어때|어떻|몇\s*도|예보|[?？.!]?$)"
    r"|(?:^|\s)(?:비|눈)(?:가|는|도)?\s*(?:와(?:요)?|올까(?:요)?|올까요|오나(?:요)?|오나요|온대(?:요)?)\s*[?？.!]*$"
)
_SHOPPING = re.compile(
    r"고르는\s*(?:법|방법)|어떻게\s*고르|살\s*때\s*(?:뭘|무엇|어떤)|(?:구매|구입)\s*(?:방법|요령)|"
    r"파는\s*(?:곳|데)|판매(?:처|점)|어디(?:에서|서)\s*(?:사|구매|구입)"
)
_REPAIR = re.compile(r"(?:고치|수리하|고장\s*(?:났|난)?.{0,12}고치)는\s*(?:법|방법)")
_HEAT = re.compile(r"폭염|무더위|고온|열대야|냉방|기온.{0,12}(?:오르|높아|상승)")
_GENERAL_DEFINITION_SUBJECT = re.compile(
    r"^(?:광합성|세포\s*분열|유전\s*법칙|물의\s*순환|중력|피타고라스|삼각함수|축구\s*규칙)"
    r"(?:이|가|은|는|의|에|\s|[?？.!]|$)"
)
_FINANCIAL_CUES = re.compile(
    r"증시|증권|주식|주가|채권|금리|환율|배당|종목|상장사|수혜주|관련주|테마주|공시|"
    r"공매도|상장폐지|[유무]상\s*증자|액면\s*분할|자사주|공모주|가치주|성장주|코스피|코스닥|"
    r"장\s*(?:마감|개장|중\s*시황)|시장\s*(?:요약|흐름|시황|분위기)|"
    r"실적|재무|매출|영업\s*이익|순\s*이익|수익성|손익|이익률|수익률|운전\s*자본|"
    r"투자\s*(?:매력|위험|리스크|판단|의견|가치)|투자할\s*(?:만|가치)|"
    r"밸류에이션|현금\s*흐름|(?<![a-z])(?:per|pbr|roe|eps|etf|ebitda)(?![a-z])"
)
_INDUSTRY_CONCEPT = re.compile(r"양자\s*컴(?:퓨터|퓨팅)|클라우드|블록체인|생성형\s*ai|핀테크|데이터\s*센터")
_REQUEST_SEPARATOR = re.compile(
    r"\s+(?:그리고|또한)\s+|"
    r"\s*(?:(?:[!?。？！]|\.(?=\s|$))\s*|\n+|[,，]\s+|(?:알려|보여|설명해|정리해|추천해|작성해|써|비교해)\s*주고\s*)"
    r"(?:(?:그리고|또)\s+)?",
    re.I,
)
_DISCOVERY_ORGANIZATION = r"기업|회사|업체|곳|데"
_RELATED_STOCKS = r"관련(?:된|해서)?\s*(?:(?:어떤|어느)\s+)?(?:주식|종목|주)"
_QUALIFIED_TOPIC_STOCK = r"(?:테마|쪽|분야|업종|회사)\s*(?:주식|종목)"
_DISCOVERY_LISTED = rf"{_RELATED_STOCKS}|{_QUALIFIED_TOPIC_STOCK}|테마주|수혜주|(?<!비)상장(?:된|한)?\s*(?:기업|회사|업체|종목|제조\s*업체|제조사|사)"
_DISCOVERY_PRIVATE = r"비\s*상장\s*(?:기업|회사|업체|제조\s*업체|제조사|사)"
_DISCOVERY_TITLES = r"제조\s*(?:사|업체|기업|회사)|생산\s*(?:사|업체|기업|회사)|개발사|운영사|공급사|공급업체|납품사|유통사|판매사"
_DISCOVERY_COUNT = r"(?:최대\s*)?(?P<count>[1-9]\d?|한|두|세|네|다섯|여섯|일곱|여덟|아홉|열)\s*(?:곳|개|사|종목)"
_DISCOVERY_COUNT_WORDS = {word: value for value, word in enumerate(
    ("한", "두", "세", "네", "다섯", "여섯", "일곱", "여덟", "아홉", "열"), start=1
)}
_DISCOVERY_VERB = (
    r"(?:알려|보여|찾아(?:봐)?|소개해|정리해|추천해|조사해|살펴봐)"
    r"(?:\s*(?:줘|줄래(?:요)?|주세요|주실래요|(?:줄|주실)\s*수\s*있(?:어(?:요)?|나요)))?"
)
_DISCOVERY_ASK = (
    r"있(?:어(?:요)?|나(?:요)?|을까(?:요)?)|"
    r"(?:어디|누구)(?:야|예요|인가요|인지|가?\s*있(?:어(?:요)?|나(?:요)?|을까(?:요)?))?|"
    r"어딘(?:가요|지|데)|어딨어(?:요)?|궁금(?:해(?:요)?|합니다)|알고\s*싶(?:어(?:요)?|습니다)|찾고\s*있(?:어(?:요)?|습니다)|"
    r"뭐(?:뭐)?(?:가?\s*있(?:어(?:요)?|나(?:요)?|을까(?:요)?|지)|야|예요)|"
    rf"어떤\s*(?:{_DISCOVERY_ORGANIZATION})(?:들)?(?:이|가)?\s*(?:있어(?:요)?|있나(?:요)?|있을까(?:요)?)?"
)
_COMPANY_DISCOVERY = re.compile(
    rf"(?P<organization>{_DISCOVERY_PRIVATE}|{_DISCOVERY_LISTED}|{_DISCOVERY_TITLES}|{_DISCOVERY_ORGANIZATION})"
    r"(?:들)?(?:(?P<only>만)|에\s*(?:대해(?:서)?|관해(?:서)?)|은|는|이|가|을|를|도|로)?\s*"
    rf"(?:{_DISCOVERY_COUNT}(?:까지만|만|을|를)?\s*)?"
    rf"(?:(?:{_DISCOVERY_ASK})\s*)?(?:(?:좀|같이|함께|간단히)\s*)?(?:{_DISCOVERY_VERB})?\s*$",
    re.I,
)
_REGION_NAMES = r"국내|한국|우리나라|해외|미국|일본|중국|대만|영국|독일|프랑스|유럽|캐나다|인도|호주|베트남"
_DISCOVERY_REGION = re.compile(rf"(?<!\S)({_REGION_NAMES})(?:\s*내|에서|(?:와|과)(?=\s+(?:{_REGION_NAMES})\b))?(?=\s|$)")
_DISCOVERY_PREFIX = re.compile(
    r"^(?:(?:안녕(?:하세요)?|아니(?:요)?|아뇨|그럼|그러면|그런데|근데|이번엔|이번에는|이번에|다음은|"
    r"혹시|다른\s*질문인데|다른\s*질문으로)\s*[,，]?\s+)+"
)
_BACKGROUND_END = re.compile(r"(?<=[가-힣])(?:는데|은데|운데|한데|던데|지만|다면|이라면|더라면|지면|을\s*때|\s+때|는\s*상황에서)(?:[,，]\s*|\s+)")
_DISCOVERY_REFERENT = re.compile(
    r"(?:(?:이|그|해당)\s*(?:제품|산업|업종|업계|테마)?|이거|그거|저거|그건|이건|어떤|어느|요즘|최근|관련|더|다른|"
    r"추가(?:로)?|그\s*중(?:에서)?|이\s*중(?:에서)?|그\s*가운데)"
)
_DISCOVERY_RESTRICTION = re.compile(
    r"(?P<ranking>제일\s*많이|가장\s*많이|(?:매출|판매량|생산량|수익률|점유율)\s*기준|"
    r"상위\s*\d+|최다|최대\s*(?:생산|제조|판매)|1위|(?:매출|판매량|생산량|점유율)\s*순위)|"
    r"(?P<selection>빼고|제외(?:하고|한)|말고)"
)
_DISCOVERY_ROLE = re.compile(
    r"(?P<manufacturing>제조|생산|양산)(?:하는|한|해온|하고\s*있는|(?:\s*중인))?|"
    r"(?P<development>개발|구현|작성|짜)(?:하는|한|해온|는|온|하고\s*있는)?|"
    r"(?P<operation>운영)(?:하는|한|해온|하고\s*있는)?|"
    r"(?P<supply>공급|납품)(?:하는|한|해온|하고\s*있는|(?:\s*중인))?|"
    r"(?P<release>출시)(?:하는|한|해온|하고\s*있는)?|"
    r"(?P<distribution>유통|판매|파는)(?:하는|한|해온)?|"
    r"(?P<direct>만드는|만든|만들어\s*온)"
)
# A role counts as requested only in a verb or company-noun form ("제조하는", "개발사").
# A bare noun such as "운영 부담" describes the user's situation, not the company's role.
_ROLE_TAIL = r"(?=\s*(?:하는|한|해\s*온|해온|하고\s*있는|중인|사(?![가-힣])|업체|기업|회사|상장사))"
_REQUESTED_ROLE = re.compile(
    rf"(?P<manufacturing>제조|생산|양산){_ROLE_TAIL}|"
    rf"(?P<development>개발|구현){_ROLE_TAIL}|"
    rf"(?P<operation>운영){_ROLE_TAIL}|"
    rf"(?P<supply>공급|납품){_ROLE_TAIL}|"
    r"(?P<release>출시(?=\s*(?:하는|한|해\s*온|해온|하고\s*있는))|선보(?:인|이는))|"
    r"(?P<direct>만드는|만든|만들어\s*온)"
)
_BUSINESS_ACTIVITY = re.compile(r"사업(?:을)?\s*(?:하는|한|하고\s*있는|(?:영위|전개)하(?:는|고\s*있는))$")
_ACTIVITY_MODIFIER = r"직접|자체(?:적으로)?|실제로|실제"
_OWN_PRODUCTION = re.compile(r"(?:^|\s)(?:직접|자체(?:적으로)?)(?=\s|$)")
_ACTIVITY_START = re.compile(r"^(?:직접|실제로)\s+")
_ACTIVITY_END = re.compile(rf"(?:^|\s|(?<=[을를]))(?:{_ACTIVITY_MODIFIER})(?:\s+(?:{_ACTIVITY_MODIFIER}))*$")
_DISCOVERY_OBJECT_ACTION = re.compile(
    r"(?:(?P<topic_before>.+?)(?:은|는|을|를)\s*)?"
    rf"(?:어떤|어느)\s*(?:{_DISCOVERY_ORGANIZATION})(?:들)?(?:이|가|에서)?\s*"
    r"(?:(?P<topic_after>.+?)(?:을|를)\s*)?"
    rf"(?:(?P<activity_modifiers>(?:{_ACTIVITY_MODIFIER})(?:\s+(?:{_ACTIVITY_MODIFIER}))*)\s+)?"
    r"(?P<action>만들|만드|제조|생산|양산|개발|운영|공급|납품|출시|판매|유통|팔)"
    r"(?:어|어요|지|까|나요|는지|(?:하)?고\s*있(?:어(?:요)?|나요)|해|해요|하지|할까|합니까)?"
    rf"(?:\s*(?:좀\s*)?{_DISCOVERY_VERB})?$"
)
_DISCOVERY_TITLE_ROLE = {
    "제조": "manufacturing", "생산": "manufacturing", "양산": "manufacturing",
    "개발": "development", "운영": "operation", "공급": "supply", "납품": "supply", "출시": "release",
    "유통": "distribution", "판매": "distribution",
}
_DIGITAL_PRODUCT = re.compile(
    r"(?:앱|어플(?:리케이션)?|애플리케이션|소프트웨어|프로그램|플랫폼|서비스|게임|"
    r"솔루션|운영체제|알고리즘|콘텐츠|(?<![a-z])(?:app|software|platform|saas))$", re.I,
)
_COMPOUND_TOPIC = re.compile(
    r"알려\s*줘|설명해\s*줘|추천해\s*줘|작성해\s*줘|그리고|(?:하는|치는|이는)\s*(?:법|방법)(?:이랑|과|도)?"
    r"|(?:^|\s)(?:주가|실적|뉴스)(?:와|과|도)\s+"
)
_VALID_TOPIC = re.compile(r"[가-힣A-Za-z0-9][가-힣A-Za-z0-9 ·&+()/.-]{0,70}")
_ORGANIZATION_FILTER = rf"(?:{_DISCOVERY_ORGANIZATION})(?:들)?\s*(?:중에서|중)"
_TOPIC_LISTING = re.compile(rf"^(?:비\s*)?상장(?:한|된)?(?:\s+{_ORGANIZATION_FILTER})?\s+|\s+(?:비\s*)?상장(?:한|된)?$")
_TRAILING_EXCLUSION = re.compile(r"[.!?,，]\s*[^.!?,，]{1,30}?(?:빼고|제외(?:하고|해\s*줘))\s*[.!?？]?$")
_DEFERRED_REQUEST = re.compile(r"[.!?,，]\s*(?:주가|실적|뉴스|시세)(?:은|는)\s*나중에\s*(?:볼게|물어볼게)\s*[.!?？]?$")
_BUYER_IN_PRODUCT = re.compile(
    r"(?P<buyer>[가-힣A-Za-z0-9][가-힣A-Za-z0-9 ·&().-]{1,29}?)(?:에게|에)\s+(?P<product>.+)"
)


def _discovery_role_from_subject(subject: str) -> tuple[str, str]:
    if business := _BUSINESS_ACTIVITY.search(subject):
        return subject[:business.start()].strip(), "business"
    possible_role = next((role for role in _DISCOVERY_ROLE.finditer(subject) if role.end() == len(subject)), None)
    if possible_role is None:
        return subject, ""
    role = possible_role.lastgroup or ""
    # A short noun such as '공급' or '운영' can be part of the product name.
    # Compound role nouns are handled by the company phrase, so only detach
    # this noun when it was an independent token.
    word_start = possible_role.start()
    if len(possible_role.group()) == 2 and word_start and not subject[word_start - 1].isspace():
        return subject, ""
    return subject[:word_start].strip(), role


def _strip_discovery_particle(subject: str, *, consonant: str, vowel: str) -> str:
    if len(subject) < 2 or subject[-1] not in {consonant, vowel}:
        return subject
    preceding = subject[-2]
    if "가" <= preceding <= "힣":
        expected = consonant if (ord(preceding) - ord("가")) % 28 else vowel
        if subject[-1] != expected:
            return subject
    return subject[:-1].rstrip()


_SECTOR_SUFFIX_SPACED = re.compile(r"(?:\s+(?:사업|산업|업종|분야|부문|업계|테마))+$")
_SECTOR_SUFFIX_ATTACHED = re.compile(r"(?P<root>.+?)(?P<suffix>사업|산업|업종|분야|부문|업계|테마)$")
_PROTECTED_ATTACHED_INDUSTRY_ROOTS = frozenset({
    "방위", "부동", "수", "축", "임", "광", "농", "어", "공", "상",
    "제조", "서비스", "금융", "건설", "운송", "통신", "유통", "숙박", "음식",
})
_NON_BUSINESS_PLACE_SUBJECT = re.compile(
    r"(?:가볼\s*만\s*한|놀러\s*갈|여행\s*(?:갈|하기\s*좋은)|구경\s*할|데이트\s*할|쉬기\s*좋은|살기\s*좋은|유명한|좋은|예쁜|멋진)$"
)


def business_topic(subject: str) -> str:
    cleaned = _SECTOR_SUFFIX_SPACED.sub("", subject).strip()
    while True:
        match = _SECTOR_SUFFIX_ATTACHED.fullmatch(cleaned)
        if not match:
            break
        root = match["root"].strip()
        suffix = match["suffix"]
        if len(root) < 2:
            break
        if suffix == "산업" and root in _PROTECTED_ATTACHED_INDUSTRY_ROOTS:
            break
        cleaned = _SECTOR_SUFFIX_SPACED.sub("", root).strip()
    return cleaned


def _discovery_request(
    subject: str, role: str, *, listed: bool = False, count: str | None = None, activity_modifiers: str = "",
) -> dict[str, str | bool | int] | None:
    request: dict[str, str | bool | int] = {"topic": "", "listedOnly": listed, "role": role or "direct"}
    if restriction := _DISCOVERY_RESTRICTION.search(subject):
        request["unsupported"] = restriction.lastgroup or "selection"
        if restriction.lastgroup == "ranking":
            subject = _DISCOVERY_RESTRICTION.sub("", subject).strip()
        elif restriction.group() in {"빼고", "말고"}:
            subject = subject[restriction.end():].strip()
    regions = {match[1] for match in _DISCOVERY_REGION.finditer(subject)}
    if len(regions) == 1:
        request["region"] = regions.pop()
    elif regions:
        request["unsupported"] = "selection"
    subject = _DISCOVERY_REGION.sub("", subject).strip()
    subject = re.sub(rf"^(?:상장\s*)?{_ORGANIZATION_FILTER}\s+|\s+(?:관련\s*)?{_ORGANIZATION_FILTER}$", "", subject)

    if role:
        request["explicitRole"] = True
        if role == "distribution":
            request.update(role="direct", unsupported="distribution")
        if modifiers := _ACTIVITY_START.match(subject):
            activity_modifiers = f"{activity_modifiers} {modifiers[0]}"
            subject = subject[modifiers.end():]
        if modifiers := _ACTIVITY_END.search(subject):
            activity_modifiers = f"{activity_modifiers} {modifiers[0]}"
            subject = subject[:modifiers.start()].strip()
        subject = _strip_discovery_particle(subject, consonant="을", vowel="를")
        if role == "supply" and (supply := _BUYER_IN_PRODUCT.fullmatch(subject)):
            request["buyer"] = supply["buyer"].strip()
            subject = supply["product"].strip()
        elif role == "supply" and subject.endswith(("에", "에게")):
            request["buyer"] = re.sub(r"(?:에게|에)$", "", subject).strip()
            request["unsupported"] = "buyer"
            subject = str(request["buyer"])
    subject = " ".join(subject.split())
    # Strip trailing generic sector labels ('사업/산업/업종/분야/부문/업계/테마')
    # both for general lookups and explicit roles (e.g. '방산 사업 제조사' -> '방산').
    subject = business_topic(subject)
    if (not _VALID_TOPIC.fullmatch(subject) or _DISCOVERY_REFERENT.fullmatch(subject)
            or re.match(r"^(?:그\s*중|그\s*가운데|이\s*중)(?:에서)?(?:\s|$)", subject)
            or _COMPOUND_TOPIC.search(subject)):
        return None
    if role == "direct":
        # "만들다" describes production for goods and development or operation
        # for digital services. Broad "관련 기업" requests retain a wider role.
        request["role"] = "development" if _DIGITAL_PRODUCT.search(subject) else "manufacturing"
    elif role == "business":
        request["role"] = "direct"
    elif role in {"development", "operation"}:
        request.update(role="development", serviceActivity=role)
    if request["role"] == "manufacturing" and _OWN_PRODUCTION.search(activity_modifiers):
        request["ownProduction"] = True
    request["topic"] = subject
    if count is not None:
        request["limit"] = int(count) if count.isdigit() else _DISCOVERY_COUNT_WORDS[count]
    return request


def company_discovery_request(message: str) -> dict[str, str | bool | int] | None:
    """Extract the product, role and constraints from an explicit enterprise lookup."""
    # Pasted chat text may carry a single opening quote or quotes around the
    # whole request. Leave punctuation inside product names untouched.
    message = unicodedata.normalize("NFKC", message).strip().strip("\"'“”‘’「」『』").strip()
    if is_non_financial_place_query(message):
        return None
    message = _DEFERRED_REQUEST.sub("", message)
    exclusion = _TRAILING_EXCLUSION.search(message)
    if exclusion:
        message = message[:exclusion.start()]
    phrase = _DISCOVERY_PREFIX.sub("", message.strip()).strip().rstrip("?？.!！").rstrip()
    if object_question := _DISCOVERY_OBJECT_ACTION.fullmatch(phrase):
        subject = object_question["topic_before"] or object_question["topic_after"] or ""
        action = object_question["action"]
        role = _DISCOVERY_TITLE_ROLE.get(action, "distribution" if action == "팔" else "direct")
        request = _discovery_request(subject, role, activity_modifiers=object_question["activity_modifiers"] or "")
        if request and exclusion:
            request["unsupported"] = "selection"
        return request
    match = _COMPANY_DISCOVERY.search(phrase)
    if not match:
        return None
    subject = phrase[:match.start()].strip()
    background = ""
    boundaries = list(_BACKGROUND_END.finditer(subject))
    if boundaries and (target := subject[boundaries[-1].end():].strip()):
        background = subject[:boundaries[-1].end()].strip(" ,，")
        subject = target
    title = re.sub(r"\s+", "", match["organization"])
    if re.fullmatch(_QUALIFIED_TOPIC_STOCK, title) and not subject:
        return None
    if title.startswith(("관련된", "관련해서")):
        subject = re.sub(r"(?:이랑|랑)$", "", subject).rstrip()
        subject = _strip_discovery_particle(subject, consonant="과", vowel="와")
    if title == "테마주" and (not subject or re.fullmatch(
        r"(?:(?:요즘|지금|최근|오늘|어떤|어느|전체|좋은|괜찮은|유망한|주목받는|뜨는|인기|"
        r"(?:살|볼|뜰|오를|투자할|추천할|주목할|눈여겨볼|관심\s*가질|관심\s*갈)\s*만한)\s*)+",
        subject,
    )):
        return None
    listed = bool(re.fullmatch(_DISCOVERY_LISTED, title))
    private = bool(re.fullmatch(_DISCOVERY_PRIVATE, title))
    role_from_title = next((role for prefix, role in _DISCOVERY_TITLE_ROLE.items() if prefix in title), "")
    # Strip modifiers before testing whether the subject ends in a role.
    regions = [region[1] for region in _DISCOVERY_REGION.finditer(subject)]
    subject = _DISCOVERY_REGION.sub("", subject).strip()
    if listing_filter := _TOPIC_LISTING.search(subject):
        private = private or listing_filter.group().lstrip().startswith("비")
        listed = not private
        subject = _TOPIC_LISTING.sub("", subject).strip()
    if role_from_title:
        subject = re.sub(rf"\s*(?:관련\s*)?{_ORGANIZATION_FILTER}$", "", subject)
    related = re.search(r"\s*관련(?P<attributive>된)?$", subject)
    if related:
        subject = subject[:related.start()].rstrip()
        for consonant, vowel in (("과", "와"), ("을", "를")):
            cleaned = _strip_discovery_particle(subject, consonant=consonant, vowel=vowel)
            if cleaned != subject:
                subject = cleaned
                break
    subject, role_from_subject = _discovery_role_from_subject(subject)
    if not role_from_subject and (activity := re.fullmatch(r"(.+?[을를])\s+(?:직접\s+)?(?:하는|영위하는)", subject)):
        subject = activity[1]
        role_from_subject = "business"
    role = role_from_title or role_from_subject
    if role == "distribution" and title in {"곳", "데"}:
        return None
    if title in {"곳", "데"} and not (listed or private or role or related):
        if not subject or _NON_BUSINESS_PLACE_SUBJECT.search(subject):
            return None
    if not (listed or private or role or related or (regions and (match["count"] or "어디" in match[0]))):
        return None
    request = _discovery_request(" ".join((*regions, subject)), role, listed=listed, count=match["count"])
    if request:
        if background and not role:
            request["background"] = background
            # If semantic planning is unavailable, a sector explicitly named
            # in both clauses still supports a business lookup for that sector.
            if re.search(rf"(?<!\w){re.escape(str(request['topic']))}\s*(?:사업|산업|시장|분야|업종|테마)", background, re.I):
                request["defaultRelation"] = "business"
        if match["only"]:
            request["onlyMatching"] = True
        if exclusion:
            request["unsupported"] = "selection"
        elif private:
            request["unsupported"] = "private_listing"
        elif title == "수혜주":
            request["unsupported"] = "beneficiary"
    return request


def _requested_role(message: str, topic: str, role: str) -> str:
    """Keep a model-proposed role only when the user asked for that role in the question."""
    if role == "direct":
        return role
    mentioned_roles = {match.lastgroup for match in _REQUESTED_ROLE.finditer(message)}
    if "direct" in mentioned_roles:  # The product type determines the meaning of "만들다".
        mentioned_roles.add("development" if _DIGITAL_PRODUCT.search(topic) else "manufacturing")
    if "operation" in mentioned_roles:
        mentioned_roles.add("development")
    return role if role in mentioned_roles else "direct"


DOMESTIC_REGIONS = frozenset({"국내", "한국", "대한민국", "우리나라"})


def has_region_constraint(request: dict) -> bool:
    """A domestic region on a listed-company request repeats the listing scope and narrows nothing."""
    region = request.get("region")
    return bool(region) and not (request.get("listedOnly") and region in DOMESTIC_REGIONS)


def inferred_discovery_request(message: str, topic: str, role: str, *, anchored: bool = False) -> dict | None:
    """Reapply the request's restrictions to a model-extracted search topic."""
    compact_topic = re.sub(r"\s+", "", topic).casefold()
    if not compact_topic or (not anchored and compact_topic not in re.sub(r"\s+", "", message).casefold()):
        return None
    if known := company_discovery_request(message):
        if known.get("unsupported") or not anchored:
            return known
        request = _discovery_request(topic, "", listed=known["listedOnly"])
        if not request:
            return None
        if not known.get("explicitRole"):
            role = _requested_role(message, topic, role)
        return {**known, "topic": request["topic"], "role": known["role"] if known.get("explicitRole") else role}
    # A search hint cannot stand in for a requested buyer, exclusion, count, or ranking.
    if (_DISCOVERY_RESTRICTION.search(message)
            or re.search(rf"비\s*상장|수혜주|(?:에게|에)\s+.+(?:공급|납품)|{_DISCOVERY_COUNT}", message)):
        return None
    modifiers = " ".join(re.findall(r"직접|자체(?:적으로)?", message))
    if modifiers:
        explicitly_making = (
            re.search(r"(?:직접|자체(?:적으로)?)\s*(?:제조|생산|양산)", message)
            or (not _DIGITAL_PRODUCT.search(topic)
                and re.search(r"(?:직접|자체(?:적으로)?)\s*(?:만들|만든|만드)", message))
        )
        if role == "direct" or (explicitly_making and role != "manufacturing"):
            return None
    if anchored:
        role = _requested_role(message, topic, role)
    regions = [match[1] for match in _DISCOVERY_REGION.finditer(message)]
    return _discovery_request(
        " ".join((*regions, topic)), "" if role == "direct" else role,
        listed=bool(re.search(r"상장|주식|관련주|종목|테마주|추천", message)) or role == "direct",
        activity_modifiers=modifiers,
    )


def has_financial_subject(message: str) -> bool:
    return bool(_FINANCIAL_CUES.search(message))


def has_industry_concept(message: str) -> bool:
    return bool(_INDUSTRY_CONCEPT.search(message))


def _out_of_scope_topic(message: str) -> str:
    if company_discovery_request(message):
        return ""
    if task := _GENERAL_TASK.search(message):
        return task.lastgroup or ""
    has_fin = has_financial_subject(message)
    if not has_fin:
        if _WEATHER.search(message):
            return "weather"
        if _SHOPPING.search(message):
            return "shopping"
        if _REPAIR.search(message):
            return "repair"
        if _GENERAL_DEFINITION_SUBJECT.search(message):
            return "general_topic"
        if category := classify_non_financial_category(message, has_financial=False):
            return category
    return ""


def scope_guidance_plan(
    mode: str,
    message: str,
    *,
    can_resume_analysis: bool,
    mentioned_company: dict | None = None,
) -> ScopeBridgePlan:
    if mode != "out_of_scope":
        return ScopeBridgePlan(text=SCOPE_NOTICES[mode], suggestions=[], pending_action=None, category=mode)
    topic = _out_of_scope_topic(message.lower())
    return build_scope_bridge(
        topic,
        message,
        can_resume_analysis=can_resume_analysis,
        has_financial=has_financial_subject(message.lower()),
        mentioned_company=mentioned_company,
    )


def scope_guidance(mode: str, message: str, *, can_resume_analysis: bool) -> tuple[str, list[dict[str, str]]]:
    plan = scope_guidance_plan(mode, message, can_resume_analysis=can_resume_analysis)
    return plan.text, plan.suggestions


def scoped_request(message: str) -> tuple[str, str]:
    """Keep a separable financial request intact; otherwise classify the whole request."""
    parts = [part.strip() for part in _REQUEST_SEPARATOR.split(message) if part.strip()]
    outside = [_out_of_scope_topic(part.lower()) for part in parts]
    if any(outside):
        financial = [part for part, rejected in zip(parts, outside)
                     if not rejected and (has_financial_subject(part.lower()) or company_discovery_request(part))]
        if len(parts) == 2 and len(financial) == 1:
            return financial[0], ""
        return message, "scope_clarification" if financial else "out_of_scope"
    return message, ""
