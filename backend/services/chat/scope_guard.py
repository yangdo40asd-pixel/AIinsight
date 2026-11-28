"""Intent-first guardrails separating non-financial requests from stock/theme routing."""
from __future__ import annotations

import re
import unicodedata


_ASCII_GREETING_META = re.compile(r"(?<![a-z])(?:hi|hello|mock)(?![a-z])", re.I)
_KOREAN_GREETING_META = re.compile(
    r"(?:^|\s)(?:안녕(?:하세요|하십니까|하세용)?|반가워(?:요)?|반갑습니다|하이(?:요)?|"
    r"고마워(?:요)?|감사합니다|감사해요|오케이|알겠어(?:요)?|알겠습니다)(?:$|\s|[?？!！.,~])"
    r"|(?:넌|너는?|당신은?|여기는?|이\s*(?:서비스|챗봇|앱)(?:은|는)?)\s*(?:누구|뭐|무슨\s*기능)"
    r"|^(?:누구(?:야|세요|인가요)|무슨\s*기능(?:이\s*있어|이야)?|도움말|사용법)(?:\s*알려\s*줘)?\s*[?？!！.]*$"
    r"|모크|목데이터|가짜\s*데이터|실제\s*데이터|무슨\s*데이터|어디\s*데이터|데이터\s*출처|자료\s*출처|출처가\s*뭐"
)

# Everyday weather remarks/feelings (distinct from forecast lookups handled by question_scope._WEATHER)
_WEATHER_CASUAL = re.compile(
    r"(?:날씨|오늘|요즘|바깥|밖|아침|저녁|밤|겨울|여름)?\s*"
    r"(?:(?:너무|엄청|진짜|되게|많이|좀|완전|계속)?\s*"
    r"(?:추워|춥다|춥네|추웠|쌀쌀해|얼어\s*죽|손\s*시려|한파\s*(?:심|때문|너무)|영하|"
    r"더워|덥다|덥네|더웠|무더워|찜통|폭염\s*(?:심|때문|너무)|열대야|"
    r"미세먼지\s*(?:심|나빠|최악|너무)|황사\s*(?:심|너무)|"
    r"비\s*(?:가|도)?\s*(?:많이|너무|계속|주륵|쏟아)|눈\s*(?:이|도)?\s*(?:많이|너무|계속|쌓)|"
    r"장마\s*(?:시작|길|너무)|태풍\s*(?:온대|심|무섭)))"
)

_FOOD_EVERYDAY = re.compile(
    r"칼로리|열량|영양\s*성분|다이어트\s*식단|살\s*(?:찌|빠지)|"
    r"(?:감자칩|초코칩|나초칩|포테이토칩|피쉬앤칩스|과자|빵|치킨|피자|커피|라면)\s*(?:칼로리|영양|다이어트)|"
    r"(?:야식\s*추천|점심\s*뭐\s*먹|저녁\s*뭐\s*먹|아침\s*뭐\s*먹)"
)

_TECH_EVERYDAY = re.compile(
    r"(?:휴대폰|핸드폰|스마트폰|아이폰|갤럭시|노트북|이어폰|태블릿|워치|보조)\s*배터리|"
    r"배터리(?:가|는)?\s*(?:빨리|금방|너무)\s*(?:닳|줄|방전)|배터리\s*(?:수명|교체\s*비용|절약|충전\s*(?:안|속도))|"
    r"로봇\s*청소기|무선\s*청소기|공기청정기\s*필터|에어컨\s*청소|와이파이\s*(?:안|끊)|블루투스\s*연결|"
    r"비밀번호\s*(?:잊|변경|찾)|오류\s*해결|설치\s*방법|컴퓨터\s*느려|폰\s*느려"
)

_COMPANY_SERVICE_CAREER = re.compile(
    r"고객\s*센터|서비스\s*센터|전화\s*번호|상담원\s*연결|(?<![a-z])a/?s(?![a-z])\s*(?:센터|비용|접수|문의|어디)|"
    r"수리\s*비|무상\s*수리|보증\s*기간|환불|교환\s*방법|배송\s*조회|매장\s*위치|영업\s*시간|"
    r"채용\s*(?:일정|공고|절차|팁)|공채|면접\s*(?:질문|후기|팁|준비)|자소서|자기소개서|"
    r"연봉\s*(?:얼마|수준|테이블)|초봉|사내\s*복지|근무\s*환경|"
    r"(?:갤럭시|아이폰|가전|냉장고|세탁기|티비|tv)\s*(?:카메라|디자인|무게|색상|성능|스펙|사용법)"
)

_TRAVEL_PLACE = re.compile(
    r"가볼\s*만\s*한\s*(?:곳|데)|놀러\s*갈\s*(?:곳|데)|여행(?:지|코스|일정|추천|가기\s*좋은)|"
    r"관광지|명소\s*추천|숙소\s*추천|호텔\s*추천|휴가\s*(?:지|추천)|데이트\s*코스"
)

