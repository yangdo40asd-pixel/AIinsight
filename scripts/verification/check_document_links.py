"""Check repository-local Markdown links; external sites are not requested."""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[2]
LINK = re.compile(r'!?\[[^\]\n]*\]\((<[^>]+>|[^)\n]+)\)')


def check_links(root: Path = ROOT) -> list[str]:
    failures = []
    documents = [root / 'README.md', root / 'AGENTS.md',
                 *(root / 'docs').rglob('*.md'), *(root / 'tests').rglob('*.md')]
    for document in documents:
        if not document.is_file():
            failures.append(f'Missing document: {document.relative_to(root)}')
            continue
        content = document.read_text(encoding='utf-8-sig')
        for match in LINK.finditer(content):
            target = match[1].strip('<>')
            # Link titles are not used by the maintained document set.
            parsed = urlsplit(target)
            if parsed.scheme or target.startswith('#'):
                continue
            destination = document.parent / unquote(parsed.path)
            if not destination.exists():
                failures.append(f'{document.relative_to(root)}: {target}')
    return failures


if __name__ == '__main__':
    broken = check_links()
    for message in broken:
        print(message)
    print(f'Broken local links: {len(broken)}')
    raise SystemExit(bool(broken))
