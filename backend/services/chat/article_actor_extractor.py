"""Extract candidate company actors and corroborated product launches from Korean news articles."""
from __future__ import annotations

from collections.abc import Iterable
import re


_HEADLINE_PREFIX = re.compile(r"^(?:\[[^\]\n]{1,24}\]|\([^)\n]{1,18}\)|【[^】\n]{1,24}】)\s*")
_COMMA_HEADLINE = re.compile(
    r"^(?P<company>[A-Za-z가-힣][A-Za-z가-힣0-9 &·ㆍ]{1,36}?)\s*,\s*(?P<activity>.+)"
)
_QUOTED_LEAD_HEADLINE = re.compile(
    r"^(?P<company>[A-Za-z가-힣][A-Za-z가-힣0-9 &]{1,22}?)\s*[‘'\"“](?P<product>[^’'\"”]{2,28})[’'\"”]"
)
_QUOTED_PRODUCT = re.compile(
    r"[‘'\"“]([^’'\"”]{2,28})[’'\"”](?=\s*(?:등)?(?:을|를)?\s*(?:출시|선보|내놓|내놨))"
)
_EXCERPT_SUBJECT = re.compile(
    r"^(?:(?:주식회사|\(주\)|㈜)\s*)?(?P<name>[A-Za-z가-힣][A-Za-z가-힣0-9&]{1,18})(?:은|는|이|가|도)\s+"
)
_FUTURE_RELEASE = re.compile(
    r"예정|계획|전망|검토|가능성|목표|제안|추진|앞둔|찾는다|취소|보류|하지\s*(?:않|못)|미지원|적합하지"
)
_OTHER_SUBJECT = re.compile(r"(?<![가-힣A-Za-z0-9])[가-힣A-Za-z0-9·&]{2,30}(?:는|은|이|가)\s+")
_DISALLOWED_MENTION = re.compile(
    r"부품|필터|모듈|소재|점검|활용|사용해|이용해|도입|구매|위탁|외주|협력사|"
    r"주가|급등|급락|상한가|하한가|목표가|투자의견|시총|경쟁사|타사|아니(?:다|며|라고|라)|아닌|무관"
)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?。])\s+|[…]+")
_OWN_PRODUCT_PREFIX = re.compile(r"^\s*(?:(?:대표|주력|인기|신규|기존|자사)\s*)?$")
_PRODUCT_NAME = r"[‘'\"“](?P<product>[^’'\"”]{2,32})[’'\"”]"
_PRODUCT_LABEL = r"(?:(?:제품|상품|브랜드|모델|시리즈)(?:인)?\s*)?"
_NAMED_PRODUCT = re.compile(rf"^\s*{_PRODUCT_LABEL}(?:은|는|이|가|인)?\s*{_PRODUCT_NAME}")
_PRODUCT_SUBJECT = re.compile(rf"^\s*{_PRODUCT_LABEL}(?:은|는|이|가)\s+")
_PRODUCT_BELONGS_TO_COMPANY = re.compile(
    rf"^\s*{_PRODUCT_LABEL}(?:{_PRODUCT_NAME}\s*{_PRODUCT_LABEL})?(?:을|를)\s*"
    r"(?:판매(?:하고|한다|했다)|유통(?:하고|한다|했다)|보유(?:하고|한다|했다))"
)
_PRODUCT_REPORT_ACTIVITY = re.compile(r"출시|판매|선보|내놓|생산|제조|제품|브랜드")
_STOCK_HEADLINE = re.compile(r"급등|급락|상한가|하한가|특징주|테마주|관련주")

_NON_COMPANY_ACTORS = frozenset({
    "이번", "최근", "올해", "지난해", "작년", "내년", "당시", "현재", "지금", "오늘", "어제",
    "국내", "해외", "글로벌", "전국", "서울", "한국", "미국", "중국", "일본", "유럽",
    "시장", "업계", "산업", "업종", "분야", "소비자", "고객", "수요", "공급", "매출",
    "판매", "판매량", "가격", "실적", "성장", "확대", "증가", "감소", "경쟁", "인기",
    "제품", "신제품", "완제품", "상품", "브랜드", "모델", "라인업", "시리즈", "메뉴",
    "기업", "회사", "업체", "제조사", "상장사", "관련주", "테마주", "종목", "주식",
    "관계자", "전문가", "연구원", "기자", "정부", "금융", "당국", "협회", "단체",
    "프리미엄", "대표", "주요", "주력", "신규", "기존", "다른", "해당", "일부", "대부분",
    "단독", "종합", "속보", "포토", "기획", "특징주", "인터뷰", "칼럼", "사설", "현장",
    "특히", "한편", "다만", "또한", "그러나", "하지만", "이에", "이로", "이를", "이들",
})


