export type DataMode = 'mock' | 'live';

export interface FinancialFact {
  id: string;
  companyId: string;
  companyName: string;
  metric: 'revenue' | 'operatingIncome' | 'netIncome' | 'per' | 'pbr' | 'roe' | 'price' | 'operatingMargin' | 'costOfSalesRatio' | 'debtRatio' | 'eps' | 'bps' | string;
  value: string;
  formattedValue?: string;
  unit: 'KRW' | 'KRW_100M' | 'KRW_1T' | 'USD' | 'multiple' | 'percent' | string;
  period: string; // e.g., '2023년', '2024년', '2025.2Q'
  periodType?: 'annual' | 'quarter';
  basis?: 'CFS' | 'OFS' | 'not_applicable';
  kind: 'actual' | 'preliminary' | 'guidance' | 'consensus';
  sourceId: string;
  sourceAsOf: string;
  fetchedAt: string;
}

export interface NewsEvidence {
  id: string;
  companyIds: string[];
  eventId?: string;
  title: string;
  snippet: string;
  articleUrl?: string;
  publishedAt: string;
  source: string;
  scope: 'title_snippet' | 'full_article';
  impactSummary?: string;
}

export interface SourceDetail {
  id: string;
  documentTitle: string;
  companyName: string;
  category: string; // '정기보고서' | '수시공시' | '기사' | '시장정보'
  reportingPeriod: string; // '2025년 연간'
  accountingStandard: string; // '연결' | '별도'
  sourceAsOf: string; // '2025년 12월 말'
  queryTime: string; // '예시'
  citedFacts: Array<{ label: string; value: string }>;
  calculationFormula?: string; // '(180 - 100) ÷ 100 × 100 = 80%'
  calculationDescription?: string;
  originalUrl?: string;
  sourceUrl?: string;
  documentDate?: string;
  quoteText?: string;
  isMock: boolean;
}

export interface ThemeRoleCompany {
  id: string;
  name: string;
  ticker?: string;
  roleTag: string; // '메모리 제조' | '제조 장비' | '패키징 부품' | '협동로봇' | '정밀 부품'
  whatBusiness: string; // 어떤 사업인가요?
  themeConnection: string; // 테마와의 연결
  evidenceCount: number; // 사업 근거 N개
}

export interface Theme {
  id: string;
  name: string;
  headline: string; // e.g. "반도체, 기업마다 맡는 역할이 다릅니다."
  subhead: string; // e.g. "칩을 만드는 기업부터 생산 장비를 공급하는 기업까지 살펴볼 수 있습니다."
  description: string;
  whyRelevant: string;
  roleCompanies: ThemeRoleCompany[];
  featuredCompanyIds: string[];
}

export interface Company {
  id: string;
  name: string;
  ticker: string;
  market: 'KOSPI' | 'KOSDAQ';
  roleTag?: string;
  description: string;
  themeIds: string[];
  businessSummary: string;
  keyHighlights: string[];
  valuation?: {
    price: string;
    per: string;
    pbr: string;
    roe: string;
  };
}

export interface ComparisonSummary {
  metricRows: Array<{
    label: string;
    company1Value: string;
    company2Value: string;
    isHighlight?: boolean;
  }>;
  growthVerdict: string; // e.g. "한빛반도체는 매출과 영업이익 증가율이 더 높았습니다."
  scaleVerdict: string; // e.g. "새롬메모리의 매출 규모가 더 크지만, 영업이익률은 한빛반도체가 높았습니다."
  disclaimer?: string; // "실적 차이와 투자 매력은 구분해 살펴봅니다."
  company1: { id: string; name: string };
  company2: { id: string; name: string };
}

export interface AnalysisResult {
  resultId: string;
  conversationId: string;
  subject: {
    themeId?: string;
    companyId?: string;
    companyName?: string;
    ticker?: string;
    comparisonCompanyIds?: string[];
  };
  createdAt: string;
  mode: DataMode;
  facts: FinancialFact[];
  news: NewsEvidence[];
  sources: Array<{ id: string; label: string; url?: string; sourceAsOf?: string }>;
  sourceDetails?: SourceDetail[];
  themeCompanies?: ThemeRoleCompany[];
  comparison?: ComparisonSummary;
  sectionStatus: Record<string, 'ok' | 'missing' | 'error' | 'not_requested'>;
  summaryHeadline?: string;
  keyMetrics?: {
    revenue?: { value: string; changeText: string };
    operatingIncome?: { value: string; changeText: string };
    costRatio?: { before: string; after: string };
    operatingMargin?: { before: string; after: string };
  };
  observationPoints?: string[]; // "함께 볼 점"
  chartPoints?: Array<{ date: string; close: number; volume: number }>;
  basicQuote?: {
    closePrice: string;
    fluctuationsRatio: string;
    localTradedAt: string;
    stockExchangeName: string;
    pcUrl?: string;
  };
}

export type QueryIntent =
  | 'theme_discovery'
  | 'company_overview'
  | 'company_assessment'
  | 'financial_lookup'
  | 'comparison'
  | 'news'
  | 'why'
  | 'outlook'
  | 'concept'
  | 'summary'
  | 'simplify'
  | 'other';

export interface AnswerPayload {
  conversationId: string;
  messageId: string;
  resultId: string | null;
  subject: {
    themeId?: string;
    companyId?: string;
    companyName?: string;
    ticker?: string;
    comparisonCompanyIds?: string[];
  };
  intent: QueryIntent;
  headline?: string;
  answerMarkdown: string;
  evidenceRefs: string[];
  suggestions: Array<{ label: string; question: string }>;
  canvas: {
    available: boolean;
    openByDefault: boolean;
    activeTab?: 'stock' | 'financials' | 'news';
    resultId?: string;
  };
  dataMode: DataMode;
  sourceAsOf?: string;
  status: 'complete' | 'partial' | 'unavailable';
  analysisResult?: AnalysisResult;
}

export interface ConversationMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  headline?: string;
  resultId?: string | null;
  timestamp: string;
  suggestions?: Array<{ label: string; question: string }>;
  subject?: {
    themeId?: string;
    companyId?: string;
    companyName?: string;
  };
  status?: 'complete' | 'partial' | 'unavailable';
  dataMode?: DataMode;
  sourceAsOf?: string;
  evidenceRefs?: string[];
  intent?: QueryIntent;
  analysisResult?: AnalysisResult;
  canvas?: AnswerPayload['canvas'];
}

export interface ConversationState {
  conversationId: string;
  currentThemeId: string | null;
  currentCompanyId: string | null;
  compareCompanyIds: string[];
  lastFocus: 'theme' | 'company' | 'financials' | 'news' | 'valuation' | 'outlook' | null;
  lastReferencedPeriod: string | null;
  messages: ConversationMessage[];
  activeCanvasResultId: string | null;
}

export interface HealthResponse {
  status: string;
  dataMode: DataMode;
  groqConfigured: boolean;
  groqModel: string;
  liveProviders: {
    dart: boolean;
    naver: boolean;
    quote: boolean;
  };
}
