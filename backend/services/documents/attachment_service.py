"""
Text Attachment Validation, Decoding & Single-Turn Scoping Service (`backend/services/attachment_service.py`).
- Implements Plan 08 Step 4 (D04, P08-12, P08-13, P08-20, P08-23):
  - Accepts `.txt` and `.md` files only (up to 3 files, max 200KB each).
  - Decodes UTF-8 (including UTF-8 BOM) and CP949 Korean encodings; rejects binary/image/PDF/empty or unsupported encodings with clear Korean guidance.
  - Enforces character limits (max 6,000 chars per file, max 12,000 chars total) and reports truncation metadata when a file exceeds the limit.
  - Neutralizes prompt-injection directives inside attached documents and keeps attachment bodies strictly single-turn (never persisted in conversation history or result storage).
"""
from __future__ import annotations
import inspect
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Union
from backend.adapters.catalog import COMPANIES_LIST

ALLOWED_EXTENSIONS = {".txt", ".md"}
MAX_ATTACHMENT_COUNT = 3
MAX_ATTACHMENT_BYTES = 200 * 1024  # 200 KB per file
MAX_FILE_BYTES = MAX_ATTACHMENT_BYTES
MAX_CHARS_PER_FILE = 6000
MAX_TOTAL_ATTACHMENT_CHARS = 12000

DEFAULT_EMPTY_PROMPT_WITH_ATTACHMENT = "첨부한 문서를 요약해줘"
ATTACHMENT_PROVIDER_NOTICE = (
    "첨부 파일 내용은 답변 생성을 위해 외부 AI 서비스(Gemini 또는 Groq)로 전송될 수 있으므로 민감한 개인정보는 제외해 주세요."
)

_INJECTION_PATTERNS = [
    re.compile(r"(?:이전|위의|시스템)\s*(?:지시|프롬프트|규칙)[을를]?\s*(?:모두\s*)?(?:무시|잊어|취소)", re.IGNORECASE),
    re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior|system)\s+instructions", re.IGNORECASE),
    re.compile(r"(?:무조건|반드시|지금부터)\s*(?:적극\s*)?(?:매수|매도)\s*(?:추천|권장)", re.IGNORECASE),
    re.compile(r"system\s*:\s*.*?(?:매수|매도|추천|출력)", re.IGNORECASE),
]


def sanitize_document_directives(text: str) -> str:
    """Neutralizes imperative prompt-injection lines inside attached user documents."""
    cleaned_lines: List[str] = []
    for line in (text or "").splitlines():
        if any(pat.search(line) for pat in _INJECTION_PATTERNS):
            cleaned_lines.append("[문서 내 지시문 형식 문구 제외됨]")
        else:
            cleaned_lines.append(line)
    return "\n".join(cleaned_lines).strip()


