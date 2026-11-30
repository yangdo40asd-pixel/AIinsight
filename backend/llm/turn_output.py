"""Read small model decisions without letting them supply tools, links or IDs."""
from __future__ import annotations

import json
import re


DECISIONS_MARKER = "\n[선택 결과]"
_TRAILING_DECISIONS = re.compile(r'\s*(?:[\[*`]*선택\s*결과[\]*`:：]*\s*)?(\{\s*"actions"\s*:[^{}]*\})\s*$', re.S)


INTENT_ROUTES = (
    "catalog_theme", "industry_discovery", "financial_concept", "market_summary", "market_brief",
    "casual_chat", "scope_clarification",
)
INTENT_ROLES = ("direct", "manufacturing", "development", "supply", "release")
CATALOG_INTENT_IDS = ("semiconductor", "robotics", "secondary-battery", "power-infra")
_INTENT_TOPIC = re.compile(r"[가-힣A-Za-z0-9][가-힣A-Za-z0-9 ·&+()/.-]{0,39}")
_INTENT_FORBIDDEN = re.compile(r"(?<!\d)\d{6}(?!\d)|추천|매수|매도|수혜주|대장주|테마주|관련주|목표가|급등")
_RATIONALE_FORBIDDEN = re.compile(
    r"(?<!\d)\d{6}(?!\d)|\d\s*(?:%|원|배|달러)|매수|매도|목표\s*(?:주가|가)|대장주|수혜주|관련주|https?://"
)
# Payload-specific JSON size limits. A multi-domain route and a grounded selection carry more
# fields than the compact planner outputs that keep the 2,000-character default.
INTENT_ROUTE_MAX_CHARS = 4_000
GROUNDED_SELECTION_MAX_CHARS = 6_500
_GENERIC_ANCHORS = {"회사", "기업", "업체", "사업", "종목", "주식", "관련", "상장사", "추천", "알려줘", "요즘", "최근"}


def intent_anchor_in_question(question: str, anchor: str) -> bool:
    words = re.findall(r"[가-힣A-Za-z0-9]{2,}", anchor)
    return bool(anchor and len(anchor) <= 32 and anchor.casefold() in " ".join(question.split()).casefold()
                and any(word not in _GENERIC_ANCHORS for word in words))


def clean_intent_topic(topic: str) -> str:
    return " ".join(topic.strip().strip("\"'“”‘’").split())


def _valid_intent_topic(topic: object) -> bool:
    return (isinstance(topic, str) and bool(_INTENT_TOPIC.fullmatch(clean_intent_topic(topic)))
            and not _INTENT_FORBIDDEN.search(topic))


def _valid_intent_hints(hints: object) -> bool:
    return isinstance(hints, list) and len(hints) <= 5 and all(isinstance(hint, str) and len(hint) <= 40 for hint in hints)


def validate_intent_route(text: str, *, question: str = "") -> list[str]:
    decision = read_json(text, max_length=INTENT_ROUTE_MAX_CHARS)
    route = decision.get("route")
    if route not in INTENT_ROUTES:
        return ["invalid_intent_route"]
    rationale = decision.get("themeRationale", "")
    if (not isinstance(rationale, str) or len(rationale) > 240 or _RATIONALE_FORBIDDEN.search(rationale)
            or any(char in rationale for char in "<>\r\n")):
        return ["invalid_intent_rationale"]
    anchor = decision.get("anchorSpan", "")
    if not isinstance(anchor, str) or len(anchor) > 32:
        return ["invalid_intent_anchor"]
    if anchor and question and not intent_anchor_in_question(question, " ".join(anchor.split())):
        return ["ungrounded_intent_anchor"]
    if route == "catalog_theme":
        if decision.get("catalogThemeId") not in CATALOG_INTENT_IDS or not anchor.strip():
            return ["invalid_intent_catalog_theme"]
    if route == "industry_discovery":
        if not _valid_intent_topic(decision.get("topic")):
            return ["invalid_intent_topic"]
        # An omitted role means "direct": the prompt asks for a role only when the user states one.
        if decision.get("role", "direct") not in INTENT_ROLES:
            return ["invalid_intent_role"]
        if not _valid_intent_hints(decision.get("searchHints", [])):
            return ["invalid_intent_hints"]
        seeds = decision.get("candidateSeeds", [])
        if not isinstance(seeds, list) or len(seeds) > 6 or any(
            not isinstance(seed, str) or not 2 <= len(seed.strip()) <= 26 for seed in seeds
        ):
            return ["invalid_intent_route_candidate_seeds"]
        if any(
            _INTENT_FORBIDDEN.search(seed) or not re.fullmatch(r"[가-힣A-Za-z0-9㈜ .&()+·-]+", seed.strip())
            for seed in seeds
        ):
            return ["forbidden_intent_route_candidate_seed"]
        if findings := _validate_intent_domains(decision.get("domains", [])):
            return findings
        axes = decision.get("altAxes", [])
        if not isinstance(axes, list) or len(axes) > 2 or any(
            not isinstance(axis, dict) or not _valid_intent_topic(axis.get("topic"))
            or not _valid_intent_hints(axis.get("searchHints", []))
            or not _valid_seed_list(axis.get("candidateSeeds", []), 4) for axis in axes
        ):
            return ["invalid_intent_axes"]
        if any(_forbidden_seed(seed) for axis in axes for seed in axis.get("candidateSeeds") or ()):
            return ["forbidden_intent_route_candidate_seed"]
    return []


def _valid_seed_list(seeds: object, limit: int) -> bool:
    return isinstance(seeds, list) and len(seeds) <= limit and all(
        isinstance(seed, str) and 2 <= len(seed.strip()) <= 26 for seed in seeds
    )


def _forbidden_seed(seed: str) -> bool:
    return bool(_INTENT_FORBIDDEN.search(seed) or not re.fullmatch(r"[가-힣A-Za-z0-9㈜ .&()+·-]+", seed.strip()))


