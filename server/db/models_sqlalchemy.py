"""
금융 AI 챗봇 (테마주 인사이트) - MariaDB SQLAlchemy 2.x 모델 정의
아키텍처 명세의 10대 핵심 테이블 논리 구조를 1:1로 매핑한 Python 모델입니다.
OpenDART 연동을 위한 corp_code, rcept_no 식별자가 완비되어 있습니다.
FastAPI 및 Alembic과 즉시 연동 가능합니다.
"""

from datetime import datetime
from typing import Optional, List, Any
from sqlalchemy import (
    Column,
    String,
    Text,
    DateTime,
    Integer,
    Boolean,
    JSON,
    Index,
    ForeignKey,
)
from sqlalchemy.orm import declarative_base, relationship

Base = declarative_base()


# 1. 대화 세션 테이블 (conversations)
class Conversation(Base):
    __tablename__ = "conversations"

    id = Column(String(64), primary_key=True, comment="대화 세션 ID (conv_...)")
    title = Column(String(255), nullable=True, comment="대화 세션 제목")
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    # Relationships
    messages = relationship("Message", back_populates="conversation", cascade="all, delete-orphan")
    context = relationship("ConversationContext", back_populates="conversation", uselist=False, cascade="all, delete-orphan")
    results = relationship("AnalysisResult", back_populates="conversation")


# 2. 대화 메시지 테이블 (messages)
class Message(Base):
    __tablename__ = "messages"

    id = Column(String(64), primary_key=True, comment="메시지 ID (msg_... or usr_...)")
    conversation_id = Column(String(64), ForeignKey("conversations.id"), nullable=False, index=True)
    role = Column(String(20), nullable=False, comment="user | assistant")
    headline = Column(Text, nullable=True, comment="1문장 핵심 결론 요약")
    content = Column(Text, nullable=False, comment="메시지 본문 내용")
    sequence_order = Column(Integer, default=0, nullable=False, comment="발화 순서")
    result_id = Column(String(64), nullable=True, comment="연계된 분석 결과 ID")
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    # Relationships
    conversation = relationship("Conversation", back_populates="messages")

    __table_args__ = (
        Index("idx_messages_order", "conversation_id", "sequence_order"),
    )


# 3. 대화 문맥 테이블 (conversation_context)
class ConversationContext(Base):
    __tablename__ = "conversation_context"

    id = Column(String(64), primary_key=True, comment="문맥 ID (ctx_...)")
    conversation_id = Column(String(64), ForeignKey("conversations.id"), nullable=False, unique=True, index=True)
    interest_theme_id = Column(String(64), nullable=True, comment="현재 관심 테마 ID")
    interest_company_id = Column(String(64), nullable=True, comment="현재 관심 기업 ID")
    comparison_company_ids = Column(JSON, nullable=True, comment="비교 대상 기업 ID 목록")
    last_focus = Column(String(50), nullable=True, comment="최근 집중 영역")
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    # Relationships
    conversation = relationship("Conversation", back_populates="context")


# 4. 기업 기본 정보 테이블 (companies)
class Company(Base):
    __tablename__ = "companies"

    id = Column(String(64), primary_key=True, comment="기업 슬러그 (hanbit-semi 등)")
    ticker = Column(String(20), nullable=False, index=True, comment="종목코드 6자리")
    corp_code = Column(String(8), nullable=True, index=True, comment="OpenDART 8자리 고유번호")
    name = Column(String(100), nullable=False, comment="기업명")
    sector = Column(String(100), nullable=True, index=True, comment="섹터/업종")
    market = Column(String(20), default="KOSPI", nullable=False)
    role_tag = Column(String(50), nullable=True)
    description = Column(Text, nullable=True)
    business_summary = Column(Text, nullable=True)
    key_highlights = Column(JSON, nullable=True)
    valuation = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    # Relationships
    facts = relationship("FinancialFact", back_populates="company")
    news_events = relationship("NewsEvent", back_populates="company")
    sources = relationship("Source", back_populates="company")


# 5. 재무/지표 데이터 테이블 (financial_facts)
class FinancialFact(Base):
    __tablename__ = "financial_facts"

    id = Column(String(64), primary_key=True, comment="재무 팩트 ID")
    company_id = Column(String(64), ForeignKey("companies.id"), nullable=False, index=True)
    company_name = Column(String(100), nullable=False)
    metric = Column(String(50), nullable=False, index=True)
    value = Column(String(100), nullable=False)
    formatted_value = Column(String(100), nullable=True)
    unit = Column(String(50), nullable=False)
    period = Column(String(50), nullable=False, index=True)
    period_type = Column(String(20), default="annual")
    basis = Column(String(20), default="CFS")
    kind = Column(String(20), default="actual", nullable=False)
    source_id = Column(String(64), nullable=True)
    source_as_of = Column(String(50), nullable=True)
    fetched_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    # Relationships
    company = relationship("Company", back_populates="facts")


