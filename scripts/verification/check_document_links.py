"""Check repository-local Markdown links; external sites are not requested."""
from __future__ import annotations

import os
import re
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[2]
LINK = re.compile(r'!?\[[^\]\n]*\]\((<[^>]+>|[^)\n]+)\)')
DOCUMENT_ROOTS = {("docs",), ("tests",), ("scripts",), (".agents", "skills")}
HIDDEN_PROJECT_DIRS = {".agents", ".github"}
IGNORED_DIRS = {"_local", "__pycache__", "venv", "node_modules", "build", "dist"}


def _documents(root: Path) -> Iterator[Path]:
    yield root / "README.md"
    yield root / "AGENTS.md"
    for directory, subdirs, files in os.walk(root):
        current = Path(directory)
        subdirs[:] = sorted(
            name for name in subdirs if name not in IGNORED_DIRS
            and (not name.startswith(".") or name in HIDDEN_PROJECT_DIRS)
        )
        relative_parts = current.relative_to(root).parts
        maintained = any(relative_parts[:len(parts)] == parts for parts in DOCUMENT_ROOTS)
        for name in sorted(files):
            if current == root and name == "AGENTS.md":
                continue
            if name in {"AGENTS.md", "AGENTS.override.md"} or (maintained and name.endswith(".md")):
                yield current / name


def _local_links(document: Path) -> Iterator[tuple[str, Path]]:
    content = document.read_text(encoding="utf-8-sig")
    for match in LINK.finditer(content):
        target = match[1].strip("<>")
        # Link titles are not used by the maintained document set.
        parsed = urlsplit(target)
        if parsed.scheme or parsed.netloc or not parsed.path:
            continue
        yield target, (document.parent / unquote(parsed.path)).resolve()


def check_links(root: Path = ROOT) -> list[str]:
    failures = []
    for document in _documents(root):
        if not document.is_file():
            failures.append(f'Missing document: {document.relative_to(root)}')
            continue
        for target, destination in _local_links(document):
            if not destination.exists():
                failures.append(f'{document.relative_to(root)}: {target}')
    return failures


def check_plan_links(root: Path = ROOT) -> list[str]:
    agent_guide = root / "AGENTS.md"
    plan_index = root / "docs" / "plans" / "README.md"
    if not agent_guide.is_file() or not plan_index.is_file():
        return ["AGENTS.md and docs/plans/README.md are required to find active plans."]

    failures = []
    if plan_index.resolve() not in {destination for _, destination in _local_links(agent_guide)}:
        failures.append("AGENTS.md: link to docs/plans/README.md")
    index_targets = {destination for _, destination in _local_links(plan_index)}
    for plan in sorted(plan_index.parent.joinpath("active").glob("*.md")):
        if plan.resolve() not in index_targets:
            failures.append(f"docs/plans/README.md: link to {plan.relative_to(plan_index.parent).as_posix()}")
    return failures


if __name__ == '__main__':
    broken = check_links()
    for message in broken:
        print(message)
    print(f'Broken local links: {len(broken)}')
    missing = check_plan_links()
    for message in missing:
        print(message)
    print(f'Missing plan links: {len(missing)}')
    raise SystemExit(bool(broken or missing))
