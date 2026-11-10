"""
MariaDB 세션 매니저 (연결 설정 및 인메모리 폴백 제어)
"""

from __future__ import annotations
from contextlib import contextmanager
import logging
import os
from typing import Any, Dict, Generator, Optional

_db_connected: bool = False
logger = logging.getLogger(__name__)


class DatabaseSessionManager:
    def __init__(self) -> None:
        self.engine: Optional[Any] = None
        self.session_factory: Optional[Any] = None
        self.connected = False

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
            _db_connected = False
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

            self.engine = engine
            self.session_factory = sessionmaker(bind=engine, expire_on_commit=False)
            self.connected = True
            _db_connected = True
            return True
        except Exception:
            if engine is not None:
                try:
                    engine.dispose()
                except Exception:
                    logger.debug("Failed to dispose an unavailable MariaDB engine.", exc_info=True)
            self.engine = None
            self.session_factory = None
            self.connected = False
            _db_connected = False
            logger.warning("MariaDB unavailable; in-memory history fallback is active.", exc_info=True)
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
            "mode": "mariadb-sqlalchemy" if self.connected else "in-memory-fallback",
            "hostConfigured": bool(os.getenv("DB_HOST", "").strip()),
        }


db_session_manager = DatabaseSessionManager()
db_manager = db_session_manager


def is_database_connected() -> bool:
    return _db_connected