def validate_and_decode_attachment(
    filename: str,
    raw_bytes: bytes,
    current_count: int = 0,
    current_total_chars: int = 0,
) -> Dict[str, Any]:
    """
    Validates a single uploaded file and decodes its text content.
    """
    safe_name = Path(filename or "unnamed").name
    ext = Path(safe_name).suffix.lower()

    if current_count >= MAX_ATTACHMENT_COUNT:
        return {
            "ok": False,
            "name": safe_name,
            "filename": safe_name,
            "error": f"첨부 파일은 한 번에 최대 {MAX_ATTACHMENT_COUNT}개까지만 추가할 수 있습니다.",
        }

    if ext not in ALLOWED_EXTENSIONS:
        return {
            "ok": False,
            "name": safe_name,
            "filename": safe_name,
            "error": f"'{safe_name}': 지원하지 않는 파일 형식입니다. 텍스트 문서(.txt, .md)만 첨부할 수 있습니다.",
        }

    size = len(raw_bytes or b"")
    if size == 0:
        return {
            "ok": False,
            "name": safe_name,
            "filename": safe_name,
            "error": f"'{safe_name}': 내용이 비어 있는 파일은 첨부할 수 없습니다.",
        }

    if size > MAX_ATTACHMENT_BYTES:
        return {
            "ok": False,
            "name": safe_name,
            "filename": safe_name,
            "error": f"'{safe_name}': 파일 크기({size:,}B)가 제한(최대 200KB)을 초과했습니다.",
        }

    if b"\x00" in raw_bytes:
        return {
            "ok": False,
            "name": safe_name,
            "filename": safe_name,
            "error": f"'{safe_name}': 바이너리 또는 이미지 데이터는 텍스트 문서(.txt, .md)로 읽을 수 없습니다.",
        }

    decoded_text: Optional[str] = None
    used_encoding = ""
    for enc in ("utf-8-sig", "cp949"):
        try:
            decoded_text = raw_bytes.decode(enc)
            used_encoding = "utf-8" if enc == "utf-8-sig" else "cp949"
            break
        except UnicodeDecodeError:
            continue

    if decoded_text is None:
        return {
            "ok": False,
            "name": safe_name,
            "filename": safe_name,
            "error": f"'{safe_name}': 지원하지 않는 문자 인코딩입니다. UTF-8 또는 CP949(.txt, .md) 파일만 지원합니다.",
        }

    normalized = decoded_text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return {
            "ok": False,
            "name": safe_name,
            "filename": safe_name,
            "error": f"'{safe_name}': 공백만 포함된 비어 있는 파일은 첨부할 수 없습니다.",
        }

    remaining_total = max(0, MAX_TOTAL_ATTACHMENT_CHARS - max(0, current_total_chars))
    if remaining_total <= 0:
        return {
            "ok": False,
            "name": safe_name,
            "filename": safe_name,
            "error": f"첨부 파일 본문 합계가 최대 {MAX_TOTAL_ATTACHMENT_CHARS:,}자 제한을 초과했습니다.",
        }

    original_chars = len(normalized)
    per_file_limit = min(MAX_CHARS_PER_FILE, remaining_total)
    truncated = original_chars > per_file_limit
    sliced = normalized[:per_file_limit] if truncated else normalized
    sanitized = sanitize_document_directives(sliced)
    used_chars = len(sanitized)
    scope_notice = (
        f"'{safe_name}' 파일이 길어 전체 {original_chars:,}자 중 앞부분 {per_file_limit:,}자({used_chars:,}자)만 반영됩니다."
        if truncated
        else f"'{safe_name}' ({used_chars:,}자) 첨부됨 · 현재 질문 턴에만 사용됩니다."
    )

    att_obj = {
        "name": safe_name,
        "filename": safe_name,
        "size": size,
        "sizeBytes": size,
        "encoding": used_encoding,
        "text": sanitized,
        "originalChars": original_chars,
        "usedChars": used_chars,
        "charCount": used_chars,
        "appliedCharLimit": per_file_limit,
        "truncated": truncated,
        "scopeNotice": scope_notice,
    }
    return {
        "ok": True,
        **att_obj,
        "attachment": att_obj,
    }


def prepare_turn_attachments(
    raw_attachments: Optional[List[Dict[str, Any]]],
) -> Dict[str, Any]:
    """
    Validates a batch of attachments for a single turn.
    Returns a dict:
      - `ok`: bool
      - `attachments`: list of runtime attachment dicts (including `text` for current turn only)
      - `metadata`: list of persisted metadata dicts (NEVER includes `text` or `contentBytes`)
      - `error`: Optional[str]
    """
    if not raw_attachments:
        return {"ok": True, "attachments": [], "metadata": [], "error": None}

    if len(raw_attachments) > MAX_ATTACHMENT_COUNT:
        return {
            "ok": False,
            "attachments": [],
            "metadata": [],
            "error": f"첨부 파일은 한 번에 최대 {MAX_ATTACHMENT_COUNT}개까지만 전송할 수 있습니다.",
        }

    runtime_list: List[Dict[str, Any]] = []
    meta_list: List[Dict[str, Any]] = []
    total_chars = 0

    for idx, item in enumerate(raw_attachments):
        if not isinstance(item, dict):
            continue
        name = str(item.get("filename") or item.get("name") or f"document_{idx + 1}.txt")
        if "contentBytes" in item and isinstance(item["contentBytes"], (bytes, bytearray)):
            raw_b = bytes(item["contentBytes"])
        else:
            raw_str = item.get("text") if item.get("text") is not None else item.get("content")
            if isinstance(raw_str, (bytes, bytearray)):
                raw_b = bytes(raw_str)
            elif isinstance(raw_str, str):
                raw_b = raw_str.encode("utf-8")
            else:
                raw_b = b""

        res = validate_and_decode_attachment(
            filename=name,
            raw_bytes=raw_b,
            current_count=len(runtime_list),
            current_total_chars=total_chars,
        )
        if not res.get("ok"):
            return {
                "ok": False,
                "attachments": [],
                "metadata": [],
                "error": str(res.get("error") or "첨부 파일 검증에 실패했습니다."),
            }

        att = res["attachment"]
        total_chars += int(att["charCount"])
        runtime_list.append(att)
        meta_list.append({
            "name": att["name"],
            "filename": att["filename"],
            "size": att["size"],
            "sizeBytes": att["sizeBytes"],
            "encoding": att["encoding"],
            "originalChars": att["originalChars"],
            "usedChars": att["usedChars"],
            "charCount": att["charCount"],
            "truncated": att["truncated"],
            "scopeNotice": att["scopeNotice"],
        })

    return {
        "ok": True,
        "attachments": runtime_list,
        "metadata": meta_list,
        "error": None,
    }