def _validate_intent_domains(domains: object) -> list[str]:
    """Open situations may be split into at most three concrete business domains."""
    if domains in (None, []):
        return []
    if not isinstance(domains, list) or len(domains) > 3:
        return ["invalid_intent_domains"]
    for domain in domains:
        if not isinstance(domain, dict):
            return ["invalid_intent_domains"]
        topic, purpose = domain.get("topic"), domain.get("purpose", "")
        if (not _valid_intent_topic(topic) or not 2 <= len(clean_intent_topic(topic)) <= 30
                or not isinstance(purpose, str) or len(purpose.strip()) > 120
                or not isinstance(domain.get("searchHints", []), list) or len(domain.get("searchHints", [])) > 4
                or not _valid_intent_hints(domain.get("searchHints", []))
                or not _valid_seed_list(domain.get("candidateSeeds", []), 3)):
            return ["invalid_intent_domains"]
        if (_RATIONALE_FORBIDDEN.search(purpose) or any(char in purpose for char in "<>\r\n")
                or any(_INTENT_FORBIDDEN.search(hint) for hint in domain.get("searchHints", []))
                or any(_forbidden_seed(seed) for seed in domain.get("candidateSeeds", []))):
            return ["forbidden_intent_domain"]
    return []


def read_json(text: str, *, max_length: int = 2_000) -> dict:
    text = text.strip()
    if text.startswith("```json\n") and text.endswith("```"):
        text = text[8:-3].strip()
    if len(text) > max_length:
        return {}
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def validate_turn_plan(text: str, request: dict) -> list[str]:
    decision = read_json(text)
    operation = decision.get("operation")
    target = decision.get("target")
    if not isinstance(operation, str) or not isinstance(target, str):
        return ["invalid_turn_plan"]
    if set(decision) != {"operation", "target"} or target not in request["options"].get(operation, ()):
        return ["unavailable_turn_operation"]
    return []


def validate_topic_plan(text: str) -> list[str]:
    decision = read_json(text)
    relation, terms = decision.get("relation"), decision.get("searchTerms")
    if (set(decision) != {"relation", "searchTerms"} or relation not in ("business", "event")
            or not isinstance(terms, list) or len(terms) > 2
            or not all(isinstance(term, str) and re.fullmatch(r"[가-힣A-Za-z0-9][가-힣A-Za-z0-9 ]{1,19}", term)
                       for term in terms) or (relation == "business" and terms)):
        return ["invalid_topic_plan"]
    return []


_COMPANY_NAME = re.compile(r"[가-힣A-Za-z][가-힣A-Za-z0-9 .&()+·-]{1,34}")
_PERFORMED = (
    r"(?:하(?:고|며|는|여|였|다)|해|했|합니|한다|한(?=\s*(?:적|경험|제품|사례))|"
    r"\s*중(?:이(?:다|며|고|라)|입니다|(?=\W|$))|(?:을|를)?\s*(?:시작|개시)했)"
)
_PRODUCTION_BUSINESS = r"\s*(?:(?:을|를)\s*주(?:요|된)\s*사업으로|사업(?:을|으로))\s*(?:영위|하고)"
_MAKING_SERIES = r"(?:제조|생산|양산)(?:\s*(?:·|/|및)\s*(?:제조|생산|양산))?"
_ACTION_CLAIM = {
    "manufacturing": re.compile(
        rf"^{_MAKING_SERIES}(?:\s*(?:[·및]\s*)?(?:판매|공급|유통))?(?:{_PERFORMED}|{_PRODUCTION_BUSINESS}|(?:해|하여)\s*(?:판매|공급){_PERFORMED}|입니다|이다)"
        r"|^만들(?:고|며|어|었|었다|어\s*(?:판매|공급|내|오|왔))|^만든다|^만듭니다"
    ),
    "development": re.compile(rf"^(?:개발|운영){_PERFORMED}"),
    "supply": re.compile(rf"^(?:공급|납품){_PERFORMED}"),
    "release": re.compile(
        rf"^출시{_PERFORMED}|^선보(?:였|였으며|였다|인다|이고|이며|여)|^내놓(?:았|았다|으며|는다)|^내놨"
    ),
    "business": re.compile(
        rf"^(?:사업(?:을|를|으로)?\s*(?:영위|전개|운영|확대|수행)|주(?:요|력)\s*사업으로\s*(?:영위|전개|하)|"
        rf"(?:수주|수출)(?:을|를)?\s*(?:확대|달성|이어가|기록)|수주{_PERFORMED}|수출{_PERFORMED}|"
        rf"제조|생산|양산|개발|운영|공급|납품)(?:{_PERFORMED}|{_PRODUCTION_BUSINESS}|(?:하며|하고|했|한다|중|이다|입니다))?"
    ),
}
_SERVICE_ACTIVITY_CLAIM = {
    "development": re.compile(rf"^개발{_PERFORMED}"),
    "operation": re.compile(rf"^운영{_PERFORMED}"),
}
_UNCONFIRMED_ACTIVITY = re.compile(
    r"(?:하지|하지는|하진|있지|있지는)\s*(?:않|못)|(?:이|가)\s*아니|"
    r"(?:할|될)\s*(?:예정|계획|가능성|수)|(?:하기|하는\s*것)을?\s*(?:검토|논의|제안)|"
    r"하고\s*싶|(?:사실이|사실은)\s*아니|(?:적이|적은)\s*없|(?:를|을)?\s*(?:중단|보류)했|상용화\s*이전"
)
_THIRD_PARTY_ACTIVITY = re.compile(
    rf"^(?:{_MAKING_SERIES}|개발|운영|공급|납품|출시)(?:\s*[·및]\s*판매)?하(?:는|던|고\s*있는)\s*"
    r"(?:[가-힣]{0,6})?(?:기업|업체|회사|공장|사업부|법인|조직|곳)(?!\s*(?:입니다\b|이다\b))"
)
_ACTION_END = re.compile(r"[,;]|\s(?:이어|한편|이후|또한|다만)\s|(?:있으며|했으며)(?=\s)")
_ACTIVITY_PREFIX = r"(?:(?:직접|자체|자체적으로|공동으로|대량으로|독자적으로|꾸준히|지속적으로|이미|현재|주로|주력으로)\s+)*"
_PRODUCT_APPOSITIVE = (
    r"(?:(?:대표|주력|인기|프리미엄|신규)\s*)?"
    r"(?:완제품|신제품|제품군?|시리즈|브랜드|라인업|모델)"
)
_DIRECT_PRODUCT = (
    rf"(?:(?:을|를|도)|의(?=\s*(?:{_PRODUCT_APPOSITIVE}|제조|생산|양산|개발|운영|출시|공급|납품)))?\s*"
    rf"(?:{_PRODUCT_APPOSITIVE}(?:인|으로|을|를)?\s+(?:(?!(?:부품|필터|소재|모듈|원료|배터리|장비|설비))[가-힣A-Za-z0-9·-]{{2,18}}(?:을|를)\s+)?)?"
    r"(?:[‘'\"“][^’'\"”]{1,32}[’'\"”](?:\s*등)?(?:을|를)?\s*)?"
    r"(?:(?:등|및\s+(?!(?:부품|필터|소재|모듈|원료))[가-힣A-Za-z0-9]{2,14})(?:을|를)?\s+)?"
)
_OTHER_ACTOR = re.compile(r"(?<![가-힣A-Za-z0-9])[가-힣A-Za-z0-9·&]{2,30}(?:(?<!하|되|있|없|받|보|쓰)는|은|이|가)\s+")
_CLAUSE_BREAK = re.compile(r"[!?。…\n]|\.(?=\s|\.|$)")


