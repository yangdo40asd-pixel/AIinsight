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
  currentThemeId: varchar('current_theme_id', { length: 64 }),
  currentCompanyId: varchar('current_company_id', { length: 64 }),
  title: varchar('title', { length: 255 }),
  createdAt: datetime('created_at').notNull().$defaultFn(() => new Date()),
  updatedAt: datetime('updated_at').notNull().$defaultFn(() => new Date()),
});

// 2. 대화 메시지 테이블 (chat_messages)
export const chatMessages = mysqlTable(
  'chat_messages',
  {
    id: varchar('id', { length: 64 }).primaryKey(), // msg_... or usr_...
    conversationId: varchar('conversation_id', { length: 64 }).notNull(),
    role: varchar('role', { length: 20 }).notNull(), // 'user' | 'assistant'
    headline: text('headline'), // 핵심 1문장 결론
    content: text('content').notNull(), // 본문 텍스트 (마크다운/불릿)
    resultId: varchar('result_id', { length: 64 }), // 연계된 분석 결과 ID
    createdAt: datetime('created_at').notNull().$defaultFn(() => new Date()),
  },
  (table) => [
    index('idx_chat_messages_conv').on(table.conversationId),
  ]
);

// 3. 분석 결과 스냅샷 테이블 (analysis_results)
export const analysisResults = mysqlTable(
  'analysis_results',
  {
    id: varchar('id', { length: 64 }).primaryKey(), // res_...
    conversationId: varchar('conversation_id', { length: 64 }).notNull(),
    targetThemeId: varchar('target_theme_id', { length: 64 }),
    targetCompanyId: varchar('target_company_id', { length: 64 }),
    companyName: varchar('company_name', { length: 100 }),
    ticker: varchar('ticker', { length: 20 }),
    mode: varchar('mode', { length: 20 }).notNull().default('mock'), // 'live' | 'mock'
    summaryHeadline: text('summary_headline'),
    keyMetrics: json('key_metrics'), // { revenue, operatingIncome, costRatio, ... }
    observationPoints: json('observation_points'), // ['...', '...']
    chartPoints: json('chart_points'), // [{ date, close, volume }]
    basicQuote: json('basic_quote'), // { closePrice, fluctuationsRatio, ... }
    comparison: json('comparison'), // { metricRows, growthVerdict, ... }
    sectionStatus: json('section_status'), // { financials, news, sources, ... }
    createdAt: datetime('created_at').notNull().$defaultFn(() => new Date()),
  },
  (table) => [
    index('idx_analysis_results_conv').on(table.conversationId),
    index('idx_analysis_results_comp').on(table.targetCompanyId),
  ]
);

// 4. 출처 정보 테이블 (source_details)
export const sourceDetails = mysqlTable(
  'source_details',
  {
    id: varchar('id', { length: 64 }).primaryKey(), // src_...
    companyId: varchar('company_id', { length: 64 }),
    companyName: varchar('company_name', { length: 100 }),
    documentTitle: varchar('document_title', { length: 255 }).notNull(),
    category: varchar('category', { length: 50 }).notNull(), // '정기보고서' | '수시공시' | '기사' | '시장정보'
    reportingPeriod: varchar('reporting_period', { length: 50 }),
    accountingStandard: varchar('accounting_standard', { length: 50 }),
    sourceAsOf: varchar('source_as_of', { length: 50 }),
    queryTime: varchar('query_time', { length: 50 }),
    citedFacts: json('cited_facts'), // [{ label: string, value: string }]
    calculationFormula: text('calculation_formula'),
    calculationDescription: text('calculation_description'),
    originalUrl: text('original_url'),
    sourceUrl: text('source_url'),
    documentDate: varchar('document_date', { length: 50 }),
    quoteText: text('quote_text'),
    isMock: boolean('is_mock').notNull().default(false),
    createdAt: datetime('created_at').notNull().$defaultFn(() => new Date()),
  },
  (table) => [
    index('idx_source_details_comp').on(table.companyId),
  ]
);

