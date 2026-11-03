import {
  mysqlTable,
  varchar,
  text,
  int,
  boolean,
  datetime,
  json,
  index,
} from 'drizzle-orm/mysql-core';

// 1. 대화 세션 테이블 (conversations)
export const conversations = mysqlTable('conversations', {
  id: varchar('id', { length: 64 }).primaryKey(), // conv_...
  title: varchar('title', { length: 255 }),
  createdAt: datetime('created_at').notNull().$defaultFn(() => new Date()),
  updatedAt: datetime('updated_at').notNull().$defaultFn(() => new Date()),
});

// 2. 대화 메시지 테이블 (messages)
export const messages = mysqlTable(
  'messages',
  {
    id: varchar('id', { length: 64 }).primaryKey(), // msg_... or usr_...
    conversationId: varchar('conversation_id', { length: 64 }).notNull(),
    role: varchar('role', { length: 20 }).notNull(), // 'user' | 'assistant'
    headline: text('headline'), // 1문장 핵심 결론
    content: text('content').notNull(), // 본문 텍스트
    sequenceOrder: int('sequence_order').notNull().default(0), // 발화 순서
    resultId: varchar('result_id', { length: 64 }), // 연계된 분석 결과 ID
    createdAt: datetime('created_at').notNull().$defaultFn(() => new Date()),
  },
  (table) => [
    index('idx_messages_conv').on(table.conversationId),
    index('idx_messages_order').on(table.conversationId, table.sequenceOrder),
  ]
);

// 3. 대화 문맥 테이블 (conversation_context)
export const conversationContext = mysqlTable(
  'conversation_context',
  {
    id: varchar('id', { length: 64 }).primaryKey(), // ctx_...
    conversationId: varchar('conversation_id', { length: 64 }).notNull().unique(),
    interestThemeId: varchar('interest_theme_id', { length: 64 }), // 관심 테마
    interestCompanyId: varchar('interest_company_id', { length: 64 }), // 관심 기업
    comparisonCompanyIds: json('comparison_company_ids'), // string[] (비교 대상 기업 목록)
    lastFocus: varchar('last_focus', { length: 50 }), // 'financials' | 'news' | 'valuation' 등
    updatedAt: datetime('updated_at').notNull().$defaultFn(() => new Date()),
  },
  (table) => [
    index('idx_context_conv').on(table.conversationId),
  ]
);

// 4. 기업 기본 정보 테이블 (companies)
export const companies = mysqlTable(
  'companies',
  {
    id: varchar('id', { length: 64 }).primaryKey(), // hanbit-semi 등
    ticker: varchar('ticker', { length: 20 }).notNull(), // 종목코드 6자리
    corpCode: varchar('corp_code', { length: 8 }), // OpenDART 8자리 고유번호
    name: varchar('name', { length: 100 }).notNull(), // 기업명
    sector: varchar('sector', { length: 100 }), // 섹터/업종
    market: varchar('market', { length: 20 }).notNull().default('KOSPI'),
    roleTag: varchar('role_tag', { length: 50 }),
    description: text('description'),
    businessSummary: text('business_summary'),
    keyHighlights: json('key_highlights'), // string[]
    valuation: json('valuation'), // { price, per, pbr, roe }
    createdAt: datetime('created_at').notNull().$defaultFn(() => new Date()),
  },
  (table) => [
    index('idx_companies_ticker').on(table.ticker),
    index('idx_companies_corp_code').on(table.corpCode),
    index('idx_companies_sector').on(table.sector),
  ]
);

// 5. 재무/지표 데이터 테이블 (financial_facts)
export const financialFacts = mysqlTable(
  'financial_facts',
  {
    id: varchar('id', { length: 64 }).primaryKey(), // fact_...
    companyId: varchar('company_id', { length: 64 }).notNull(),
    companyName: varchar('company_name', { length: 100 }).notNull(),
    metric: varchar('metric', { length: 50 }).notNull(),
    value: varchar('value', { length: 100 }).notNull(),
    formattedValue: varchar('formatted_value', { length: 100 }),
    unit: varchar('unit', { length: 50 }).notNull(),
    period: varchar('period', { length: 50 }).notNull(),
    periodType: varchar('period_type', { length: 20 }).default('annual'),
    basis: varchar('basis', { length: 20 }).default('CFS'),
    kind: varchar('kind', { length: 20 }).notNull().default('actual'),
    sourceId: varchar('source_id', { length: 64 }),
    sourceAsOf: varchar('source_as_of', { length: 50 }),
    fetchedAt: datetime('fetched_at').notNull().$defaultFn(() => new Date()),
  },
  (table) => [
    index('idx_facts_company').on(table.companyId),
    index('idx_facts_metric').on(table.metric),
    index('idx_facts_period').on(table.period),
  ]
);

// 6. 뉴스/이슈 정보 테이블 (news_events)
export const newsEvents = mysqlTable(
  'news_events',
  {
    id: varchar('id', { length: 64 }).primaryKey(), // news_...
    companyId: varchar('company_id', { length: 64 }),
    title: varchar('title', { length: 255 }).notNull(),
    eventDate: varchar('event_date', { length: 50 }),
    snippet: text('snippet').notNull(),
    articleUrl: text('article_url'),
    source: varchar('source', { length: 100 }).notNull(),
    scope: varchar('scope', { length: 50 }).default('title_snippet'),
    impactSummary: text('impact_summary'),
    createdAt: datetime('created_at').notNull().$defaultFn(() => new Date()),
  },
  (table) => [
    index('idx_news_company').on(table.companyId),
  ]
);