def _reported_exposure(article: dict, name: str, topic: re.Pattern[str], quote: str) -> bool:
    # Keep the whole reported relation, including qualifications and direction.
    # A price move, headline co-mention or another company's sales cannot supply it.
    metric = r"(?:수요|판매량|매출|주문량|원가|비용|수출량|공급량)"
    link = r"(?:영향으로|때문에|에\s*따라|로\s*인해|으로|로|여파로|에\s*힘입어)"
    movement = r"(?:늘|줄|증가|감소|확대|축소|상승|하락|증대|개선|악화)"
    pattern = re.compile(rf"{topic.pattern}[^,.!?;]{{0,20}}?{link}\s+(?P<business>[^,.!?;]{{0,32}}?){metric}(?:이|가|은|는|도)?\s*{movement}", re.I)
    for sentence in _CLAUSE_BREAK.split(article.get("excerpt") or ""):
        sentence = sentence.strip()
        if sentence != quote or not (relation := pattern.search(sentence)):
            continue
        actor = re.match(rf"{re.escape(name)}(?:은|는|이|가|의)\s+", sentence, re.I)
        if actor and not _OTHER_ACTOR.search(sentence[actor.end():relation.start()]) and not _OTHER_ACTOR.search(relation["business"]):
            tail = sentence[actor.end():]
            if not re.search(r"경쟁사|자회사|계열사|타사|업계\s*전체", tail) and not re.search(
                rf"(?<![가-힣])[가-힣A-Za-z0-9]{{2,20}}의\s+(?:\S+\s+)?{metric}", tail
            ):
                return True
    return False


def industry_subject_pattern(topic: str) -> re.Pattern[str]:
    """Keep the product qualifiers together and exclude Korean verb endings."""
    terms = [term for term in topic.split() if term not in {"관련", "관련된"}] or topic.split()
    if len(terms) == 1 and re.fullmatch(r"(?=[A-Za-z0-9]*[A-Za-z])[A-Za-z0-9]{2,12}", terms[0]):
        # KRX writes acronyms against Hangul, but a substring of a Latin word is a different product.
        return re.compile(rf"(?<![A-Za-z0-9]){re.escape(terms[0])}(?![A-Za-z0-9])", re.I)
    separator = r"[\s·/-]*"
    if len(terms) != len(topic.split()):
        separator += r"(?:(?:관련(?:된)?|전용|기반|공유|관리)\s+)?"
    parts = [re.sub(r"(?<=[가-힣])(?=[가-힣])", lambda _: r"\s*", re.escape(term)) for term in terms]
    return re.compile(r"(?<![가-힣A-Za-z0-9])" + separator.join(parts), re.I)


_HANGUL_COMPOUND_RIGHT_BOUNDARY = (
    r"(?=$|[^가-힣]|"
    r"(?:들)?(?:은|는|이|가|을|를|의|에서|에게|으로|로|에|와|과|도|만|까지|부터|처럼|등|류|군|용|업)(?=$|[^가-힣])|"
    r"(?:제조|생산|판매|공급|유통|사업|제품|기기|기계|장비|장치|시스템|솔루션|서비스|단말기|소자|모듈))"
)


