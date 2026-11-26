"""Bounded, offline review of valuation claims and their local negation.

A caveat concerning another claim never authorizes a valuation conclusion.
This module does not establish fair value, industry averages, or a verified
analyst-opinion contract. Such claims remain unsupported in the current schema.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any


@dataclass(frozen=True)
class ValuationClaim:
    code: str
    start: int
    end: int


# Existing rejection codes are retained for the provider/fallback contract.
CLAIM_PATTERNS = (
    ('trade_recommendation', re.compile(r'(?:매수|매도).{0,12}(?:권장|추천)|보수적\s*매수|매도\s*후\s*추적')),
    ('unsupported_valuation_conclusion', re.compile(r'저평가|고평가|과대평가|투자\s*매력도가?\s*높')),
    ('unsupported_valuation_average', re.compile(r'(?:PER|PBR).{0,30}평균\s*수준', re.I)),
    ('unsupported_valuation_assessment', re.compile(r'합리적(?:인)?\s*가격|매력적(?:인)?\s*가격|(?:PER|PBR|주가수익비율|주가순자산비율).{0,90}안정적(?:인)?\s*(?:수준|밸류에이션|평가)', re.I)),
    ('unsupported_balance_sheet_assessment', re.compile(r'부채비율.{0,90}(?:안정적|건전성.{0,10}(?:높|양호|우수))')),
)

DEFERRAL = re.compile(r'(?:단정|판단).{0,12}(?:않|못|어렵|없)|확인.{0,10}(?:필요|어렵|못|없|않)|(?:할|볼)\s*수\s*없|(?:판단|평가|결론)(?:은|을)?\s*(?:보류|유보)')
POSITIVE_PREDICATE = re.compile(r'입니다|이다|입니|됩니다|합니다|됐|되었|되며|이며|있습니다|있으며|있고|보입니다|판단됩니다|평가됩니다|추천합|권장합|확인됩')
SEMANTIC_NEGATION = re.compile(r'뜻.{0,10}않|의미.{0,10}않')
DIRECT_NEGATION = re.compile(r'^\s*(?:(?:이|가|은|는|라고|이라고|로|으로)\s*)?(?:아니|아닙)')


def _clauses(text: str) -> list[tuple[str, str]]:
    sentences = re.split(r'[\n。;]|(?<=[다요])\.(?:\s|$)|[!?]', text)
    clauses = []
    for sentence in sentences:
        # Do not split "저평가가 아니라 고평가"; each target's local tail
        # stops before the next target, preserving the contrast's polarity.
        parts = re.split(r'(?:이지만|으나|지만|더라도)\s*[,，]?\s*|(?<=[가-힣])이나\s*|[,，]\s*(?=다만|하지만|그러나|한편|추가)', sentence)
        clauses.extend((part.strip(' •-*'), sentence) for part in parts if part.strip(' •-*'))
    return clauses


def _is_definition(clause: str, claim: ValuationClaim) -> bool:
    before, after = clause[:claim.start].strip(' \'\"‘’“”'), clause[claim.end:]
    if before and not re.fullmatch(r'(?:용어|표현|개념|금융\s*용어)\s*', before):
        return False
    # A quotation alone is not a definition. In particular, an analyst's
    # "저평가" opinion is not automatically accepted as a grounded report.
    return bool(re.match(r"^[ '\"‘’“”]*(?:란|라는\s*(?:용어|표현|말)|의\s*(?:뜻|의미)|[은는])", after)
                and re.search(r'뜻|의미|표현|개념|상태를|용어', after))


def _is_locally_deferred(clause: str, claim: ValuationClaim, claims: list[ValuationClaim]) -> bool:
    next_start = min((other.start for other in claims if other.start >= claim.end), default=len(clause))
    tail = clause[claim.end:next_start]
    if DIRECT_NEGATION.search(tail):
        return True
    semantic_negation = SEMANTIC_NEGATION.search(tail)
    if semantic_negation and not POSITIVE_PREDICATE.search(tail[:semantic_negation.start()]):
        return True
    deferred = DEFERRAL.search(tail)
    if not deferred:
        return False
    if claim.code == 'trade_recommendation' and re.match(r'^\s*(?:할|볼)\s*수\s*없', tail):
        return True
    # A declarative assertion has already been made before a later caveat.
    if POSITIVE_PREDICATE.search(tail[:deferred.start()]):
        return False
    # The target must be the object of the epistemic statement. A generic
    # "확인 필요" after an already asserted copular clause cannot clear it.
    lead = tail[:deferred.start()].strip(' \'\"‘’“”')
    return bool(re.match(r'^(?:라고|이라고|하다고|다고|로|으로|인지|인지는|인지를|일지|인지에|라는|라는\s*것|인|은지|여부|을|를|에|만으로|이라는)', lead))


def review_valuation_claims(text: str, evidence: dict[str, Any]) -> list[str]:
    """Review existing claim categories without a sentence-wide waiver.

    ``evidence`` is intentionally not interpreted as a fair-value or opinion
    benchmark: the current source schema does not establish either contract.
    Numeric checks, company ownership and source handling remain separate.
    """
    del evidence
    findings = []
    for clause, sentence_context in _clauses(text):
        claims = [ValuationClaim(code, match.start(), match.end())
                  for code, pattern in CLAIM_PATTERNS for match in pattern.finditer(clause)]
        # Splitting a contrast must not lose its metric context. Negation is
        # still local to this clause; the original sentence only supplies topic.
        contextual_patterns = []
        if re.search(r'PER|PBR|주가수익비율|주가순자산비율', sentence_context, re.I):
            contextual_patterns.extend([
                ('unsupported_valuation_assessment', re.compile(r'안정적(?:인)?\s*(?:수준|밸류에이션|평가)')),
                ('unsupported_valuation_average', re.compile(r'평균\s*수준')),
            ])
        if '부채비율' in sentence_context:
            contextual_patterns.append(('unsupported_balance_sheet_assessment', re.compile(r'안정적|건전성.{0,10}(?:높|양호|우수)')))
        for code, pattern in contextual_patterns:
            for match in pattern.finditer(clause):
                if not any(existing.code == code and existing.start <= match.start() and existing.end >= match.end() for existing in claims):
                    claims.append(ValuationClaim(code, match.start(), match.end()))
        for claim in sorted(claims, key=lambda item: (item.start, item.end)):
            if _is_definition(clause, claim) or _is_locally_deferred(clause, claim, claims):
                continue
            findings.append(claim.code)
    return list(dict.fromkeys(findings))
