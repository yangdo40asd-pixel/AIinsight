"""Curated public documents shared by the API and the NiceGUI viewer."""
import logging
import posixpath
import re
from urllib.parse import unquote, urlsplit

from backend.config import PROJECT_ROOT

logger = logging.getLogger(__name__)
PUBLIC_DOCUMENTS = (
    ("README", "docs/portfolio/overview.md", "서비스 소개와 구현 범위"),
    ("USAGE", "docs/operations/user-guide.md", "질문·기록·첨부·캔버스 사용 안내"),
    ("SETUP", "docs/operations/setup.md", "설치와 실행 안내"),
    ("ARCH", "docs/design/system-architecture.md", "질문 처리와 시스템 구조"),
    ("STACK", "docs/design/tech-stack-and-architecture.md", "기술과 데이터 공급자"),
    ("QUALITY", "docs/quality/README.md", "검증 방법과 확인된 한계"),
)


def get_project_docs() -> list[dict[str, str]]:
    documents = []
    for doc_id, relative_path, title in PUBLIC_DOCUMENTS:
        try:
            content = (PROJECT_ROOT / relative_path).read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            logger.error("Public document unavailable: %s", relative_path, exc_info=True)
            continue
        documents.append({"id": doc_id, "title": title, "path": relative_path, "content": content})
    return documents


def prepare_document_view(document: dict[str, str], documents: list[dict[str, str]]) -> tuple[str, list[dict[str, str]]]:
    """Resolve local Markdown references as viewer navigation, not HTTP paths."""
    by_path = {doc['path']: doc for doc in documents}
    related: dict[str, dict[str, str]] = {}

    def local_reference(match: re.Match) -> str:
        label, target = match.group(1), match.group(2).strip('<>')
        if urlsplit(target).scheme or target.startswith('#'):
            return match.group(0)
        path = posixpath.normpath(posixpath.join(
            posixpath.dirname(document['path']), unquote(urlsplit(target).path)))
        other = by_path.get(path)
        if other and other['id'] != document['id']:
            related[other['id']] = other
        return label

    content = re.sub(r'(?<!!)\[([^\]\n]+)\]\(([^)\n]+)\)', local_reference, document['content'])
    return content, list(related.values())