def industry_compound_subject_pattern(topic: str) -> re.Pattern[str]:
    """Match exact product nouns, Hangul head-final compounds, and ASCII tech acronyms next to Hangul."""
    base = industry_subject_pattern(topic)
    cleaned = " ".join(term for term in topic.split() if term not in {"관련", "관련된"}).strip()
    if not cleaned or " " in cleaned or len(cleaned) < 2:
        return base
    # ASCII tech/product acronyms (e.g. POS, VAN, PG, PCB, SSD, ERP, KIOSK) often appear
    # attached to Korean nouns in KRX registries (e.g. '스마트POS', '신용카드VAN', '다층PCB').
    # Guard only against surrounding ASCII letters/digits so 'POS' never matches 'DEPOSIT'.
    if re.fullmatch(r"[A-Za-z0-9]{2,12}", cleaned):
        return re.compile(rf"(?<![A-Za-z0-9]){re.escape(cleaned)}(?![A-Za-z0-9])", re.I)
    if not re.fullmatch(r"[가-힣]+", cleaned):
        return base
    body = base.pattern.removeprefix(r"(?<![가-힣A-Za-z0-9])")
    # Allow 1-4 Hangul noun modifier characters before the product noun (excluding copula '이' before '라면'),
    # while enforcing a head-final right boundary so '전기' never matches '전기차' or '전기충전기'.
    # 2-char Hangul nouns ending in '기' (e.g. '전기', '온기') are morphologically ambiguous tails of 'X전+기'
    # ('충전기', '발전기'), so require a clean left boundary with no Hangul prefix.
    if len(cleaned) == 2 and cleaned.endswith("기"):
        return re.compile(
            rf"(?<![가-힣A-Za-z0-9]){body}{_HANGUL_COMPOUND_RIGHT_BOUNDARY}",
            re.I,
        )
    copula_guard = r"(?<!이)" if cleaned.startswith("라") else ""
    return re.compile(
        rf"(?<![가-힣A-Za-z0-9])(?:[가-힣]{{1,4}})?{copula_guard}{body}{_HANGUL_COMPOUND_RIGHT_BOUNDARY}",
        re.I,
    )


def discovery_subject_pattern(request: dict) -> re.Pattern[str]:
    topic = request["topic"]
    if request.get("relation") == "event" and request.get("background"):
        # Direction matters. Generic topic mentions can describe the opposite
        # event. The specific event still has to be in the cited causal clause.
        terms = [term for term in request.get("searchTerms", []) if term.strip() and term.casefold() != topic.casefold()]
        if terms:
            return re.compile("(?:" + "|".join(industry_subject_pattern(term).pattern for term in terms) + ")", re.I)
        return industry_subject_pattern(request["background"])
    return industry_subject_pattern(topic)


_TOPIC_COMPANY_ROLE = {
    "manufacturing": r"(?:대표|전문|선도|주요|주력|핵심)?\s*(?:제조\s*(?:사|업체|기업|회사)|생산\s*(?:사|업체|기업|회사))",
    "development": r"(?:대표|전문|선도|주요|주력|핵심)?\s*(?:개발사|운영사)",
    "supply": r"(?:대표|전문|선도|주요|주력|핵심)?\s*(?:공급사|공급업체|납품사)",
    "business": r"(?:대표|전문|선도|주요|주력|핵심)?\s*(?:기업|업체|회사|제조사|개발사|공급사|관련\s*(?:기업|업체|사))",
}
_TOPIC_COMPANY_SERVICE_ROLE = {
    "development": r"(?:대표|전문|선도|주요|주력|핵심)?\s*개발사",
    "operation": r"(?:대표|전문|선도|주요|주력|핵심)?\s*운영사",
}
_DIVISION_BRIDGE = re.compile(
    r"^\s*(?:부문|사업부?|분야|제품군?|장비|체계|시스템|솔루션)\s*(?:에서|의|을|를)?\s*(?P<middle>[^,.!?;]{0,28}?)"
)
_DISALLOWED_BRIDGE_NOUN = re.compile(r"부품|점검|활용|사용해|이용해|도입|구매|위탁|외주|협력사")


def _topic_before_company_clause(
    name: str,
    subject: re.Pattern[str],
    role: str,
    sentence: str,
    *,
    service_activity: str = "",
) -> bool:
    """Match natural Korean '[Topic] 전문 제조사 A사는 ...' attributions."""
    title_expr = _TOPIC_COMPANY_SERVICE_ROLE.get(service_activity) if service_activity else _TOPIC_COMPANY_ROLE.get(role)
    if not title_expr:
        return False
    pattern = re.compile(
        rf"{subject.pattern}\s*(?:관련\s*)?{title_expr}\s*(?:인\s+)?{re.escape(name)}"
        r"(?:\([^()]{1,20}\))?(?:은|는|이|가|도|의|\s|$)",
        re.I,
    )
    match = pattern.search(sentence)
    if not match:
        return False
    tail = _ACTION_END.split(sentence[match.end():], maxsplit=1)[0]
    if _UNCONFIRMED_ACTIVITY.search(tail) or _THIRD_PARTY_ACTIVITY.search(tail):
        return False
    if re.search(r"주가|급등|급락|상한가|하한가|목표가|투자의견", tail):
        return False
    return True


def _match_division_bridge_action(
    after: str,
    action_pattern: re.Pattern[str],
    *,
    role: str,
) -> str:
    """Allow '[Topic] 부문에서 [제품]을 생산하고 있다' when role and guards hold."""
    if role not in {"manufacturing", "development", "release", "business"}:
        return ""
    bridge = _DIVISION_BRIDGE.match(after)
    if not bridge:
        return ""
    middle = bridge["middle"]
    if _OTHER_ACTOR.search(middle) or _DISALLOWED_BRIDGE_NOUN.search(middle):
        return ""
    tail = after[bridge.end():]
    if action_pattern.match(tail):
        return tail
    # Scan inside middle + tail for the action start right after an object particle
    combined = after[bridge.start():]
    for obj in re.finditer(r"(?:을|를)\s+", combined):
        prefix = combined[:obj.start()]
        if _OTHER_ACTOR.search(prefix) or _DISALLOWED_BRIDGE_NOUN.search(prefix):
            break
        candidate = combined[obj.end():]
        if action_pattern.match(candidate):
            return candidate
    return ""


