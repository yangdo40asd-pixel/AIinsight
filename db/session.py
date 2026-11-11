"""
MariaDB 우선, 로컬 SQLite 영구 폴백, 최종 인메모리 저장소 관리
"""

from __future__ import annotations
from contextlib import contextmanager
import logging
import os
from pathlib import Path
from typing import Any, Dict, Generator, Optional

_db_connected: bool = False
logger = logging.getLogger(__name__)


class DatabaseSessionManager:
    def __init__(self) -> None:
        self.engine: Optional[Any] = None
        self.session_factory: Optional[Any] = None
        self.connected = False
        self.mode = "in-memory-fallback"

    def _dispose_engine(self) -> None:
        engine = self.engine
        self.engine = None
        self.session_factory = None
        if engine is not None:
            try:
                engine.dispose()
            except Exception:
                logger.debug("Failed to dispose the previous MariaDB engine.", exc_info=True)

    def init_connection(self) -> bool:
        global _db_connected
        db_host = os.getenv("DB_HOST", "").strip()
        if not db_host:
            self._dispose_engine()
            self.connected = False
            self.mode = "in-memory-fallback"
            _db_connected = False
            if os.getenv("DB_FALLBACK_SQLITE_PATH", "").strip():
                logger.info("MariaDB is not configured; using the configured SQLite history store.")
                return self._initialize_sqlite_fallback()
            return False

        if self.connected and self.engine is not None and self.session_factory is not None:
            return True

        self._dispose_engine()
        engine = None
        try:
            from sqlalchemy import URL, create_engine, inspect, text
            from sqlalchemy.orm import sessionmaker

            url = URL.create(
                drivername="mysql+pymysql",
                username=os.getenv("DB_USER", "root"),
                password=os.getenv("DB_PASSWORD", ""),
                host=db_host,
                port=int(os.getenv("DB_PORT", "3306")),
                database=os.getenv("DB_NAME", "ai_insight"),
                query={"charset": "utf8mb4"},
            )
            engine = create_engine(url, pool_pre_ping=True, pool_recycle=3600)
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            required_tables = {"conversations", "messages", "conversation_context", "analysis_results"}
            missing_tables = required_tables - set(inspect(engine).get_table_names())
            if missing_tables:
                raise RuntimeError(
                    "Required MariaDB tables are missing: " + ", ".join(sorted(missing_tables))
                )
            conversation_columns = {
                column["name"] for column in inspect(engine).get_columns("conversations")
            }
            if "session_id" not in conversation_columns:
                raise RuntimeError("conversations.session_id is required for per-browser history isolation")

            # Add the UI presentation table without changing existing message rows.
            from db.models import Base, MessagePresentationModel
            Base.metadata.create_all(engine, tables=[MessagePresentationModel.__table__])

            self.engine = engine
            self.session_factory = sessionmaker(bind=engine, expire_on_commit=False)
            self.connected = True
            self.mode = "mariadb-sqlalchemy"
            _db_connected = True
            return True
        except Exception as exc:
            if engine is not None:
                try:
                    engine.dispose()
                except Exception:
                    logger.debug("Failed to dispose an unavailable MariaDB engine.", exc_info=True)
            self.engine = None
            self.session_factory = None
            self.connected = False
            self.mode = "in-memory-fallback"
            _db_connected = False
            orig = getattr(exc, "orig", None)
            args = getattr(orig, "args", ()) or getattr(exc, "args", ())
            error_code = args[0] if args and isinstance(args[0], int) else None
            logger.warning(
                "MariaDB unavailable (%s, code=%s); trying persistent SQLite fallback.",
                type(exc).__name__, error_code,
            )
            return self._initialize_sqlite_fallback()

    def _initialize_sqlite_fallback(self) -> bool:
        """Keep conversation history on disk when the configured MariaDB is unavailable."""
        global _db_connected
        engine = None
        try:
            from sqlalchemy import URL, create_engine, text
            from sqlalchemy.orm import sessionmaker
            from db.models import Base, SQLALCHEMY_AVAILABLE

            if not SQLALCHEMY_AVAILABLE:
                raise RuntimeError("SQLAlchemy is unavailable for the SQLite fallback.")

            raw_path = os.getenv("DB_FALLBACK_SQLITE_PATH", ".local/ai_insight.sqlite3").strip()
            db_path = Path(raw_path or ".local/ai_insight.sqlite3")
            if not db_path.is_absolute():
                db_path = Path(__file__).resolve().parent.parent / db_path
            db_path.parent.mkdir(parents=True, exist_ok=True)

            engine = create_engine(
                URL.create(drivername="sqlite", database=str(db_path)),
                connect_args={"check_same_thread": False},
                pool_pre_ping=True,
            )
            Base.metadata.create_all(engine)
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))

            self.engine = engine
            self.session_factory = sessionmaker(bind=engine, expire_on_commit=False)
            self.connected = True
            self.mode = "sqlite-persistent-fallback"
            _db_connected = True
            logger.warning("Persistent SQLite history fallback is active.")
            return True
        except Exception as exc:
            if engine is not None:
                try:
                    engine.dispose()
                except Exception:
                    logger.debug("Failed to dispose the SQLite fallback engine.", exc_info=True)
            self.engine = None
            self.session_factory = None
            self.connected = False
            self.mode = "in-memory-fallback"
            _db_connected = False
            logger.error(
                "Persistent SQLite fallback unavailable (%s); history remains in memory.",
                type(exc).__name__,
            )
            logger.debug("SQLite fallback initialization failure details.", exc_info=True)
            return False

    def initialize(self) -> bool:
        return self.init_connection()

    @contextmanager
    def get_session(self) -> Generator[Any, None, None]:
        if self.session_factory is None and not self.init_connection():
            raise RuntimeError("MariaDB is not configured or its schema is unavailable.")
        assert self.session_factory is not None
        session = self.session_factory()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def status_dict(self) -> Dict[str, Any]:
        return {
            "connected": self.connected,
            "mode": self.mode,
            "persistent": self.connected,
            "primaryConnected": self.mode == "mariadb-sqlalchemy",
            "hostConfigured": bool(os.getenv("DB_HOST", "").strip()),
        }


db_session_manager = DatabaseSessionManager()
db_manager = db_session_manager


def is_database_connected() -> bool:
    return _db_connected