_HEALTH_CASUAL = re.compile(
    r"감기\s*(?:걸렸|조심|약|증상)|몸살|독감\s*증상|목\s*아파|두통|배\s*아파|"
    r"잠이\s*안\s*와|불면증|스트레스\s*풀|운동\s*추천|병원\s*어디"
)

_TRIVIA_WEAK = re.compile(
    r"(?:영어|일본어|중국어|한국어)로\s*(?:번역|뭐야|어떻게)|번역해\s*줘|"
    r"(?:^|\s)(?:역사|세계사|한국사|(?<![a-z])history(?![a-z]))(?:\s*(?:알려|설명|공부|요약|뭐야))|"
    r"(?:이순신|세종대왕|나폴레옹|아인슈타인|뉴턴)(?:\s*(?:장군|왕))?\s*(?:누구|업적|설명|알려)|"
    r"(?:수도|인구수?)(?:가|는)\s*(?:어디|얼마|뭐)|"
    r"(?:영화|드라마|노래|음악|책|웹툰|게임)\s*(?:추천|순위|공략|줄거리)"
)

# Discourse-level guard for open-ended casual everyday utterances (feelings, cravings, daily remarks)
# Explicitly excludes task/analysis/comparison/definition requests so ambiguous tasks stay in scope_clarification.
_TASK_OR_INFO_ASK = re.compile(
    r"그려|만들어\s*줘|추천(?:해| 좀)?|알려\s*줘|설명(?:해)?|비교(?:해)?|분석(?:해)?|정리(?:해)?|요약(?:해)?|"
    r"차이(?:는|가|점)|뭐야|무엇|어떻게|어디(?:야|서|인가)|몇\s*(?:개|명|원|시|도|분)|번역|검색|찾아\s*줘|구해\s*줘|계산|줄래"
)
_CASUAL_FEELING_OR_CRAVING = re.compile(
    r"(?:먹고|마시고|가고|사고|보고|하고|쉬고|자고|놀고|떠나고|듣고|입고)\s*싶|"
    r"당긴다|당겨|당기네|당길|땡긴다|땡겨|땡기네|"
    r"피곤(?:해|하|다|하네)|졸려|졸리|힘들(?:어|다|네)|지쳤|지친다|우울(?:해|하)|심심(?:해|하)|"
    r"귀찮(?:아|다|네)|배고파|배고프|배불러|배부르|재밌(?:어|다|네)|신나|설레|짜증|속상|행복(?:해|하)|"
    r"기분(?:이|도)?\s*(?:좋|안\s*좋|나쁘|꿀꿀|최고)"
)
_CASUAL_PERSONAL_CUE = re.compile(
    r"갑자기|오늘|어제|내일|요즘|방금|아까|주말|퇴근|출근|야근|아침|점심|저녁|밤에|새벽|"
    r"진짜|너무|완전|엄청|되게|그냥|혼자|친구|가족|집에|밖에|배달|산책|운동|잠이|강아지|고양이|캠핑|러닝"
)
_CASUAL_STATEMENT_END = re.compile(
    r"(?:어졌어|어졌네|어졌다|고\s*있어|고\s*있네|려고\s*해|려고요|했어|했네|했다|였어|였네|"
    r"더라|더라고|네(?:요)?|군(?:요)?|거든(?:요)?|잖아(?:요)?|는데(?:요)?|어(?:요)?|아(?:요)?|다(?:요)?|지(?:요)?)\s*[.!~ㅋㅎㅠㅜ]*$"
)

# Everyday false-positive patterns per fixed catalog theme
_THEME_FALSE_POSITIVES: dict[str, re.Pattern[str]] = {
    "semiconductor": re.compile(
        r"감자칩|초코칩|나초칩|포테이토칩|피쉬앤칩스|옥수수칩|포커칩|카지노칩|블루칩\s*과자|"
        r"(?:폰|핸드폰|휴대폰|사진|컴퓨터|노트북|인간|뇌)\s*메모리|메모리\s*부족"
    ),
    "secondary-battery": re.compile(
        r"(?:휴대폰|핸드폰|스마트폰|아이폰|갤럭시|노트북|이어폰|태블릿|워치|보조|리모컨|시계)\s*배터리|"
        r"배터리(?:가|는)?\s*(?:빨리|금방|너무)\s*(?:닳|줄|방전)|배터리\s*(?:수명|교체|절약|충전\s*안)|"
        r"전기차\s*(?:충전소|주차장|렌트|면허|세차)"
    ),
    "robotics": re.compile(
        r"로봇\s*청소기|장난감\s*로봇|로봇\s*(?:만화|애니|영화|장난감|피규어)"
    ),
    "power-infra": re.compile(
        r"(?:팀|선수|구단|국가대표|상대|우리\s*팀|야구|축구|농구|배구)\s*전력|"
        r"전력\s*(?:보강|질주|투구|차이\s*스포츠)|"
        r"(?:집|두꺼비집|가정용)\s*차단기|차단기(?:가)?\s*내려갔"
    ),
}