_ADNOMINAL_VERB = {
    "manufacturing": r"(?:제조|생산|양산)(?:\s*[·및]\s*(?:판매|공급))?(?:하는|한)|만드는|만든",
    "development": r"(?:개발|운영)(?:하는|한)",
    "supply": r"(?:공급|납품)(?:하는|한)",
    "release": r"출시(?:하는|한)|선보(?:이는|인)|내놓(?:는|은)",
    "business": r"(?:제조|생산|양산|개발|운영|공급|납품)(?:하는|한)|만드는|만든",
}
_ADNOMINAL_SERVICE_VERB = {
    "development": r"개발(?:하는|한)",
    "operation": r"운영(?:하는|한)",
}
_ADNOMINAL_AFTER_DISALLOWED = re.compile(
    r"^\s*(?:의\s*)?(?:부품|필터|모듈|소재|원료|설비|장비|기업|업체|회사|공장|법인|사업부|곳)"
)
_ADNOMINAL_OBJECT_BOUNDARY = re.compile(r"[·/]|(?:와|과|및|그리고|또는)\s+")


def _adnominal_action_clause(
    name: str,
    subject: re.Pattern[str],
    role: str,
    sentence: str,
    buyer: str,
    service_activity: str = "",
    own_production: bool = False,
) -> bool:
    """Match Korean relative-clause attribution: '[Company]이/가 (직접) 생산하는/출시한 [Topic]'."""
    if buyer:
        return False
    verb_expr = _ADNOMINAL_SERVICE_VERB.get(service_activity) if service_activity else _ADNOMINAL_VERB.get(role)
    if not verb_expr:
        return False
    pattern = re.compile(
        rf"(?<![가-힣A-Za-z0-9]){re.escape(name)}\s*(?:\([^()]{{1,20}}\)\s*)?(?:이|가|에서)\s+"
        rf"(?P<prefix>{_ACTIVITY_PREFIX})(?P<verb>{verb_expr})\s+",
        re.I,
    )
    for match in pattern.finditer(sentence):
        if own_production and not re.search(r"(?:^|\s)(?:직접|자체(?:적으로)?)\s+", match.group("prefix")):
            continue
        after_verb = _ACTION_END.split(sentence[match.end():], maxsplit=1)[0]
        if _THIRD_PARTY_ACTIVITY.search(after_verb) or (
            own_production and re.search(r"위탁|외주|의뢰|맡기|맡겼|대행|협력사|자회사|종속회사", after_verb)
        ):
            continue
        if _UNCONFIRMED_ACTIVITY.search(after_verb):
            continue
        for target in subject.finditer(after_verb):
            lead = after_verb[:target.start()]
            if (len(lead) > 22 or _ADNOMINAL_OBJECT_BOUNDARY.search(lead)
                    or _OTHER_ACTOR.search(lead) or _DISALLOWED_BRIDGE_NOUN.search(lead)):
                continue
            tail = after_verb[target.end():]
            if _ADNOMINAL_AFTER_DISALLOWED.match(tail):
                continue
            return True
    return False


_DISALLOWED_PRODUCT_OBJECT = r"부품|필터|소재|모듈|원료|배터리|장비|설비|위탁|외주|협력사|자회사|종속회사"
_BUSINESS_CLAUSE_END = re.compile(r";|\s(?:이어|한편|이후|또한|다만)\s")
_DISALLOWED_OBJECT_AFTER = re.compile(
    rf"^\s*(?:의\s*)?(?:{_DISALLOWED_PRODUCT_OBJECT})(?:[을를이가은는도의에]|\s|$)"
)
_NON_PROVIDER_CLAUSE = re.compile(
    r"(?:도입|구매|매입|구입|발주|채택|임대|리스)(?:하|해|했|한|을|를|중)|"
    r"(?:사용|이용|활용)(?:하(?:여|고|며|는)|해|했)|"
    r"(?:공급|제공|납품|위탁|외주|지원)\s*받|"
    r"(?:투자|인수|진출|출시|개발|생산|제조|도입)(?:을|를)?\s*(?:검토|논의|모색|추진\s*중|예정|계획)|"
    r"(?:협력|제휴|협약|MOU|파트너십)(?:을|를)?\s*(?:맺|체결|하|해|했|중)|"
    r"관련주|수혜주|테마주|주가|급등|급락|상한가|하한가|목표가|투자의견|강세|약세|상승세|하락세"
)
_BUSINESS_PREDICATE = re.compile(
    r"(?:(?:수주|수출|판매)\s*(?:증가|확대)에\s*(?:힘입어|따라)|"
    r"사업(?:을|를|으로)?\s*(?:영위|전개|운영|확대|수행|진행|하)|"
    r"주(?:요|력)\s*(?:사업|제품|품목|분야)(?:으로|로|은|는|이|가)|"
    r"(?:영위|전개|운영|제조|생산|양산|개발|공급|납품|판매|제공|구축|보급|유통|수주|수출|출시|제작|설계|취급|서비스)"
    rf"(?:{_PERFORMED}|{_PRODUCTION_BUSINESS}|(?:하며|하고|했|한다|중|이다|입니다|하는\s*(?:기업|업체|회사|법인|사업자)(?:입니다|이다|으로|로서)))|"
    r"(?:전문|선도|대표|주력|핵심)?\s*(?:기업|업체|회사|사업자|제조사|개발사|공급사|운영사)(?:입니다|이다|으로|로서))"
)


def _business_predicate_clause(statement: str, subject: re.Pattern[str]) -> bool:
    """Structural Korean SOV clause check for general business role (supports comma lists & modifiers)."""
    for target in subject.finditer(statement):
        before = statement[:target.start()]
        if _OTHER_ACTOR.search(before) or _NON_PROVIDER_CLAUSE.search(before) or _BUSINESS_CLAUSE_END.search(before):
            continue
        after = statement[target.end():]
        if _DISALLOWED_OBJECT_AFTER.match(after):
            continue
        clause = _BUSINESS_CLAUSE_END.split(after, maxsplit=1)[0][:110]
        if not clause.strip():
            continue
        if (
            _NON_PROVIDER_CLAUSE.search(clause)
            or _UNCONFIRMED_ACTIVITY.search(clause)
            or _THIRD_PARTY_ACTIVITY.search(clause)
            or re.search(r"(?:타사|외부\s*업체|협력사|자회사|종속회사)(?:의|에서)", before + clause)
        ):
            continue
        predicate = _BUSINESS_PREDICATE.search(clause)
        if (predicate and not _OTHER_ACTOR.search(clause[:predicate.start()])
                and not _THIRD_PARTY_ACTIVITY.match(clause[predicate.start():])):
            return True
    return False


