export type DataMode = 'mock' | 'live';

export interface FinancialFact {
  id: string;
  companyId: string;
  companyName: string;
  metric: 'revenue' | 'operatingIncome' | 'netIncome' | 'per' | 'pbr' | 'roe' | 'price' | 'operatingMargin' | 'costOfSalesRatio' | 'debtRatio' | 'eps' | 'bps' | string;
  value: string;
  formattedValue?: string;
  unit: 'KRW' | 'KRW_100M' | 'KRW_1T' | 'USD' | 'multiple' | 'percent' | string;
  period: string; // e.g., '2023??, '2024??, '2025.2Q'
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
  rceptNo?: string;
  companyName: string;
  category: string; // '?뺢린蹂닿퀬?? | '?섏떆怨듭떆' | '湲곗궗' | '?쒖옣?뺣낫'
  reportingPeriod: string; // '2025???곌컙'
  accountingStandard: string; // '?곌껐' | '蹂꾨룄'
  sourceAsOf: string; // '2025??12??留?
  queryTime: string; // '?덉떆'
  citedFacts: Array<{ label: string; value: string }>;
  calculationFormula?: string; // '(180 - 100) 첨 100 횞 100 = 80%'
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
  roleTag: string; // '硫붾え由??쒖“' | '?쒖“ ?λ퉬' | '?⑦궎吏?遺?? | '?묐룞濡쒕큸' | '?뺣? 遺??
  whatBusiness: string; // ?대뼡 ?ъ뾽?멸???
  themeConnection: string; // ?뚮쭏????곌껐
  evidenceCount: number; // ?ъ뾽 洹쇨굅 N媛?
}

export interface Theme {
  id: string;
  name: string;
  headline: string; // e.g. "諛섎룄泥? 湲곗뾽留덈떎 留〓뒗 ??븷???ㅻ쫭?덈떎."
  subhead: string; // e.g. "移⑹쓣 留뚮뱶??湲곗뾽遺???앹궛 ?λ퉬瑜?怨듦툒?섎뒗 湲곗뾽源뚯? ?댄렣蹂????덉뒿?덈떎."
  description: string;
  whyRelevant: string;
  roleCompanies: ThemeRoleCompany[];
  featuredCompanyIds: string[];
}

export interface Company {
  id: string;
  name: string;
  ticker: string;
  corpCode?: string;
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
  growthVerdict: string; // e.g. "?쒕튆諛섎룄泥대뒗 留ㅼ텧怨??곸뾽?댁씡 利앷??⑥씠 ???믪븯?듬땲??"
  scaleVerdict: string; // e.g. "?덈＼硫붾え由ъ쓽 留ㅼ텧 洹쒕え媛 ???ъ?留? ?곸뾽?댁씡瑜좎? ?쒕튆諛섎룄泥닿? ?믪븯?듬땲??"
  disclaimer?: string; // "?ㅼ쟻 李⑥씠? ?ъ옄 留ㅻ젰? 援щ텇???댄렣遊낅땲??"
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
  observationPoints?: string[]; // "?④퍡 蹂???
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
  databaseConnected?: boolean;
  liveProviders: {
    dart: boolean;
    naver: boolean;
    quote: boolean;
  };
}