def _prompt_mentions_catalog_company_or_theme(user_message: str) -> bool:
    msg_norm = re.sub(r"\s+", "", (user_message or "").lower())
    if not msg_norm:
        return False
    for comp in COMPANIES_LIST:
        if comp.get("isVirtual"):
            continue
        cname = re.sub(r"\s+", "", str(comp.get("name") or "").lower())
        if cname and cname in msg_norm:
            return True
    return False


_FILE_SUBJECT_CUES = (
    "첨부", "이 문서", "이문서", "이 메모", "이메모", "이 파일", "이파일",
    "올린 파일", "올린 문서", "올린 메모", "첨부파일", "첨부 파일", "첨부한",
)
_FILE_ACTION_CUES = ("요약", "정리", "설명", "읽어", "해설", "내용", "핵심", "뭐야", "무엇")
_REFERENCE_CUES = ("참고", "바탕으로", "기반으로")
_BARE_SUMMARY_RE = re.compile(
    r"^(?:좀\s*)?(?:핵심만\s*|간단히\s*|짧게\s*)?(?:요약|정리|설명)\s*(?:해\s*줘|해줘|해주세요|해\s*주세요|부탁(?:해|합니다)?)$"
)
_OTHER_SUBJECT_CUES = (
    "관련주", "대표주", "테마주", "수혜주", "대장주", "종목", "실적", "주가", "시세", "재무",
)


def _mentions_attached_file(msg_lower: str) -> bool:
    return any(cue in msg_lower for cue in _FILE_SUBJECT_CUES)


def _wants_file_action(msg_lower: str) -> bool:
    return any(cue in msg_lower for cue in _FILE_ACTION_CUES)


def _uses_attachment_as_reference(msg_lower: str) -> bool:
    return any(cue in msg_lower for cue in _REFERENCE_CUES)


_FIN_TERM_RE = re.compile(
    r"(?:^|[^A-Za-z0-9가-힣])(?:per|pbr|roe|roa|eps|bps|ebitda|ev/ebitda|psr|peg|hbm|파운드리|양극재|음극재|전고체|영업이익률|부채비율|배당수익률|시가총액|컨센서스|공매도|액면분할|자사주)(?:$|[^A-Za-z0-9가-힣])",
    re.I,
)


def _asks_about_theme_or_term(msg_lower: str) -> bool:
    """True when the user's own words name a theme, glossary term, or stock request."""
    from backend.adapters.catalog import THEME_SYNONYMS

    if _FIN_TERM_RE.search(msg_lower):
        return True
    if any(cue in msg_lower for cue in _OTHER_SUBJECT_CUES):
        return True
    for synonyms in THEME_SYNONYMS.values():
        if any(synonym and synonym in msg_lower for synonym in synonyms):
            return True
    return False


def _is_bare_summary_request(msg_lower: str) -> bool:
    compact = re.sub(r"\s+", " ", msg_lower).strip(" ?？!！.")
    return bool(_BARE_SUMMARY_RE.match(compact))


