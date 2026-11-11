"""
SQLAlchemy 2.x 10대 핵심 논리 테이블 모델 정의 (시스템 아키텍처 표준 규격)
- 테이블 목록:
  1. conversations        : 대화 세션 (ID, 제목, 생성일 등)
  2. messages             : 대화 메시지 (세션ID, 역할, 내용, 순서)
  3. conversation_context : 대화 문맥 (관심 테마, 기업, 비교 대상)
  4. companies            : 기업 기본 정보 (종목코드, 기업명, 섹터)
  5. financial_facts      : 재무/지표 데이터 (기업ID, 지표, 값, 기간)
  6. news_events          : 뉴스/이슈 정보 (기업ID, 제목, 날짜, 원문URL)
  7. sources              : 출처 정보 (자료 유형, 문서ID, URL, 기준일)
  8. analysis_results     : 분석 결과 (세션ID, 유형, 요약, 근거ID)
  9. evidence_links       : 분석과 근거의 연결 (결과ID, 수치ID, 출처ID)
  10. canvas_views        : 캔버스 설정 (기업, 지표, 기간, 표시 옵션)
"""

from __future__ import annotations
from datetime import datetime
from typing import Any, Dict, List, Optional

try:
    from sqlalchemy import String, Text, Integer, Boolean, DateTime, JSON, Index
    from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

    SQLALCHEMY_AVAILABLE = True

    class Base(DeclarativeBase):
        pass

    class ConversationModel(Base):
        __tablename__ = "conversations"
        id: Mapped[str] = mapped_column(String(64), primary_key=True)
        session_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True, default="default-session")
        title: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
        created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
        updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    class MessageModel(Base):
        __tablename__ = "messages"
        id: Mapped[str] = mapped_column(String(64), primary_key=True)
        conversation_id: Mapped[str] = mapped_column(String(64), nullable=False)
        role: Mapped[str] = mapped_column(String(20), nullable=False)
        headline: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
        content: Mapped[str] = mapped_column(Text, nullable=False)
        result_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
        sequence_no: Mapped[int] = mapped_column(Integer, default=0)
        created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
        __table_args__ = (Index("idx_messages_conv", "conversation_id"),)

    class MessagePresentationModel(Base):
        """UI-only message fields needed to replay rich assistant cards."""
        __tablename__ = "message_presentations"
        message_id: Mapped[str] = mapped_column(String(64), primary_key=True)
        payload: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)

    class ConversationContextModel(Base):
        __tablename__ = "conversation_context"
        conversation_id: Mapped[str] = mapped_column(String(64), primary_key=True)
        current_theme_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
        current_company_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
        compare_company_ids: Mapped[Optional[Any]] = mapped_column(JSON, nullable=True)
        updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    class CompanyModel(Base):
        __tablename__ = "companies"
        id: Mapped[str] = mapped_column(String(64), primary_key=True)
        ticker: Mapped[str] = mapped_column(String(20), nullable=False)
        name: Mapped[str] = mapped_column(String(100), nullable=False)
        market: Mapped[str] = mapped_column(String(20), default="KOSPI")
        sector: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
        description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
        business_summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
        key_highlights: Mapped[Optional[List[str]]] = mapped_column(JSON, nullable=True)
        valuation: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)

    class FinancialFactModel(Base):
        __tablename__ = "financial_facts"
        id: Mapped[str] = mapped_column(String(64), primary_key=True)
        company_id: Mapped[str] = mapped_column(String(64), nullable=False)
        company_name: Mapped[str] = mapped_column(String(100), nullable=False)
        metric: Mapped[str] = mapped_column(String(50), nullable=False)
        value: Mapped[str] = mapped_column(String(100), nullable=False)
        formatted_value: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
        unit: Mapped[str] = mapped_column(String(50), nullable=False)
        period: Mapped[str] = mapped_column(String(50), nullable=False)
        period_type: Mapped[str] = mapped_column(String(20), default="annual")
        basis: Mapped[str] = mapped_column(String(20), default="CFS")
        kind: Mapped[str] = mapped_column(String(20), default="actual")
        source_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
        source_as_of: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
        fetched_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    class NewsEventModel(Base):
        __tablename__ = "news_events"
        id: Mapped[str] = mapped_column(String(64), primary_key=True)
        company_id: Mapped[str] = mapped_column(String(64), nullable=False)
        title: Mapped[str] = mapped_column(String(255), nullable=False)
        snippet: Mapped[str] = mapped_column(Text, nullable=False)
        article_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
        source: Mapped[str] = mapped_column(String(100), nullable=False)
        published_at: Mapped[str] = mapped_column(String(50), nullable=False)
        impact_summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    class SourceModel(Base):
        __tablename__ = "sources"
        id: Mapped[str] = mapped_column(String(64), primary_key=True)
        document_title: Mapped[str] = mapped_column(String(255), nullable=False)
        company_name: Mapped[str] = mapped_column(String(100), nullable=False)
        category: Mapped[str] = mapped_column(String(50), nullable=False)
        reporting_period: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
        accounting_standard: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
        source_as_of: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
        cited_facts: Mapped[Optional[List[Dict[str, str]]]] = mapped_column(JSON, nullable=True)
        calculation_formula: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
        calculation_description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
        original_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
        is_mock: Mapped[bool] = mapped_column(Boolean, default=False)

    class AnalysisResultModel(Base):
        __tablename__ = "analysis_results"
        id: Mapped[str] = mapped_column(String(64), primary_key=True)
        conversation_id: Mapped[str] = mapped_column(String(64), nullable=False)
        target_theme_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
        target_company_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
        company_name: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
        ticker: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
        mode: Mapped[str] = mapped_column(String(20), default="mock")
        summary_headline: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
        raw_payload: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)
        created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    class EvidenceLinkModel(Base):
        __tablename__ = "evidence_links"
        id: Mapped[str] = mapped_column(String(64), primary_key=True)
        result_id: Mapped[str] = mapped_column(String(64), nullable=False)
        fact_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
        source_id: Mapped[str] = mapped_column(String(64), nullable=False)
        formula: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    class CanvasViewModel(Base):
        __tablename__ = "canvas_views"
        result_id: Mapped[str] = mapped_column(String(64), primary_key=True)
        active_tab: Mapped[str] = mapped_column(String(20), default="financials")
        period_filter: Mapped[str] = mapped_column(String(20), default="1y")
        chart_options: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)

except ImportError:
    SQLALCHEMY_AVAILABLE = False
    Base = object  # type: ignore