def _industry_action_clause(
    name: str, subject: re.Pattern[str], role: str, sentence: str, buyer: str, service_activity: str = "",
    own_production: bool = False,
) -> bool:
    if not buyer and not own_production and _topic_before_company_clause(
        name, subject, role, sentence, service_activity=service_activity,
    ):
        return True
    if _adnominal_action_clause(
        name, subject, role, sentence, buyer, service_activity=service_activity, own_production=own_production,
    ):
        return True
    company = re.search(
        rf"(?<![가-힣A-Za-z0-9]){re.escape(name)}\s*(?:\([^()]{1,20}\)\s*)?"
        r"(?:(?:은|는|이|가|도|에서는)\s+|[,:：]\s*|\s*(?:관계자는|측은)\s+|의\s+(?:주요|주력|핵심)?\s*(?:사업|업무)(?:은|는)\s+)",
        sentence, re.I,
    )
    if not company:
        return False
    statement = sentence[company.end():]
    if role == "business" and not (buyer or service_activity or own_production):
        return _business_predicate_clause(statement, subject)
    recipient = (
        rf"(?<![가-힣A-Za-z0-9]){re.escape(buyer)}\s*(?:측\s*)?(?:에게|에)(?=\s|$)(?!\s*(?:따르|의하))\s*"
        if buyer else ""
    )
    product_prefix = re.compile(rf"^{_DIRECT_PRODUCT}(?:{recipient})?{_ACTIVITY_PREFIX}" if recipient
                                else rf"^{_DIRECT_PRODUCT}{_ACTIVITY_PREFIX}", re.I)
    action_pattern = _SERVICE_ACTIVITY_CLAIM.get(service_activity, _ACTION_CLAIM[role])
    for target in subject.finditer(statement):
        before = statement[:target.start()]
        if _OTHER_ACTOR.search(before):
            continue
        after = statement[target.end():]
        prefix = product_prefix.match(after)
        action = after[prefix.end():]
        if own_production and not (
            re.search(r"(?:^|\s)(?:직접|자체(?:적으로)?)\s+(?:(?:주로|현재|지속적으로)\s+)*$", prefix[0])
            or re.search(r"(?:직접|자체(?:적으로)?)\s*$", before)
        ):
            continue
        if recipient and not re.search(recipient, statement[:target.end() + prefix.end()], re.I):
            continue
        matched_action = action if action_pattern.match(action) else ""
        if not matched_action and not buyer and not own_production:
            matched_action = _match_division_bridge_action(after, action_pattern, role=role)
        if not matched_action:
            continue
        # Reject other roles and qualifiers attached to this action, while allowing
        # a separate future project later in the same article.
        claim = _ACTION_END.split(matched_action, maxsplit=1)[0]
        if own_production and re.search(r"위탁|외주|의뢰|맡기|맡겼|대행|협력사|자회사|종속회사", statement[:target.start()] + claim):
            continue
        if _UNCONFIRMED_ACTIVITY.search(claim) or _THIRD_PARTY_ACTIVITY.match(claim):
            continue
        return True
    return False


def industry_activity_supported(
    article: dict, name: str, subject: re.Pattern[str], role: str, quote: str, *,
    buyer: str = "", product: str = "", roster_verified: bool = False, service_activity: str = "",
    own_production: bool = False,
) -> bool:
    """Check quoted business activity against a subject and its article body."""
    # Media excerpts often omit a trailing period, while models copy it verbatim.
    quote = quote.rstrip(".!?。…").strip()
    excerpt = article.get("excerpt") or ""
    title = article.get("title") or ""
    if role == "exposure":
        return _reported_exposure(article, name, subject, quote)
    if (role not in _ACTION_CLAIM or name not in quote or not (quote in excerpt or quote in title)
            or (service_activity and (role != "development" or service_activity not in _SERVICE_ACTIVITY_CLAIM))):
        return False
    sentences = [sentence.strip() for sentence in _CLAUSE_BREAK.split(excerpt) if sentence.strip()]
    # A headline can identify what the quote refers to, but the body has to
    # corroborate the activity before it becomes evidence.
    if quote not in title:
        sentences = [sentence for sentence in sentences if quote in sentence]
    if subject.search(quote) and any(
        _industry_action_clause(name, subject, role, sentence, buyer, service_activity, own_production) for sentence in sentences
    ):
        return True
    if own_production or role != "manufacturing" or not roster_verified or not product or buyer:
        return False
    # Add a brand only when a verified manufacturer demonstrably released or
    # produced that exact named product. The roster proves the manufacturing role.
    named_product = industry_subject_pattern(product)
    return any(product in quote and (
        _industry_action_clause(name, named_product, "release", sentence, "")
        or _industry_action_clause(name, named_product, "manufacturing", sentence, "")
    ) for sentence in sentences)


def allowed_discovery_roles(request: dict) -> tuple[str, ...]:
    if request["role"] != "direct":
        return (request["role"],)
    if request.get("relation") == "event":
        return ("exposure",)
    roles = ("manufacturing", "development", "release")
    return roles if request.get("explicitRole") else (*roles, "business", "exposure")


