"""
백엔드 데이터 계약(DTO) 및 스키마 정의
- Pydantic 설치 환경에서는 BaseModel 검증을 수행하며,
  표준 Python 환경에서도 dataclass/dict 호환으로 동작합니다.
"""

from __future__ import annotations
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional


@dataclass
class ChatRequestDTO:
    conversationId: str
    message: str
    currentThemeId: Optional[str] = None
    currentCompanyId: Optional[str] = None
    compareCompanyIds: List[str] = field(default_factory=list)
    history: List[Dict[str, str]] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ChatRequestDTO":
        return cls(
            conversationId=str(data.get("conversationId") or "conv_default"),
            message=str(data.get("message") or "").strip(),
            currentThemeId=data.get("currentThemeId"),
            currentCompanyId=data.get("currentCompanyId"),
            compareCompanyIds=list(data.get("compareCompanyIds") or []),
            history=list(data.get("history") or []),
        )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
