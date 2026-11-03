import dotenv from 'dotenv';
dotenv.config();

import { initDatabaseConnection, getDb, closeDatabaseConnection } from './connection.js';
import {
  themes,
  companies,
  themeCompanies,
  financialFacts,
  newsEvents,
  sources,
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

  console.log('[Seed] Seeding database based on system architecture spec with OpenDART IDs...');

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
      const sector = c.market === 'KOSPI' ? '반도체/전자' : '정밀부품/소부장';
      const corpCode = c.ticker === '005930' ? '00126380' : (c.ticker === '000660' ? '00164779' : ('00' + c.ticker).slice(0, 8));
      await db
        .insert(companies)
        .values({
          id: c.id,
          name: c.name,
          ticker: c.ticker,
          corpCode: corpCode,
          sector: sector,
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
            corpCode: corpCode,
            sector: sector,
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

    // 4. Seed News Events (news_events)
    for (const [compId, newsList] of Object.entries(COMPANY_NEWS)) {
      for (const n of newsList) {
        await db
          .insert(newsEvents)
          .values({
            id: n.id,
            companyId: compId,
            title: n.title,
            eventDate: n.publishedAt,
            snippet: n.snippet,
            articleUrl: n.articleUrl || null,
            source: n.source,
            scope: n.scope,
            impactSummary: n.impactSummary || null,
          })
          .onDuplicateKeyUpdate({
            set: {
              title: n.title,
              snippet: n.snippet,
              articleUrl: n.articleUrl || null,
              source: n.source,
            },
          });
      }
    }

    // 5. Seed Sources (sources)
    const allSources = Object.values(DETAILED_SOURCES);
    console.log(`[Seed] Inserting ${allSources.length} sources...`);
    for (const s of allSources) {
      const rceptNo = '20250315' + String(Math.abs(s.id.split('').reduce((a, b) => a + b.charCodeAt(0), 0))).padStart(6, '0');
      await db
        .insert(sources)
        .values({
          id: s.id,
          materialType: s.category,
          documentId: s.id,
          rceptNo: rceptNo,
          documentTitle: s.documentTitle,
          companyId: null,
          companyName: s.companyName,
          url: s.originalUrl || s.sourceUrl || null,
          baseDate: s.sourceAsOf,
          reportingPeriod: s.reportingPeriod,
          accountingStandard: s.accountingStandard,
          citedFacts: s.citedFacts,
          calculationFormula: s.calculationFormula || null,
          calculationDescription: s.calculationDescription || null,
          quoteText: s.quoteText || null,
          isMock: s.isMock,
        })
        .onDuplicateKeyUpdate({
          set: {
            documentTitle: s.documentTitle,
            rceptNo: rceptNo,
            citedFacts: s.citedFacts,
            calculationFormula: s.calculationFormula || null,
            calculationDescription: s.calculationDescription || null,
          },
        });
    }

    console.log('✅ [Seed] All financial data successfully seeded to MariaDB aligned with architecture spec!');
  } catch (err) {
    console.error('❌ [Seed] Error during database seeding:', err);
  } finally {
    await closeDatabaseConnection();
  }
}

seed();