def _discovery_matching_subjects(request: dict) -> list[tuple[str, re.Pattern[str]]]:
    topic = request["topic"]
    subjects = [(topic, discovery_subject_pattern(request))]
    if (request.get("ownProduction") or request.get("onlyMatching") or request.get("buyer")
            or request.get("relation") == "event" or request.get("role") not in {"direct", "manufacturing"}
            or (request.get("role") == "direct" and request.get("explicitRole"))):
        return subjects
    terms = request.get("expandedTerms") or ()
    for term in tuple(dict.fromkeys(term for term in terms if isinstance(term, str) and 1 < len(term.strip()) <= 30))[:6]:
        if term.casefold() != topic.casefold():
            subjects.append((term, industry_subject_pattern(term)))
    return subjects


def read_industry_companies_detailed(text: str, request: dict) -> tuple[list[dict], list[str], list[dict]]:
    output = read_json(text)
    candidates = output.get("companies")
    if not isinstance(candidates, list) or len(candidates) > 6:
        return [], ["invalid_industry_companies"], []

    articles = {article["id"]: article for article in request["articles"]}
    roles = allowed_discovery_roles(request)
    subjects = _discovery_matching_subjects(request)
    buyer = request.get("buyer") or ""
    service_activity = request.get("serviceActivity") or ""
    manufacturer_names = request.get("manufacturerNames", ())
    companies = []
    findings = []
    rejected: list[dict] = []
    for candidate in candidates:
        if not isinstance(candidate, dict) or not all(isinstance(candidate.get(key), str)
                                                       for key in ("name", "source", "quote", "role")):
            findings.append("invalid_industry_company")
            rejected.append({
                "reason": "invalid_industry_company",
            })
            continue
        name, source_id, quote, role = (candidate[key].strip() for key in ("name", "source", "quote", "role"))
        article = articles.get(source_id)
        product = candidate.get("product", "")
        product = product.strip() if isinstance(product, str) else ""
        if not (
            product and len(product) <= 30 and product in quote
            and not re.search(r"[\n\[\]{}<>\x60]|https?[:/]", product)
            and product != name
        ):
            product = ""
        if not (
            _COMPANY_NAME.fullmatch(name) and article and (role in _ACTION_CLAIM or role == "exposure")
            and role in roles
            and 8 <= len(quote) <= 180
        ):
            findings.append("unsupported_industry_company")
            sub_reasons = []
            if not _COMPANY_NAME.fullmatch(name):
                sub_reasons.append("invalid_name")
            if not article:
                sub_reasons.append("unknown_source")
            if role not in roles:
                sub_reasons.append("disallowed_role")
            if not (8 <= len(quote) <= 180):
                sub_reasons.append("quote_length")
            rejected.append({
                "name": name if _COMPANY_NAME.fullmatch(name) else "",
                "role": role if role in _ACTION_CLAIM or role == "exposure" else "",
                "source": source_id if article else "",
                "quote": quote[:100] if article and (quote in (article.get("title") or "") or quote in (article.get("excerpt") or "")) else "",
                "reason": ",".join(sub_reasons) or "unsupported_industry_company",
            })
            continue
        matched = next(((term, subject) for term, subject in subjects if industry_activity_supported(
            article, name, subject, role, quote, buyer=buyer, product=product,
            roster_verified=name in manufacturer_names, service_activity=service_activity,
        )), None)
        if not matched:
            findings.append("unbound_industry_activity")
            rejected.append({
                "name": name if _COMPANY_NAME.fullmatch(name) else "",
                "role": role if role in _ACTION_CLAIM or role == "exposure" else "",
                "source": source_id if article else "",
                "quote": quote[:100] if article and (quote in (article.get("title") or "") or quote in (article.get("excerpt") or "")) else "",
                "reason": "unbound_industry_activity",
            })
            continue
        matched_term, subject = matched
        company = {"name": name, "source": source_id, "product": product, "role": role, "quote": quote}
        if matched_term != request["topic"]:
            company["matchedTerm"] = matched_term
        if role == "development":
            actual_activity = service_activity or next((
                activity for activity in _SERVICE_ACTIVITY_CLAIM
                if industry_activity_supported(article, name, subject, role, quote, service_activity=activity)
            ), "")
            if actual_activity:
                company["serviceActivity"] = actual_activity
        companies.append(company)
    return companies, findings, rejected


def read_industry_companies(text: str, request: dict) -> tuple[list[dict], list[str]]:
    companies, findings, _ = read_industry_companies_detailed(text, request)
    return companies, findings


def split_decisions(text: str, evidence: dict) -> tuple[str, dict]:
    if "turnChoices" not in evidence:
        return text, {}
    if DECISIONS_MARKER in text:
        answer, _, choices = text.partition(DECISIONS_MARKER)
        return answer.strip(), read_json(choices)
    if match := _TRAILING_DECISIONS.search(text):
        return text[:match.start()].strip(), read_json(match[1])
    return text, {}


_CONTRACT_CERTAINTY = re.compile(r"계약.{0,16}(?:확정|체결|성사)|(?:확정|체결)된.{0,10}계약|계약을\s*(?:맺|따냈)")
_EXPECTATION_ACTION = r"예상(?:하고|했|한|합니다)|전망(?:하고|했|한|합니다)|기대(?:하고|했|한|합니다)|내다봤"
_UNSUPPORTED_FORMAT = re.compile(r"src-|https?[:/]|[\n\[\]{}<>`]|출처\s*:", re.I)
_MARKET_NEWS_TITLE = re.compile(r"목표\s*(?:주가|가)|(?:주가|증시|코스피|코스닥).{0,16}(?:급등|급락|반등|하락)|(?:급등|급락|반등).{0,12}(?:증시|주가|코스피)")
_COMPANY_EVENT = re.compile(r"연구\s*개발|협력사|실적\s*(?:발표|공시)|생산|양산|수주|공급계약|제품\s*(?:출시|개발)|투자\s*(?:결정|확대)|임원\s*인사|선임|공장|시설\s*가동")
_PERSONNEL_RETURN = re.compile(r"복귀|복직|귀환|돌아(?:왔|온|옵|오)")
_EXISTING_CONTRACT = re.compile(r"(?:맺|체결한).{0,12}상태|이미.{0,20}(?:맺|체결)|기존.{0,10}계약")
_NEW_CONTRACT = re.compile(r"(?:새로|새로운|이번에).{0,22}(?:맺|체결|확정)|(?:계약을|계약이)\s*(?:체결|확정|맺었).{0,12}(?:습니다|됐|났)")
_PRICE_TARGET_REVISION = re.compile(r"목표\s*(?:주가|가).{0,16}(?:상향|하향|낮췄|높였|올렸|낮추(?:었|고|기))")


