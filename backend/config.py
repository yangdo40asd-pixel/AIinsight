"""Project paths and launch settings, independent of the caller's directory."""
from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
from typing import Mapping

PROJECT_ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class GroqSettings:
    api_key: str = field(repr=False)
    model: str


def groq_settings() -> GroqSettings:
    return GroqSettings(os.getenv("GROQ_API_KEY", "").strip(),
                        os.getenv("GROQ_MODEL", "openai/gpt-oss-20b").strip())


@dataclass(frozen=True)
class GeminiSettings:
    api_key: str = field(repr=False)
    model: str


def gemini_settings() -> GeminiSettings:
    return GeminiSettings(
        os.getenv("GEMINI_API_KEY", "").strip(),
        os.getenv("GEMINI_MODEL", "").strip() or "gemini-3.5-flash-lite",
    )


def dart_api_key() -> str:
    return next((os.getenv(name, "").strip()
                 for name in ("DART_API_KEY", "OPENDART_API_KEY", "OPEN_DART_API_KEY")
                 if os.getenv(name, "").strip()), "")


@dataclass(frozen=True)
class DatabaseSettings:
    host: str
    port: int
    user: str
    password: str = field(repr=False)
    name: str


def database_settings() -> DatabaseSettings:
    host = os.getenv("DB_HOST", "").strip()
    # Unused optional DB values must not prevent in-memory mode.
    port = int(os.getenv("DB_PORT", "3306")) if host else 3306
    return DatabaseSettings(host, port, os.getenv("DB_USER", "root"),
                            os.getenv("DB_PASSWORD", ""), os.getenv("DB_NAME", "ai_insight"))


def database_host_configured() -> bool:
    return bool(os.getenv("DB_HOST", "").strip())


def daily_report_path() -> Path:
    value = os.getenv("DAILY_REPORT_PATH", "").strip()
    return PROJECT_ROOT / (value or "_local/data/daily_reports.sqlite3")


def daily_reports_enabled() -> bool:
    return os.getenv("DAILY_REPORT_SCHEDULE", "true").strip().lower() in {"true", "1"}


def load_project_environment() -> None:
    """Existing process settings take priority over the project's .env file."""
    from dotenv import load_dotenv

    load_dotenv(PROJECT_ROOT / ".env", override=False)


@dataclass(frozen=True)
class RuntimeSettings:
    host: str
    port: int
    show_browser: bool


def runtime_settings(environ: Mapping[str, str] | None = None) -> RuntimeSettings:
    env = os.environ if environ is None else environ
    value = env.get("NICEGUI_PORT", env.get("PORT", "8080"))
    try:
        port = int(value)
    except ValueError:
        raise ValueError("NICEGUI_PORT 또는 PORT는 1~65535 정수여야 합니다.") from None
    if not 1 <= port <= 65535:
        raise ValueError("NICEGUI_PORT 또는 PORT는 1~65535 정수여야 합니다.")
    show = env.get("NICEGUI_SHOW", "true").strip().lower()
    if show not in {"true", "false", "1", "0"}:
        raise ValueError("NICEGUI_SHOW는 true/false 또는 1/0이어야 합니다.")
    return RuntimeSettings(
        host=env.get("NICEGUI_HOST", "0.0.0.0").strip() or "0.0.0.0",
        port=port,
        show_browser=show in {"true", "1"},
    )