// 5. 분석 결과 - 출처 매핑 테이블 (analysis_result_sources)
export const analysisResultSources = mysqlTable(
  'analysis_result_sources',
  {
    id: varchar('id', { length: 64 }).primaryKey(),
    resultId: varchar('result_id', { length: 64 }).notNull(),
    sourceId: varchar('source_id', { length: 64 }).notNull(),
    label: varchar('label', { length: 255 }).notNull(),
    url: text('url'),
    sourceAsOf: varchar('source_as_of', { length: 50 }),
  },
  (table) => [
    index('idx_ars_result').on(table.resultId),
    index('idx_ars_source').on(table.sourceId),
  ]
);

// 6. 테마 마스터 테이블 (themes)
export const themes = mysqlTable('themes', {
  id: varchar('id', { length: 64 }).primaryKey(), // e.g., 'semiconductor'
  name: varchar('name', { length: 100 }).notNull(),
  headline: varchar('headline', { length: 255 }).notNull(),
  subhead: text('subhead'),
  description: text('description'),
  whyRelevant: text('why_relevant'),
  createdAt: datetime('created_at').notNull().$defaultFn(() => new Date()),
});

// 7. 기업 마스터 테이블 (companies)
export const companies = mysqlTable(
  'companies',
  {
    id: varchar('id', { length: 64 }).primaryKey(), // e.g., 'hanbit-semi'
    name: varchar('name', { length: 100 }).notNull(),
    ticker: varchar('ticker', { length: 20 }).notNull(),
    market: varchar('market', { length: 20 }).notNull().default('KOSPI'), // 'KOSPI' | 'KOSDAQ'
    roleTag: varchar('role_tag', { length: 50 }),
    description: text('description'),
    businessSummary: text('business_summary'),
    keyHighlights: json('key_highlights'), // string[]
    valuation: json('valuation'), // { price, per, pbr, roe }
    createdAt: datetime('created_at').notNull().$defaultFn(() => new Date()),
  },
  (table) => [
    index('idx_companies_ticker').on(table.ticker),
  ]
);

// 8. 테마 - 기업 매핑 테이블 (theme_companies)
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

// 9. 재무 지표 팩트 테이블 (financial_facts)
export const financialFacts = mysqlTable(
  'financial_facts',
  {
    id: varchar('id', { length: 64 }).primaryKey(), // fact_...
    companyId: varchar('company_id', { length: 64 }).notNull(),
    companyName: varchar('company_name', { length: 100 }).notNull(),
    metric: varchar('metric', { length: 50 }).notNull(), // 'revenue' | 'operatingIncome' | 'roe' ...
    value: varchar('value', { length: 100 }).notNull(),
    formattedValue: varchar('formatted_value', { length: 100 }),
    unit: varchar('unit', { length: 50 }).notNull(),
    period: varchar('period', { length: 50 }).notNull(), // '2024년', '2025.2Q'
    periodType: varchar('period_type', { length: 20 }).default('annual'), // 'annual' | 'quarter'
    basis: varchar('basis', { length: 20 }).default('CFS'), // 'CFS' | 'OFS'
    kind: varchar('kind', { length: 20 }).notNull().default('actual'), // 'actual' | 'consensus'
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

// 10. 뉴스 기사 테이블 (news_articles)
export const newsArticles = mysqlTable(
  'news_articles',
  {
    id: varchar('id', { length: 64 }).primaryKey(), // news_...
    title: varchar('title', { length: 255 }).notNull(),
    snippet: text('snippet').notNull(),
    articleUrl: text('article_url'),
    source: varchar('source', { length: 100 }).notNull(),
    scope: varchar('scope', { length: 50 }).default('title_snippet'),
    impactSummary: text('impact_summary'),
    publishedAt: varchar('published_at', { length: 50 }),
    createdAt: datetime('created_at').notNull().$defaultFn(() => new Date()),
  }
);

// 11. 뉴스 - 기업 연결 테이블 (company_news)
export const companyNews = mysqlTable(
  'company_news',
  {
    id: varchar('id', { length: 64 }).primaryKey(),
    companyId: varchar('company_id', { length: 64 }).notNull(),
    newsId: varchar('news_id', { length: 64 }).notNull(),
  },
  (table) => [
    index('idx_cn_comp').on(table.companyId),
    index('idx_cn_news').on(table.newsId),
  ]
);
