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
    r"[‘'\"“]([^’'\"”]{2,28})[’'\"”](?=\s*(?:등)?(?:을|를|이|가|은|는)?\s*(?:출시|선보|내놓|내놨|리뉴얼|판매|누적|돌파|인기))"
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
    r"주가|급등|급락|상한가|하한가|목표가|투자의견|시총|경쟁사|타사"
)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?。])\s+|[…]+")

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
        title_actors = extract_headline_companies(cleaned_title)
        for known in known_companies:
            if known and _mentions_company(cleaned_title, known) and _company_key(known) not in {_company_key(a) for a in title_actors}:
                title_actors.append(known)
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


_DISALLOWED_TITLE_NOISE = re.compile(
    r"부품|필터|모듈|소재|점검|위탁|외주|협력사|경쟁사|타사"
)
_PURE_STOCK_SENTENCE = re.compile(
    r"(?:주가|시총|시가총액|목표주가|목표가|투자의견)(?:가|는|은|를|을)?\s*"
    r"(?:급등|급락|상승|하락|상한가|하한가|강세|약세|상향|하향|유지|반등)"
)


_STOCK_SURGE_TITLE = re.compile(r"급등|급락|상한가|하한가|특징주|테마주|관련주")


def rank_directory_by_article_mentions(
    directory_rows: list[dict],
    articles: list[dict],
) -> tuple[list[dict], list[dict]]:
    """Prioritize KRX directory candidates that actually appear in non-speculative topic articles."""
    if not directory_rows or not articles:
        return [], list(directory_rows)
    clean_texts = [
        f"{article.get('title') or ''} {article.get('excerpt') or ''}"
        for article in articles
        if not _DISALLOWED_TITLE_NOISE.search(article.get("title") or "")
        and not _STOCK_SURGE_TITLE.search(article.get("title") or "")
        and not _PURE_STOCK_SENTENCE.search(article.get("excerpt") or "")
    ]
    all_texts = [f"{article.get('title') or ''} {article.get('excerpt') or ''}" for article in articles]
    mentioned: list[tuple[int, int, int, int, dict]] = []
    unmentioned: list[dict] = []
    for idx, row in enumerate(directory_rows):
        name = row.get("name") or ""
        total_hits = sum(1 for text in all_texts if _mentions_company(text, name)) if name else 0
        if total_hits > 0:
            clean_hits = sum(1 for text in clean_texts if _mentions_company(text, name))
            mentioned.append((-clean_hits, -total_hits, int(row.get("matchPriority", 50)), idx, row))
        else:
            unmentioned.append(row)
    mentioned.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
    return [row for _, _, _, _, row in mentioned], unmentioned


def find_company_topic_news_evidence(
    articles: list[dict],
    company_name: str,
    subject: re.Pattern[str],
) -> tuple[dict, str, str] | None:
    """Find a clean, non-speculative news sentence (or title+excerpt pair) tying a listed manufacturer to a sub-product."""
    name_pat = re.compile(
        rf"(?<![가-힣A-Za-z0-9]){re.escape(company_name)}"
        r"(?:\([A-Z0-9]{6}\))?(?=$|[^가-힣A-Za-z0-9]|(?:은|는|이|가|의|도|에서|와|과|측|관계자)(?=$|[^가-힣A-Za-z0-9]))",
        re.I,
    )
    quoted_product = re.compile(r"[‘'\"“]([^’'\"”]{2,32})[’'\"”]")
    fallback_hit: tuple[dict, str, str] | None = None
    for article in articles:
        title = article.get("title") or ""
        excerpt = article.get("excerpt") or ""
        if _FUTURE_RELEASE.search(title) or _DISALLOWED_TITLE_NOISE.search(title) or _STOCK_SURGE_TITLE.search(title):
            continue
        sentences = [s.strip() for s in _SENTENCE_SPLIT.split(excerpt) if s.strip()]
        # 1. Strongest: same sentence in excerpt names both company and requested product
        for sentence in sentences:
            if not 12 <= len(sentence) <= 260:
                continue
            if _FUTURE_RELEASE.search(sentence) or _DISALLOWED_MENTION.search(sentence) or _PURE_STOCK_SENTENCE.search(sentence):
                continue
            actor = name_pat.search(sentence)
            target = subject.search(sentence)
            if not actor or not target:
                continue
            between = sentence[actor.end():target.start()] if actor.end() <= target.start() else sentence[target.end():actor.start()]
            if len(between) > 56 or _OTHER_SUBJECT.search(between):
                continue
            product_match = quoted_product.search(sentence[min(actor.start(), target.start()):]) or quoted_product.search(title)
            product = product_match.group(1) if product_match else ""
            return article, sentence, product

        # 2. Corroborated title+excerpt: securities news headlines often put company+product in title and details in excerpt
        if fallback_hit is not None:
            continue
        title_has_company = bool(name_pat.search(title))
        title_has_topic = bool(subject.search(title))
        if not (title_has_company or title_has_topic):
            continue
        for sentence in sentences:
            if not 12 <= len(sentence) <= 260:
                continue
            if _FUTURE_RELEASE.search(sentence) or _DISALLOWED_MENTION.search(sentence) or _PURE_STOCK_SENTENCE.search(sentence):
                continue
            sent_has_company = bool(name_pat.search(sentence))
            sent_has_topic = bool(subject.search(sentence))
            if (title_has_company and title_has_topic and (sent_has_company or sent_has_topic)) or (
                title_has_company and sent_has_topic
            ) or (title_has_topic and sent_has_company):
                product_match = quoted_product.search(title) or quoted_product.search(sentence)
                product = product_match.group(1) if product_match else ""
                fallback_hit = (article, sentence, product)
                break
    return fallback_hit