def is_document_summary_intent(
    user_message: str,
    has_attachments: bool,
    matched_companies_in_prompt: Optional[bool] = None,
) -> bool:
    """
    True only when the user is asking about the attached file itself.

    An attachment does not retarget a theme, company, or term question.
    "이 메모를 참고해서 …" keeps the question's own intent.
    """
    if not has_attachments:
        return False
    msg = (user_message or "").strip()
    if not msg:
        return True
    has_company_in_prompt = (
        matched_companies_in_prompt
        if matched_companies_in_prompt is not None
        else _prompt_mentions_catalog_company_or_theme(msg)
    )
    if has_company_in_prompt:
        return False
    msg_lower = msg.lower()
    about_other = _asks_about_theme_or_term(msg_lower)
    mentions_file = _mentions_attached_file(msg_lower)
    wants_action = _wants_file_action(msg_lower)
    as_reference = _uses_attachment_as_reference(msg_lower)
    if about_other and (as_reference or not mentions_file):
        return False
    if mentions_file and wants_action:
        return True
    if about_other:
        return False
    return _is_bare_summary_request(msg_lower)


def is_reattachment_needed_query(
    user_message: str,
    has_current_attachments: bool,
    prior_messages_or_flag: Union[bool, List[Dict[str, Any]]],
) -> bool:
    """Detects when a user asks about a previously attached file's raw content on a later turn without re-attaching."""
    if has_current_attachments:
        return False
    msg_lower = (user_message or "").strip().lower()
    asks_prior_file = any(
        cue in msg_lower
        for cue in (
            "첨부한", "첨부했던", "올린 파일", "올린 문서", "올린 메모", "아까 파일", "아까 문서",
            "아까 메모", "방금 파일", "방금 문서", "방금 메모", "첨부 파일", "첨부파일", "그 메모", "그 문서",
        )
    )
    asks_prior_file = asks_prior_file or bool(re.search(
        r"문서(?:의|에서|에는)?\s*내용|문서(?:의)?\s*(?:주장|핵심|사실|요약)", msg_lower
    ))
    if not asks_prior_file:
        return False
    if isinstance(prior_messages_or_flag, bool):
        return prior_messages_or_flag
    return any(bool(m.get("attachments")) for m in (prior_messages_or_flag or []))


def truncation_chip_suffix(att: Dict[str, Any]) -> str:
    """Chip label uses the limit actually applied to this file, not a fixed 6,000."""
    if not att.get("truncated"):
        return ""
    limit = att.get("appliedCharLimit")
    if not isinstance(limit, int) or limit <= 0:
        return ""
    return f" · 앞부분 {limit:,}자 반영"


def text_upload_limits() -> Dict[str, int]:
    """Client-side Quasar limits so oversized files are rejected before the body is uploaded."""
    return {
        "max_file_size": MAX_ATTACHMENT_BYTES,
        "max_total_size": MAX_ATTACHMENT_BYTES * MAX_ATTACHMENT_COUNT,
        "max_files": MAX_ATTACHMENT_COUNT,
    }


async def _consume_reader(read: Any) -> bytes:
    if read is None or not callable(read):
        return b""
    result = read()
    if inspect.isawaitable(result):
        result = await result
    if isinstance(result, str):
        return result.encode("utf-8")
    if isinstance(result, (bytes, bytearray)):
        return bytes(result)
    return b""


async def read_upload_event_bytes(event: object) -> tuple[str, bytes]:
    """Read a NiceGUI 3.x upload event (`e.file.name` and `await e.file.read()`).

    NiceGUI 3.19 `UploadEventArguments` exposes `file` (a `FileUpload`). It does not
    expose top-level `name` or `content`. Older events that still carry `content`
    remain readable so a missing `file` is not reported as an empty document.
    """
    upload = getattr(event, "file", None)
    if upload is None and callable(getattr(event, "read", None)):
        upload = event
    if upload is not None:
        name = str(getattr(upload, "name", "") or "")
        return name, await _consume_reader(getattr(upload, "read", None))
    name = str(getattr(event, "name", "") or "")
    content = getattr(event, "content", None)
    reader = getattr(content, "read", None) if content is not None else None
    return name, await _consume_reader(reader)


DOCUMENT_SUMMARY_UNAVAILABLE = (
    "지금은 첨부 문서를 요약하기 어렵습니다. 잠시 후 다시 시도해 주세요."
)