// 7. 출처 정보 테이블 (sources)
export const sources = mysqlTable(
  'sources',
  {
    id: varchar('id', { length: 64 }).primaryKey(), // src_...
    materialType: varchar('material_type', { length: 50 }).notNull(), // 정기보고서 | 수시공시 | 기사 | 시장정보
    documentId: varchar('document_id', { length: 100 }), // 문서 식별자
    rceptNo: varchar('rcept_no', { length: 20 }), // OpenDART 14자리 공시 접수번호
    documentTitle: varchar('document_title', { length: 255 }).notNull(),
    companyId: varchar('company_id', { length: 64 }),
    companyName: varchar('company_name', { length: 100 }),
    url: text('url'), // 원문 URL
    baseDate: varchar('base_date', { length: 50 }), // 기준일
    reportingPeriod: varchar('reporting_period', { length: 50 }),
    accountingStandard: varchar('accounting_standard', { length: 50 }),
    citedFacts: json('cited_facts'),
    calculationFormula: text('calculation_formula'),
    calculationDescription: text('calculation_description'),
    quoteText: text('quote_text'),
    isMock: boolean('is_mock').notNull().default(false),
    createdAt: datetime('created_at').notNull().$defaultFn(() => new Date()),
  },
  (table) => [
    index('idx_sources_comp').on(table.companyId),
    index('idx_sources_rcept').on(table.rceptNo),
    index('idx_sources_type').on(table.materialType),
  ]
);

// 8. 분석 결과 테이블 (analysis_results)
export const analysisResults = mysqlTable(
  'analysis_results',
  {
    id: varchar('id', { length: 64 }).primaryKey(), // res_...
    conversationId: varchar('conversation_id', { length: 64 }).notNull(),
    analysisType: varchar('analysis_type', { length: 50 }).notNull().default('company_assessment'),
    summary: text('summary'), // 1문장 직답 및 핵심 요약
    evidenceId: varchar('evidence_id', { length: 64 }), // 대표 근거 ID
    targetThemeId: varchar('target_theme_id', { length: 64 }),
    targetCompanyId: varchar('target_company_id', { length: 64 }),
    companyName: varchar('company_name', { length: 100 }),
    ticker: varchar('ticker', { length: 20 }),
    mode: varchar('mode', { length: 20 }).notNull().default('mock'),
    keyMetrics: json('key_metrics'),
    observationPoints: json('observation_points'),
    chartPoints: json('chart_points'),
    basicQuote: json('basic_quote'),
    comparison: json('comparison'),
    sectionStatus: json('section_status'),
    createdAt: datetime('created_at').notNull().$defaultFn(() => new Date()),
  },
  (table) => [
    index('idx_analysis_results_conv').on(table.conversationId),
    index('idx_analysis_results_comp').on(table.targetCompanyId),
    index('idx_analysis_results_type').on(table.analysisType),
  ]
);

// 9. 분석과 근거의 연결 테이블 (evidence_links)
export const evidenceLinks = mysqlTable(
  'evidence_links',
  {
    id: varchar('id', { length: 64 }).primaryKey(),
    resultId: varchar('result_id', { length: 64 }).notNull(), // 결과ID
    factId: varchar('fact_id', { length: 64 }), // 수치ID
    sourceId: varchar('source_id', { length: 64 }).notNull(), // 출처ID
    label: varchar('label', { length: 255 }).notNull(),
    url: text('url'),
    sourceAsOf: varchar('source_as_of', { length: 50 }),
    createdAt: datetime('created_at').notNull().$defaultFn(() => new Date()),
  },
  (table) => [
    index('idx_evl_result').on(table.resultId),
    index('idx_evl_fact').on(table.factId),
    index('idx_evl_source').on(table.sourceId),
  ]
);

// 10. 캔버스 설정 테이블 (canvas_views)
export const canvasViews = mysqlTable(
  'canvas_views',
  {
    id: varchar('id', { length: 64 }).primaryKey(),
    resultId: varchar('result_id', { length: 64 }).notNull(),
    conversationId: varchar('conversation_id', { length: 64 }).notNull(),
    companyId: varchar('company_id', { length: 64 }),
    activeTab: varchar('active_tab', { length: 50 }).notNull().default('financials'),
    metricsConfig: json('metrics_config'),
    periodRange: varchar('period_range', { length: 50 }).default('recent_4y'),
    displayOptions: json('display_options'),
    createdAt: datetime('created_at').notNull().$defaultFn(() => new Date()),
    updatedAt: datetime('updated_at').notNull().$defaultFn(() => new Date()),
  },
  (table) => [
    index('idx_canvas_result').on(table.resultId),
    index('idx_canvas_conv').on(table.conversationId),
  ]
);

// 11. 테마 마스터 테이블 (themes)
export const themes = mysqlTable('themes', {
  id: varchar('id', { length: 64 }).primaryKey(),
  name: varchar('name', { length: 100 }).notNull(),
  headline: varchar('headline', { length: 255 }).notNull(),
  subhead: text('subhead'),
  description: text('description'),
  whyRelevant: text('why_relevant'),
  createdAt: datetime('created_at').notNull().$defaultFn(() => new Date()),
});

// 12. 테마 - 기업 매핑 테이블 (theme_companies)
export const themeCompanies = mysqlTable(
  'theme_companies',
  {
    id: varchar('id', { length: 64 }).primaryKey(),
    themeId: varchar('theme_id', { length: 64 }).notNull(),
    companyId: varchar('company_id', { length: 64 }).notNull(),
    roleTag: varchar('role_tag', { length: 50 }).notNull(),
    whatBusiness: text('what_business'),
    themeConnection: text('theme_connection'),
    evidenceCount: int('evidence_count').notNull().default(0),
    isFeatured: boolean('is_featured').notNull().default(false),
  },
  (table) => [
    index('idx_tc_theme').on(table.themeId),
    index('idx_tc_company').on(table.companyId),
  ]
);