# 6. 뉴스/이슈 정보 테이블 (news_events)
class NewsEvent(Base):
    __tablename__ = "news_events"

    id = Column(String(64), primary_key=True, comment="뉴스 ID")
    company_id = Column(String(64), ForeignKey("companies.id"), nullable=True, index=True)
    title = Column(String(255), nullable=False)
    event_date = Column(String(50), nullable=True, index=True)
    snippet = Column(Text, nullable=False)
    article_url = Column(Text, nullable=True)
    source = Column(String(100), nullable=False)
    scope = Column(String(50), default="title_snippet")
    impact_summary = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    # Relationships
    company = relationship("Company", back_populates="news_events")


# 7. 출처 정보 테이블 (sources)
class Source(Base):
    __tablename__ = "sources"

    id = Column(String(64), primary_key=True, comment="출처 ID")
    material_type = Column(String(50), nullable=False, index=True, comment="자료 유형 (정기보고서|수시공시|기사|시장정보)")
    document_id = Column(String(100), nullable=True, comment="문서 고유 식별자")
    rcept_no = Column(String(20), nullable=True, index=True, comment="OpenDART 14자리 공시 접수번호")
    document_title = Column(String(255), nullable=False)
    company_id = Column(String(64), ForeignKey("companies.id"), nullable=True, index=True)
    company_name = Column(String(100), nullable=True)
    url = Column(Text, nullable=True)
    base_date = Column(String(50), nullable=True)
    reporting_period = Column(String(50), nullable=True)
    accounting_standard = Column(String(50), nullable=True)
    cited_facts = Column(JSON, nullable=True)
    calculation_formula = Column(Text, nullable=True)
    calculation_description = Column(Text, nullable=True)
    quote_text = Column(Text, nullable=True)
    is_mock = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    # Relationships
    company = relationship("Company", back_populates="sources")


# 8. 분석 결과 테이블 (analysis_results)
class AnalysisResult(Base):
    __tablename__ = "analysis_results"

    id = Column(String(64), primary_key=True, comment="분석 결과 ID")
    conversation_id = Column(String(64), ForeignKey("conversations.id"), nullable=False, index=True)
    analysis_type = Column(String(50), default="company_assessment", nullable=False, index=True)
    summary = Column(Text, nullable=True)
    evidence_id = Column(String(64), nullable=True)
    target_theme_id = Column(String(64), nullable=True)
    target_company_id = Column(String(64), nullable=True, index=True)
    company_name = Column(String(100), nullable=True)
    ticker = Column(String(20), nullable=True)
    mode = Column(String(20), default="mock", nullable=False)
    key_metrics = Column(JSON, nullable=True)
    observation_points = Column(JSON, nullable=True)
    chart_points = Column(JSON, nullable=True)
    basic_quote = Column(JSON, nullable=True)
    comparison = Column(JSON, nullable=True)
    section_status = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    # Relationships
    conversation = relationship("Conversation", back_populates="results")
    evidence_links = relationship("EvidenceLink", back_populates="result", cascade="all, delete-orphan")
    canvas_view = relationship("CanvasView", back_populates="result", uselist=False, cascade="all, delete-orphan")


# 9. 분석과 근거의 연결 테이블 (evidence_links)
class EvidenceLink(Base):
    __tablename__ = "evidence_links"

    id = Column(String(64), primary_key=True, comment="매핑 ID")
    result_id = Column(String(64), ForeignKey("analysis_results.id"), nullable=False, index=True)
    fact_id = Column(String(64), ForeignKey("financial_facts.id"), nullable=True, index=True)
    source_id = Column(String(64), ForeignKey("sources.id"), nullable=False, index=True)
    label = Column(String(255), nullable=False)
    url = Column(Text, nullable=True)
    source_as_of = Column(String(50), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    # Relationships
    result = relationship("AnalysisResult", back_populates="evidence_links")


# 10. 캔버스 설정 테이블 (canvas_views)
class CanvasView(Base):
    __tablename__ = "canvas_views"

    id = Column(String(64), primary_key=True, comment="캔버스 설정 ID")
    result_id = Column(String(64), ForeignKey("analysis_results.id"), nullable=False, index=True)
    conversation_id = Column(String(64), ForeignKey("conversations.id"), nullable=False, index=True)
    company_id = Column(String(64), nullable=True)
    active_tab = Column(String(50), default="financials", nullable=False)
    metrics_config = Column(JSON, nullable=True)
    period_range = Column(String(50), default="recent_4y")
    display_options = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    # Relationships
    result = relationship("AnalysisResult", back_populates="canvas_view")
