"""
데이터베이스 인터페이스 계층 (MariaDB 우선, 로컬 SQLite 영구 폴백, 최종 인메모리 폴백)
- 물리적 MariaDB 구축 및 관리는 외부 파트(dbsrl 브랜치) 담당이므로,
  본 계층은 SQLAlchemy 2.x 논리 모델 규격과 추상 Repository 인터페이스를 제공하며
  MariaDB가 연결되지 않으면 로컬 SQLite를 사용하고, 그마저 실패하면 인메모리 폴백을 사용합니다.
"""

from .session import db_session_manager, is_database_connected
from .repositories import (
    conversation_repo,
    analysis_result_repo,
    finance_repo,
)

__all__ = [
    "db_session_manager",
    "is_database_connected",
    "conversation_repo",
    "analysis_result_repo",
    "finance_repo",
]
