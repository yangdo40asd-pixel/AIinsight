import dotenv from 'dotenv';
dotenv.config();

import { initDatabaseConnection, getDb, closeDatabaseConnection } from './connection.js';
import {
  themes,
  companies,
  themeCompanies,
  financialFacts,
  newsArticles,
  companyNews,
  sourceDetails,
} from './schema.js';
import { THEMES, COMPANIES } from '../adapters/themeCatalog.js';
import { COMPANY_FINANCIALS } from '../adapters/mockFinancials.js';
import { COMPANY_NEWS } from '../adapters/mockNews.js';
import { DETAILED_SOURCES } from '../adapters/mockSources.js';

async function seed() {
  console.log('[Seed] Initializing MariaDB connection...');
  const connected = await initDatabaseConnection();
  if (!connected) {
    console.error('[Seed] Database connection failed. Please check your DB settings in .env');
    process.exit(1);
  }

  const db = getDb();
  if (!db) {
    console.error('[Seed] Database instance is null.');
    process.exit(1);
  }

  console.log('[Seed] Seeding database with initial financial data...');

  try {
    // 1. Seed Themes
    console.log(`[Seed] Inserting ${THEMES.length} themes...`);
    for (const t of THEMES) {
      await db
        .insert(themes)
        .values({
          id: t.id,
          name: t.name,
          headline: t.headline,
          subhead: t.subhead,
          description: t.description,
          whyRelevant: t.whyRelevant,
        })
        .onDuplicateKeyUpdate({
          set: {
            name: t.name,
            headline: t.headline,
            subhead: t.subhead,
            description: t.description,
            whyRelevant: t.whyRelevant,
          },
        });

      // Seed theme_companies mapping
      for (const rc of t.roleCompanies) {
        const mappingId = `${t.id}_${rc.id}`;
        await db
          .insert(themeCompanies)
          .values({
            id: mappingId,
            themeId: t.id,
            companyId: rc.id,
            roleTag: rc.roleTag,
            whatBusiness: rc.whatBusiness,
            themeConnection: rc.themeConnection,
            evidenceCount: rc.evidenceCount,
            isFeatured: t.featuredCompanyIds.includes(rc.id),
          })
          .onDuplicateKeyUpdate({
            set: {
              roleTag: rc.roleTag,
              whatBusiness: rc.whatBusiness,
              themeConnection: rc.themeConnection,
              evidenceCount: rc.evidenceCount,
              isFeatured: t.featuredCompanyIds.includes(rc.id),
            },
          });
      }
    }

    // 2. Seed Companies
    const companyList = Object.values(COMPANIES);
    console.log(`[Seed] Inserting ${companyList.length} companies...`);
    for (const c of companyList) {
      await db
        .insert(companies)
        .values({
          id: c.id,
          name: c.name,
          ticker: c.ticker,
          market: c.market,
          roleTag: c.roleTag || null,
          description: c.description,
          businessSummary: c.businessSummary,
          keyHighlights: c.keyHighlights,
          valuation: c.valuation || null,
        })
        .onDuplicateKeyUpdate({
          set: {
            name: c.name,
            ticker: c.ticker,
            market: c.market,
            roleTag: c.roleTag || null,
            description: c.description,
            businessSummary: c.businessSummary,
            keyHighlights: c.keyHighlights,
            valuation: c.valuation || null,
          },
        });
    }

    // 3. Seed Financial Facts
    const allFinancialFacts = Object.values(COMPANY_FINANCIALS).flat();
    console.log(`[Seed] Inserting ${allFinancialFacts.length} financial facts...`);
    for (const f of allFinancialFacts) {
      await db
        .insert(financialFacts)
        .values({
          id: f.id,
          companyId: f.companyId,
          companyName: f.companyName,
          metric: f.metric,
          value: f.value,
          formattedValue: f.formattedValue || null,
          unit: f.unit,
          period: f.period,
          periodType: f.periodType || 'annual',
          basis: f.basis || 'CFS',
          kind: f.kind || 'actual',
          sourceId: f.sourceId || null,
          sourceAsOf: f.sourceAsOf || null,
          fetchedAt: new Date(f.fetchedAt),
        })
        .onDuplicateKeyUpdate({
          set: {
            value: f.value,
            formattedValue: f.formattedValue || null,
            sourceAsOf: f.sourceAsOf || null,
          },
        });
    }

    // 4. Seed News Articles & Company News Mapping
    const allNews = Object.values(COMPANY_NEWS).flat();
    console.log(`[Seed] Inserting ${allNews.length} news articles...`);
    for (const n of allNews) {
      await db
        .insert(newsArticles)
        .values({
          id: n.id,
          title: n.title,
          snippet: n.snippet,
          articleUrl: n.articleUrl || null,
          source: n.source,
          scope: n.scope,
          impactSummary: n.impactSummary || null,
          publishedAt: n.publishedAt,
        })
        .onDuplicateKeyUpdate({
          set: {
            title: n.title,
            snippet: n.snippet,
            articleUrl: n.articleUrl || null,
            source: n.source,
          },
        });

      for (const compId of n.companyIds) {
        const cnId = `${compId}_${n.id}`;
        await db
          .insert(companyNews)
          .values({
            id: cnId,
            companyId: compId,
            newsId: n.id,
          })
          .onDuplicateKeyUpdate({
            set: {
              companyId: compId,
              newsId: n.id,
            },
          });
      }
    }

    // 5. Seed Source Details
    const allSources = Object.values(DETAILED_SOURCES);
    console.log(`[Seed] Inserting ${allSources.length} source details...`);
    for (const s of allSources) {
      await db
        .insert(sourceDetails)
        .values({
          id: s.id,
          companyId: null,
          companyName: s.companyName,
          documentTitle: s.documentTitle,
          category: s.category,
          reportingPeriod: s.reportingPeriod,
          accountingStandard: s.accountingStandard,
          sourceAsOf: s.sourceAsOf,
          queryTime: s.queryTime,
          citedFacts: s.citedFacts,
          calculationFormula: s.calculationFormula || null,
          calculationDescription: s.calculationDescription || null,
          originalUrl: s.originalUrl || null,
          sourceUrl: s.sourceUrl || null,
          documentDate: s.documentDate || null,
          quoteText: s.quoteText || null,
          isMock: s.isMock,
        })
        .onDuplicateKeyUpdate({
          set: {
            documentTitle: s.documentTitle,
            citedFacts: s.citedFacts,
            calculationFormula: s.calculationFormula || null,
            calculationDescription: s.calculationDescription || null,
          },
        });
    }

    console.log('✅ [Seed] All financial master data successfully seeded to MariaDB!');
  } catch (err) {
    console.error('❌ [Seed] Error during database seeding:', err);
  } finally {
    await closeDatabaseConnection();
  }
}

seed();