def _company_key(name: str) -> str:
    return re.sub(r"\s+", "", re.sub(r"\(주\)|㈜|주식회사", "", name)).casefold()


def strip_headline_prefix(title: str) -> str:
    cleaned = (title or "").strip()
    for _ in range(3):
        updated = _HEADLINE_PREFIX.sub("", cleaned).strip()
        if updated == cleaned:
            break
        cleaned = updated
    return cleaned


def _valid_actor_name(raw: str) -> str:
    name = re.sub(r"^(?:주식회사|\(주\)|㈜)\s*", "", (raw or "").strip()).strip()
    if not 2 <= len(name) <= 26:
        return ""
    if name in _NON_COMPANY_ACTORS or re.fullmatch(r"[\d,.%]+", name):
        return ""
    if re.search(r"^\d+(?:년|월|일|분기|억|만|천|%)", name):
        return ""
    return name


def extract_headline_companies(title: str) -> list[str]:
    """Extract leading company name(s) from Korean news headlines (with or without comma/tag)."""
    cleaned = strip_headline_prefix(title)
    if not cleaned:
        return []
    candidates: list[str] = []
    if match := _COMMA_HEADLINE.match(cleaned):
        raw_head = match.group("company").strip()
        # Handle multi-company headlines like "농심·오뚜기, ..." without splitting legitimate single names blindly
        parts = re.split(r"\s*[·ㆍ/]\s*", raw_head) if re.search(r"[·ㆍ/]", raw_head) else [raw_head]
        for part in parts:
            if name := _valid_actor_name(part):
                candidates.append(name)
    elif match := _QUOTED_LEAD_HEADLINE.match(cleaned):
        if name := _valid_actor_name(match.group("company")):
            candidates.append(name)
    return list(dict.fromkeys(candidates))


def _mentions_company(text: str, company_name: str) -> bool:
    if not text or not company_name:
        return False
    pattern = re.compile(
        rf"(?<![가-힣A-Za-z0-9]){re.escape(company_name)}"
        r"(?=$|[^가-힣A-Za-z0-9]|(?:은|는|이|가|의|도|에서|와|과|측|관계자)(?=$|[^가-힣A-Za-z0-9]))",
        re.I,
    )
    return bool(pattern.search(text))


def extract_article_actors(
    article: dict,
    *,
    known_companies: Iterable[str] = (),
) -> list[str]:
    """Return deduplicated candidate actor names from headline, known listed seeds, and excerpt subjects."""
    ordered: list[str] = []
    seen_keys: set[str] = set()

    def _add(raw_name: str) -> None:
        name = _valid_actor_name(raw_name)
        if not name:
            return
        key = _company_key(name)
        if key and key not in seen_keys:
            seen_keys.add(key)
            ordered.append(name)

    title = article.get("title") or ""
    excerpt = article.get("excerpt") or ""
    combined = f"{title} {excerpt}"

    for name in extract_headline_companies(title):
        _add(name)

    for known in known_companies:
        if known and _mentions_company(combined, known):
            _add(known)

    for sentence in _SENTENCE_SPLIT.split(excerpt):
        sentence = sentence.strip()
        if match := _EXCERPT_SUBJECT.match(sentence):
            _add(match.group("name"))

    return ordered


def rank_directory_by_article_mentions(rows: list[dict], articles: list[dict], subject: re.Pattern[str]) -> list[dict]:
    """Prioritize companies in relevant business reporting before applying a lookup limit."""
    by_url = {}
    for article in articles:
        title, excerpt = article["title"], article["excerpt"]
        text = f"{title} {excerpt}"
        if subject.search(text) and not _FUTURE_RELEASE.search(title) and not _STOCK_HEADLINE.search(title):
            by_url.setdefault(article.get("url") or title, []).append(text)
    mentions = tuple(by_url.values())
    return sorted(rows, key=lambda row: -sum(
        any(_mentions_company(text, row["name"]) for text in passages) for passages in mentions
    ))


def _title_product_name(title: str, company: str, subject: re.Pattern[str]) -> str:
    # The headline must name a single actor and a quoted product of the requested kind.
    cleaned = strip_headline_prefix(title)
    lead = _COMMA_HEADLINE.match(cleaned)
    if not lead or _company_key(lead["company"]) != _company_key(company):
        return ""
    activity = lead["activity"]
    for target in subject.finditer(activity):
        if label := _NAMED_PRODUCT.match(activity[target.end():]):
            if _PRODUCT_REPORT_ACTIVITY.search(activity[label.end() + target.end():]):
                return label["product"]
    return ""


