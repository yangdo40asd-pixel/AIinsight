"""Check import direction and retired service paths in maintained Python code."""
from __future__ import annotations

import ast
from importlib.util import resolve_name
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
SOURCE_DIRS = ("backend", "db", "frontend", "scripts", "tests")
UI_AND_ENTRYPOINTS = ("frontend", "nicegui", "main", "backend.app", "backend.api")
UPPER_LAYERS = (*UI_AND_ENTRYPOINTS, "backend.services", "backend.llm", "backend.report_worker")
SERVICE_PREFIX = "backend.services."
DOTTED_NAME = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+")


def _imports(node: ast.AST, package: str) -> list[str]:
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if isinstance(node, ast.ImportFrom):
        module = node.module or ""
        if node.level:
            try:
                module = resolve_name("." * node.level + module, package)
            except ImportError:
                return []
        return [module, *(f"{module}.{alias.name}" for alias in node.names)]
    return []


def _under(module: str, namespace: str) -> bool:
    return module == namespace or module.startswith(namespace + ".")


def _retired_service_path(target: str, service_packages: set[str]) -> bool:
    if not target.startswith(SERVICE_PREFIX):
        return False
    return target.removeprefix(SERVICE_PREFIX).partition(".")[0] not in service_packages


def check_dependencies(root: Path = ROOT) -> list[str]:
    service_packages = {
        marker.parent.name for marker in (root / "backend" / "services").glob("*/__init__.py")
    }
    sources = [root / "main.py", *(source for directory in SOURCE_DIRS
                                   for source in (root / directory).rglob("*.py"))]
    failures: list[str] = []
    for path in sorted(sources):
        relative = path.relative_to(root)
        package = ".".join(relative.parts[:-1])
        blocked = ()
        if relative.parts[:2] == ("backend", "services"):
            blocked = UI_AND_ENTRYPOINTS
        elif relative.parts[0] == "db" or relative.parts[:2] == ("backend", "adapters"):
            blocked = UPPER_LAYERS
        try:
            source = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(relative))
        except (OSError, UnicodeError, SyntaxError) as exc:
            failures.append(f"{relative.as_posix()}: cannot parse Python source: {exc}")
            continue

        for node in ast.walk(source):
            targets = _imports(node, package)
            # Tests and diagnostic scripts also refer to imports through patch paths.
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and DOTTED_NAME.fullmatch(node.value):
                targets.append(node.value)
            for target in targets:
                location = f"{relative.as_posix()}:{node.lineno}"
                if _retired_service_path(target, service_packages):
                    failures.append(f"{location}: use the service subpackage for {target}")
                    break
                if not isinstance(node, ast.Constant) and any(_under(target, name) for name in blocked):
                    failures.append(f"{location}: disallowed dependency on {target}")
                    break
    return failures


if __name__ == "__main__":
    failures = check_dependencies()
    for failure in failures:
        print(failure)
    print(f"Dependency checks failed: {len(failures)}")
    raise SystemExit(bool(failures))
