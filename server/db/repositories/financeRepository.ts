import { eq } from 'drizzle-orm';
import { getDb, isDatabaseConnected } from '../connection.js';
import {
  themes,
  companies,
  themeCompanies,
  financialFacts,
  newsArticles,
  companyNews,
  sourceDetails,
} from '../schema.js';
import {
  Theme,
  Company,
  FinancialFact,
  NewsEvidence,
  SourceDetail,
  ThemeRoleCompany,
} from '../../../src/types/index.js';
import { THEMES, COMPANIES } from '../../adapters/themeCatalog.js';
import { COMPANY_FINANCIALS } from '../../adapters/mockFinancials.js';
import { COMPANY_NEWS } from '../../adapters/mockNews.js';
import { DETAILED_SOURCES } from '../../adapters/mockSources.js';

export const financeRepository = {
  // 1. 테마 목록 조회
  async getThemes(): Promise<Theme[]> {
    const db = getDb();
    if (db && isDatabaseConnected()) {
      try {
        const themeRows = await db.select().from(themes);
        if (themeRows.length > 0) {
          const result: Theme[] = [];
          for (const t of themeRows) {
            const roleRows = await db
              .select({
                id: companies.id,
                name: companies.name,
                ticker: companies.ticker,
                roleTag: themeCompanies.roleTag,
                whatBusiness: themeCompanies.whatBusiness,
                themeConnection: themeCompanies.themeConnection,
                evidenceCount: themeCompanies.evidenceCount,
                isFeatured: themeCompanies.isFeatured,
              })
              .from(themeCompanies)
              .innerJoin(companies, eq(themeCompanies.companyId, companies.id))
              .where(eq(themeCompanies.themeId, t.id));

            const roleCompanies: ThemeRoleCompany[] = roleRows.map((r) => ({
              id: r.id,
              name: r.name,
              ticker: r.ticker || undefined,
              roleTag: r.roleTag,
              whatBusiness: r.whatBusiness || '',
              themeConnection: r.themeConnection || '',
              evidenceCount: r.evidenceCount,
            }));

            result.push({
              id: t.id,
              name: t.name,
              headline: t.headline,
              subhead: t.subhead || '',
              description: t.description || '',
              whyRelevant: t.whyRelevant || '',
              roleCompanies,
              featuredCompanyIds: roleRows.filter((r) => r.isFeatured).map((r) => r.id),
            });
          }
          return result;
        }
      } catch (err) {
        console.error('[DB] Failed to get themes from DB, falling back:', err);
      }
    }
    return THEMES;
  },

  // 2. 기업 목록/상세 조회
  async getCompanies(): Promise<Record<string, Company>> {
    const db = getDb();
    if (db && isDatabaseConnected()) {
      try {
        const compRows = await db.select().from(companies);
        if (compRows.length > 0) {
          const compMap: Record<string, Company> = {};
          for (const c of compRows) {
            const themeMappings = await db
              .select({ themeId: themeCompanies.themeId })
              .from(themeCompanies)
              .where(eq(themeCompanies.companyId, c.id));

            compMap[c.id] = {
              id: c.id,
              name: c.name,
              ticker: c.ticker,
              market: c.market as 'KOSPI' | 'KOSDAQ',
              roleTag: c.roleTag || undefined,
              description: c.description || '',
              businessSummary: c.businessSummary || '',
              themeIds: themeMappings.map((tm) => tm.themeId),
              keyHighlights: (c.keyHighlights as string[]) || [],
              valuation: (c.valuation as Company['valuation']) || undefined,
            };
          }
          return compMap;
        }
      } catch (err) {
        console.error('[DB] Failed to get companies from DB, falling back:', err);
      }
    }
    return COMPANIES;
  },

  // 3. 특정 기업의 재무 팩트 조회
  async getFinancialFacts(companyId: string): Promise<FinancialFact[]> {
    const db = getDb();
    if (db && isDatabaseConnected()) {
      try {
        const factRows = await db
          .select()
          .from(financialFacts)
          .where(eq(financialFacts.companyId, companyId));

        if (factRows.length > 0) {
          return factRows.map((f) => ({
            id: f.id,
            companyId: f.companyId,
            companyName: f.companyName,
            metric: f.metric,
            value: f.value,
            formattedValue: f.formattedValue || undefined,
            unit: f.unit,
            period: f.period,
            periodType: (f.periodType as 'annual' | 'quarter') || 'annual',
            basis: (f.basis as 'CFS' | 'OFS') || 'CFS',
            kind: (f.kind as 'actual' | 'preliminary' | 'guidance' | 'consensus') || 'actual',
            sourceId: f.sourceId || '',
            sourceAsOf: f.sourceAsOf || '',
            fetchedAt: f.fetchedAt.toISOString(),
          }));
        }
      } catch (err) {
        console.error('[DB] Failed to get financial facts from DB, falling back:', err);
      }
    }
    return COMPANY_FINANCIALS[companyId] || [];
  },

  // 4. 재무 팩트 벌크 저장
  async saveFinancialFacts(facts: FinancialFact[]): Promise<void> {
    const db = getDb();
    if (!db || !isDatabaseConnected() || facts.length === 0) return;

    try {
      for (const f of facts) {
        await db
          .insert(financialFacts)
          .values({
            id: f.id,
            companyId: f.companyId,
            companyName: f.companyName,
            metric: f.metric,
            value: String(f.value),
            formattedValue: f.formattedValue || null,
            unit: f.unit,
            period: f.period,
            periodType: f.periodType || 'annual',
            basis: f.basis || 'CFS',
            kind: f.kind || 'actual',
            sourceId: f.sourceId || null,
            sourceAsOf: f.sourceAsOf || null,
            fetchedAt: new Date(f.fetchedAt || Date.now()),
          })
          .onDuplicateKeyUpdate({
            set: {
              value: String(f.value),
              formattedValue: f.formattedValue || null,
              sourceAsOf: f.sourceAsOf || null,
              fetchedAt: new Date(),
            },
          });
      }
    } catch (err) {
      console.error('[DB] Failed to save financial facts:', err);
    }
  },

  // 5. 기업 관련 뉴스 조회
  async getNews(companyId: string): Promise<NewsEvidence[]> {
    const db = getDb();
    if (db && isDatabaseConnected()) {
      try {
        const newsRows = await db
          .select({
            id: newsArticles.id,
            title: newsArticles.title,
            snippet: newsArticles.snippet,
            articleUrl: newsArticles.articleUrl,
            source: newsArticles.source,
            scope: newsArticles.scope,
            impactSummary: newsArticles.impactSummary,
            publishedAt: newsArticles.publishedAt,
          })
          .from(companyNews)
          .innerJoin(newsArticles, eq(companyNews.newsId, newsArticles.id))
          .where(eq(companyNews.companyId, companyId));

        if (newsRows.length > 0) {
          return newsRows.map((n) => ({
            id: n.id,
            companyIds: [companyId],
            title: n.title,
            snippet: n.snippet,
            articleUrl: n.articleUrl || undefined,
            source: n.source,
            scope: (n.scope as 'title_snippet' | 'full_article') || 'title_snippet',
            impactSummary: n.impactSummary || undefined,
            publishedAt: n.publishedAt || new Date().toISOString().slice(0, 10),
          }));
        }
      } catch (err) {
        console.error('[DB] Failed to get news from DB, falling back:', err);
      }
    }
    return COMPANY_NEWS[companyId] || [];
  },

  // 6. 출처 상세 조회
  async getSourceDetails(sourceId: string): Promise<SourceDetail | undefined> {
    const db = getDb();
    if (db && isDatabaseConnected()) {
      try {
        const rows = await db
          .select()
          .from(sourceDetails)
          .where(eq(sourceDetails.id, sourceId))
          .limit(1);

        if (rows.length > 0) {
          const s = rows[0];
          return {
            id: s.id,
            documentTitle: s.documentTitle,
            companyName: s.companyName || '',
            category: s.category,
            reportingPeriod: s.reportingPeriod || '',
            accountingStandard: s.accountingStandard || '',
            sourceAsOf: s.sourceAsOf || '',
            queryTime: s.queryTime || '',
            citedFacts: (s.citedFacts as Array<{ label: string; value: string }>) || [],
            calculationFormula: s.calculationFormula || undefined,
            calculationDescription: s.calculationDescription || undefined,
            originalUrl: s.originalUrl || undefined,
            sourceUrl: s.sourceUrl || undefined,
            documentDate: s.documentDate || undefined,
            quoteText: s.quoteText || undefined,
            isMock: s.isMock,
          };
        }
      } catch (err) {
        console.error('[DB] Failed to get source details from DB, falling back:', err);
      }
    }
    return DETAILED_SOURCES[sourceId];
  },
};