def extract_corroborated_launches(
    articles: list[dict],
    subject: re.Pattern[str],
    *,
    known_companies: Iterable[str] = (),
) -> list[dict]:
    """Recognize named product launches when excerpts clip the verb or headlines omit commas."""
    companies: list[dict] = []
    seen_pairs: set[tuple[str, str]] = set()
    for article in articles:
        raw_title = article.get("title") or ""
        cleaned_title = strip_headline_prefix(raw_title)
        product = _QUOTED_PRODUCT.search(cleaned_title)
        if not product or not subject.search(cleaned_title) or _FUTURE_RELEASE.search(cleaned_title):
            continue
        title_actors = [name for name in extract_article_actors(article, known_companies=known_companies)
                        if _mentions_company(cleaned_title, name)]
        if not title_actors:
            continue
        exact_product = re.sub(r"\s+", "", product[1]).casefold()
        passages = [p.strip() for p in _SENTENCE_SPLIT.split(article.get("excerpt") or "") if p.strip()]
        for name in title_actors:
            pair = (article["id"], _company_key(name))
            if pair in seen_pairs:
                continue
            actor = re.compile(
                rf"(?<![가-힣A-Za-z0-9]){re.escape(name)}(?:은|는|이|가|도|의)\s+",
                re.I,
            )
            adnominal_launch = re.compile(
                rf"(?<![가-힣A-Za-z0-9]){re.escape(name)}(?:이|가|에서)\s+"
                r"(?:출시한|선보인|내놓은|새롭게\s*선보인|새로\s*출시한)\s+",
                re.I,
            )
            for passage in passages:
                if _FUTURE_RELEASE.search(passage):
                    continue
                owner = actor.match(passage) or adnominal_launch.search(passage)
                if not owner:
                    continue
                statement = passage[owner.end():]
                target = subject.search(statement)
                if (
                    target
                    and not _OTHER_SUBJECT.search(statement[:target.start()])
                    and exact_product in re.sub(r"\s+", "", statement).casefold()
                ):
                    seen_pairs.add(pair)
                    companies.append({
                        "name": name,
                        "role": "release",
                        "product": product[1],
                        "source": article["id"],
                    })
                    break
    return companies


def find_company_topic_news_evidence(
    articles: list[dict],
    company_name: str,
    subject: re.Pattern[str],
) -> tuple[dict, str, str] | None:
    """Find a clean, non-speculative news sentence tying a known listed manufacturer to a specific sub-product."""
    name_pat = re.compile(
        rf"(?<![가-힣A-Za-z0-9]){re.escape(company_name)}"
        r"(?:\([A-Z0-9]{6}\))?(?P<particle>은|는|이|가|의|도)\s+",
        re.I,
    )
    for article in articles:
        title = article.get("title") or ""
        excerpt = article.get("excerpt") or ""
        if _FUTURE_RELEASE.search(title) or _DISALLOWED_MENTION.search(title):
            continue
        title_product = _title_product_name(title, company_name, subject)
        for sentence in _SENTENCE_SPLIT.split(excerpt):
            sentence = sentence.strip()
            if not 12 <= len(sentence) <= 240:
                continue
            if _FUTURE_RELEASE.search(sentence) or _DISALLOWED_MENTION.search(sentence):
                continue
            for actor in name_pat.finditer(sentence):
                target = subject.search(sentence, actor.end())
                if not target or not _OWN_PRODUCT_PREFIX.fullmatch(sentence[actor.end():target.start()]):
                    continue
                tail = sentence[target.end():]
                if actor["particle"] == "의":
                    if label := _NAMED_PRODUCT.match(tail):
                        return article, sentence, label["product"]
                    if _PRODUCT_SUBJECT.match(tail):
                        return article, sentence, ""
                if actor["particle"] != "의" and (activity := _PRODUCT_BELONGS_TO_COMPANY.match(tail)):
                    return article, sentence, activity["product"] or ""
            if title_product and _mentions_company(sentence, title_product) and _PRODUCT_REPORT_ACTIVITY.search(sentence):
                lead = _EXCERPT_SUBJECT.match(sentence)
                named_actor = _valid_actor_name(lead["name"]) if lead else ""
                if named_actor and _company_key(named_actor) not in {_company_key(company_name), _company_key(title_product)}:
                    continue
                # Preserve the corroborating sentence. The linked source also includes the headline.
                return article, sentence, title_product
    return None