def news_article_role(title: str, body: str) -> str:
    if _MARKET_NEWS_TITLE.search(f"{title} {body}") or _EXISTING_CONTRACT.search(body) or news_market_driver(title, body):
        return "market"
    return "business" if _COMPANY_EVENT.search(f"{title} {body}") else "other"


def news_market_driver(title: str, body: str) -> str:
    """Identify a repeated market catalyst without treating a headline as evidence."""
    text = f"{title} {body}"
    if _PERSONNEL_RETURN.search(text) and re.search(r"CEO|최고경영자|불확실성|주가|코스피|시총", text, re.I):
        return "executive_return"
    return ""


def read_news_sections(text: str, evidence: dict) -> tuple[str, dict, list[str]]:
    output = read_json(text)
    sections = output.get("sections")
    articles = {article["sourceId"]: article for article in evidence["news"] if article.get("sourceId")}
    max_sections = min(evidence.get("newsSectionLimit", len(articles)), len(articles))
    if not isinstance(sections, list) or not 1 <= len(sections) <= max_sections:
        return "", {}, ["invalid_news_sections"]

    paragraphs = []
    sources = []
    covered = set()
    companies = [company["name"] for company in evidence["companies"]]
    for section in sections:
        if not isinstance(section, dict):
            return "", {}, ["invalid_news_section"]
        source_id, summary = section.get("source"), section.get("summary")
        if not isinstance(source_id, str) or source_id not in articles or source_id in sources:
            return "", {}, ["invalid_news_source"]
        if not isinstance(summary, str) or not summary.strip() or len(summary) > 260 or _UNSUPPORTED_FORMAT.search(summary):
            return "", {}, ["invalid_news_summary"]

        article = articles[source_id]
        reference = " ".join(filter(None, (article["summary"], article.get("context"))))
        heading = section.get("heading") or ""
        if (not isinstance(heading, str) or len(heading) > 60 or _UNSUPPORTED_FORMAT.search(heading)
                or heading.strip() in companies or not set(re.findall(r"\d[\d,.]*", heading)).issubset(re.findall(r"\d[\d,.]*", summary))):
            heading = ""
        claim = " ".join(filter(None, (heading, summary)))
        if any(company in claim and company not in reference for company in companies):
            return "", {}, ["news_company_not_in_source"]
        if _CONTRACT_CERTAINTY.search(claim) and not _CONTRACT_CERTAINTY.search(reference):
            return "", {}, ["unchecked_contract_status"]
        if _EXISTING_CONTRACT.search(reference) and _NEW_CONTRACT.search(claim) and not _EXISTING_CONTRACT.search(claim):
            return "", {}, ["existing_contract_presented_as_new"]
        if _PERSONNEL_RETURN.search(claim) and not _PERSONNEL_RETURN.search(reference):
            return "", {}, ["unverified_personnel_return"]
        if _PRICE_TARGET_REVISION.search(claim) and not _PRICE_TARGET_REVISION.search(reference):
            return "", {}, ["unverified_price_target_revision"]
        for company in companies:
            attributed_expectation = re.compile(rf"{re.escape(company)}(?:는|은|이|가)\s*[^.!?]{{0,60}}(?:{_EXPECTATION_ACTION})")
            if attributed_expectation.search(claim) and not attributed_expectation.search(reference):
                return "", {}, ["unchecked_expectation_attribution"]
        # The provider paraphrases the article. The app supplies publisher,
        # ordering, and per-company attribution from the verified source.
        name = article.get("companyName")
        covered.add(name)
        label = f"{name} · " if name and len(companies) > 1 else ""
        paragraphs.append((source_id, f"{label}{article['publisher']} 보도에 따르면, {summary.strip()}", summary.strip(), heading.strip()))
        sources.append(source_id)

    if max_sections > 1 and covered != {article.get("companyName") for article in articles.values()}:
        return "", {}, ["missing_news_company"]
    if not evidence.get("newsMarketFocus"):
        for company in covered:
            business_sources = {sid for sid, article in articles.items()
                                if article.get("companyName") == company and article.get("role") == "business"}
            if business_sources and business_sources.isdisjoint(sources):
                return "", {}, ["omitted_available_company_event"]
    missing = [name for name in companies if name not in covered]
    notes = [f"{name}의 사업을 별도로 설명할 수 있는 최근 보도는 이번 조회에서 확인하지 못했습니다." for name in missing]
    if not evidence.get("newsMarketFocus"):
        priority = {"business": 0, "other": 1, "market": 2}
        paragraphs.sort(key=lambda paragraph: priority[articles[paragraph[0]].get("role") or news_article_role(
            articles[paragraph[0]].get("title") or "", paragraph[2],
        )])
    body = [f"{index}. {paragraph}" for index, (_, paragraph, _, _) in enumerate(paragraphs, 1)]
    return "\n\n".join(["최근 주요 소식", *body, *notes]), {
        "sources": [source for source, _, _, _ in paragraphs], "actions": output.get("actions"),
        "newsCards": [{"sourceId": source, "summary": summary, "heading": heading} for source, _, summary, heading in paragraphs],
        "newsCoverageNote": " ".join(notes),
    }, []
