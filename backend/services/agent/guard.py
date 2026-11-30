"""3-Rule Hallucination Guard for the conversational financial agent (Plan 18 §3.4).

Replaces the brittle 569-line legacy phrasing validator with 3 focused, deterministic
factual safety checks that preserve natural human-like conversation:
1. Ungrounded financial number detection (amounts, percentages, valuation multiples)
2. URL & official source integrity (strip unverified URLs, keep only Python-collected sources)
3. Internal prompt/token leak & formatting hygiene
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Set


_URL_RE = re.compile(r"https?://[^\s)\]>\"']+")
_MARKDOWN_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^)]+)\)")
_INTERNAL_LEAK_RE = re.compile(
    r"<<<DECISIONS>>>.*|\[(?:시스템|SYSTEM|내부\s*프롬프트)\][^\n]*|agentMemory|tool_calls",
    re.S | re.I,
)
_FINANCIAL_CLAIM_RE = re.compile(
    r"(?:"
    r"[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?\s*(?:원|억\s*원|조\s*원|만\s*원|억|조)"
    r"|[+-]?\d+(?:\.\d+)?\s*(?:조\s*\d[\d,]*\s*억|조\s*원|억\s*원|조|억)"
    r"|[+-]?\d+(?:\.\d+)?\s*%"
    r"|\b(?:PER|PBR|ROE|EPS|BPS)\s*[:=]?\s*[+-]?\d[\d,]*(?:\.\d+)?\s*(?:배|%|원)?"
    r"|[+-]?\d+(?:\.\d+)?\s*배"
    r")",
    re.I,
)
_NUMBER_TOKEN_RE = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?")


def _extract_numeric_values(text: str) -> Set[float]:
    values: Set[float] = set()
    for match in _NUMBER_TOKEN_RE.findall(text or ""):
        cleaned = match.replace(",", "")
        try:
            val = float(cleaned)
        except ValueError:
            continue
        values.add(val)
        values.add(round(val, 1))
        values.add(round(val, 0))
    return values


def _value_supported(val: float, evidence_values: Set[float]) -> bool:
    if val in evidence_values or round(val, 1) in evidence_values or round(val, 0) in evidence_values:
        return True
    # Allow small rounding tolerance (e.g., 4.79% stated as 4.8%, 1,049.4조 stated as 1,049조)
    for ev in evidence_values:
        if ev == 0:
            continue
        if abs(ev - val) <= max(0.15, abs(ev) * 0.012):
            return True
        # Handle 조 <-> 억 unit conversion (e.g., 10,000억 <-> 1조)
        if abs(ev / 10000.0 - val) <= max(0.15, abs(ev / 10000.0) * 0.02):
            return True
        if abs(ev * 10000.0 - val) <= max(1.0, abs(ev * 10000.0) * 0.02):
            return True
    return False


def check_ungrounded_numbers(
    answer_text: str,
    evidence_text: str,
    *,
    has_grounded_company_data: bool,
) -> List[str]:
    """Rule 1: Verify financial amounts, percentages, and valuation ratios exist in retrieved evidence."""
    if not has_grounded_company_data or not answer_text.strip():
        return []
    evidence_values = _extract_numeric_values(evidence_text)
    if not evidence_values:
        return []

    ungrounded: List[str] = []
    seen: set[str] = set()
    for match in _FINANCIAL_CLAIM_RE.finditer(answer_text):
        phrase = match.group(0).strip()
        if not phrase or phrase in seen:
            continue
        nums = _NUMBER_TOKEN_RE.findall(phrase)
        if not nums:
            continue
        all_supported = True
        for num_str in nums:
            try:
                val = float(num_str.replace(",", ""))
            except ValueError:
                continue
            # Ignore trivial small structural counts like "2배" in general comparison prose if <= 10 and no decimal
            if phrase.endswith("배") and "." not in num_str and val in {1.0, 2.0, 3.0}:
                continue
            if not _value_supported(val, evidence_values):
                all_supported = False
                break
        if not all_supported:
            seen.add(phrase)
            ungrounded.append(phrase)
    return ungrounded


def sanitize_urls_and_sources(
    answer_text: str,
    sources: List[Dict[str, Any]],
) -> tuple[str, List[Dict[str, Any]]]:
    """Rule 2: Strip raw URLs from conversational body and keep only verified Python-collected sources."""
    text = _MARKDOWN_LINK_RE.sub(r"\1", answer_text or "")
    text = _URL_RE.sub("", text)
    # Clean dangling empty parentheses left by stripped URLs
    text = re.sub(r"\(\s*\)", "", text)

    verified_sources: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for src in sources or []:
        if not isinstance(src, dict):
            continue
        sid = str(src.get("sourceId") or "").strip()
        title = str(src.get("title") or src.get("shortLabel") or "").strip()
        if not sid or not title or sid in seen:
            continue
        seen.add(sid)
        verified_sources.append(src)
    return text, verified_sources


def sanitize_answer_text(answer_text: str) -> str:
    """Rule 3: Strip internal tokens and raw markdown clutter while keeping crisp readable Korean prose."""
    text = str(answer_text or "")
    text = _INTERNAL_LEAK_RE.sub("", text)
    # Clean markdown bold/headings/inline code so ui.label renders cleanly without raw asterisks
    text = re.sub(r"^\s*#{1,6}\s+", "", text, flags=re.M)
    text = re.sub(r"\*\*([^*\n]+)\*\*", r"\1", text)
    text = re.sub(r"__([^_\n]+)__", r"\1", text)
    text = re.sub(r"`([^`\n]+)`", r"\1", text)
    # Convert markdown list dashes at line start to clean Korean bullet
    text = re.sub(r"^\s*[-*]\s+", "• ", text, flags=re.M)
    # Collapse excessive whitespace
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def apply_hallucination_guard(
    answer_text: str,
    *,
    evidence_text: str,
    sources: List[Dict[str, Any]],
    has_grounded_company_data: bool,
) -> Dict[str, Any]:
    """Run all 3 deterministic checks and return sanitized answer, sources, and any numeric warnings."""
    cleaned_urls, verified_sources = sanitize_urls_and_sources(answer_text, sources)
    cleaned_text = sanitize_answer_text(cleaned_urls)
    ungrounded_numbers = check_ungrounded_numbers(
        cleaned_text,
        evidence_text,
        has_grounded_company_data=has_grounded_company_data,
    )
    return {
        "text": cleaned_text,
        "sources": verified_sources,
        "ungroundedNumbers": ungrounded_numbers,
        "passed": len(ungrounded_numbers) == 0,
    }