# Narrow sub-industry qualifiers that belong to dynamic industry discovery rather
# than the 4 broad catalog themes (e.g., "배터리 재활용" != generic 2차전지 4종목).
_NARROW_THEME_QUALIFIERS: dict[str, re.Pattern[str]] = {
    "secondary-battery": re.compile(
        r"재활용|폐\s*배터리|리사이클|충전기|충전\s*인프라|배터리\s*진단|배터리\s*교환|배터리\s*관리\s*시스템|(?<![a-z])bms(?![a-z])",
        re.I,
    ),
    "semiconductor": re.compile(
        r"설계\s*자산|(?<![a-z])eda(?![a-z])|포토레지스트|노광\s*장비|웨이퍼\s*세정|전력\s*반도체|차량용\s*반도체",
        re.I,
    ),
    "robotics": re.compile(
        r"의료\s*로봇|수술\s*로봇|서빙\s*로봇|청소\s*로봇|배달\s*로봇|국방\s*로봇|로봇\s*소프트웨어",
        re.I,
    ),
    "power-infra": re.compile(
        r"원자력|소형\s*모듈\s*원전|(?<![a-z])smr(?![a-z])|태양광|풍력|수소\s*발전|가상\s*발전소|(?<![a-z])vpp(?![a-z])",
        re.I,
    ),
}


def normalize_guard_text(message: str) -> str:
    return unicodedata.normalize("NFKC", message or "").strip()


def is_word_boundary_greeting(message_lower: str) -> bool:
    """Detect greetings/meta questions without ASCII substring leaks ('history' -> 'hi')."""
    text = normalize_guard_text(message_lower).lower()
    if not text:
        return False
    if _ASCII_GREETING_META.search(text):
        return True
    return bool(_KOREAN_GREETING_META.search(text))


def is_non_financial_place_query(message: str) -> bool:
    """Prevent region + '곳/데' travel queries from entering company discovery."""
    text = normalize_guard_text(message)
    return bool(_TRAVEL_PLACE.search(text))


def is_non_financial_company_mention(message: str, *, has_financial: bool) -> bool:
    """Return True when a company name appears inside a customer-service/career/usage query."""
    if has_financial:
        return False
    text = normalize_guard_text(message)
    return bool(_COMPANY_SERVICE_CAREER.search(text))


def is_everyday_theme_false_positive(message: str, theme_id: str, *, has_financial: bool) -> bool:
    """Return True when a broad theme synonym is clearly used in an everyday non-financial context."""
    if has_financial:
        return False
    pattern = _THEME_FALSE_POSITIVES.get(theme_id)
    if not pattern:
        return False
    return bool(pattern.search(normalize_guard_text(message)))


def has_narrow_theme_subtopic(message: str, theme_id: str) -> bool:
    """Return True when the user asked for a specific sub-industry narrower than the 4 catalog themes."""
    pattern = _NARROW_THEME_QUALIFIERS.get(theme_id)
    if not pattern:
        return False
    return bool(pattern.search(normalize_guard_text(message)))


def is_casual_everyday_utterance(message: str, *, has_financial: bool) -> bool:
    """Detect everyday cravings, feelings, or casual personal remarks (not task or financial asks)."""
    if has_financial:
        return False
    text = normalize_guard_text(message)
    if not text or len(text) < 3 or _TASK_OR_INFO_ASK.search(text):
        return False
    if _CASUAL_FEELING_OR_CRAVING.search(text):
        return True
    if not text.endswith(("?", "？")) and len(text.split()) >= 2:
        if _CASUAL_PERSONAL_CUE.search(text) and _CASUAL_STATEMENT_END.search(text):
            return True
    return False


def classify_non_financial_category(message: str, *, has_financial: bool) -> str:
    """Classify non-financial everyday/casual queries into a coarse conversational category."""
    if has_financial:
        return ""
    text = normalize_guard_text(message)
    if not text:
        return ""
    if _COMPANY_SERVICE_CAREER.search(text):
        return "company_service_career"
    if _TRAVEL_PLACE.search(text):
        return "travel_place"
    if _TECH_EVERYDAY.search(text):
        return "tech_everyday"
    if _FOOD_EVERYDAY.search(text):
        return "food_everyday"
    if _HEALTH_CASUAL.search(text):
        return "health_casual"
    if _WEATHER_CASUAL.search(text):
        return "weather_casual"
    if _TRIVIA_WEAK.search(text):
        return "trivia_weak"
    if is_casual_everyday_utterance(text, has_financial=False):
        return "casual_chat"
    return ""
