"""
데이터베이스 인터페이스 계층 (MariaDB 11.4 LTS 연동 및 인메모리 폴백)
- 물리적 MariaDB 구축 및 관리는 외부 파트(dbsrl 브랜치) 담당이므로,
  본 계층은 SQLAlchemy 2.x 논리 모델 규격과 추상 Repository 인터페이스를 제공하며
  DB 미연결 시에도 100% 동작하는 인메모리(In-Memory) 폴백 저장소를 기본 탑재합니다.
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
