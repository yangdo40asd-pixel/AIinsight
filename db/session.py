"""
MariaDB 세션 매니저 (연결 설정 및 인메모리 폴백 제어)
"""

from __future__ import annotations
import os
from typing import Any, Dict

_db_connected: bool = False


class DatabaseSessionManager:
    def __init__(self) -> None:
        self.engine = None
        self.session_factory = None
        self.connected = False

    def init_connection(self) -> bool:
        global _db_connected
        db_host = os.getenv("DB_HOST", "").strip()
        if not db_host:
            self.connected = False
            _db_connected = False
            return False

        db_port = int(os.getenv("DB_PORT", "3306"))
        db_user = os.getenv("DB_USER", "root")
        db_password = os.getenv("DB_PASSWORD", "")
        db_name = os.getenv("DB_NAME", "ai_insight")

        try:
            from sqlalchemy import create_engine, text

            url = f"mysql+pymysql://{db_user}:{db_password}@{db_host}:{db_port}/{db_name}?charset=utf8mb4"
            self.engine = create_engine(url, pool_pre_ping=True, pool_recycle=3600)
            with self.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            self.connected = True
            _db_connected = True
            return True
        except Exception:
            self.connected = False
            _db_connected = False
            return False

    def initialize(self) -> bool:
        return self.init_connection()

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
