import { eq } from 'drizzle-orm';
import { getDb, isDatabaseConnected } from '../connection.js';
import { analysisResults, evidenceLinks, canvasViews } from '../schema.js';
import { AnalysisResult, SourceDetail, FinancialFact, NewsEvidence } from '../../../src/types/index.js';

class ResultStorage {
  private cache = new Map<string, AnalysisResult>();

  public save(result: AnalysisResult): void {
    this.cache.set(result.resultId, result);

    const db = getDb();
    if (!db || !isDatabaseConnected()) return;

    this.persistToDb(result).catch((err) => {
      console.error('[DB] Failed to persist analysis result to MariaDB:', err);
    });
  }

  private async persistToDb(result: AnalysisResult): Promise<void> {
    const db = getDb();
    if (!db) return;

    // 1. Upsert analysis_results
    await db
      .insert(analysisResults)
      .values({
        id: result.resultId,
        conversationId: result.conversationId,
        analysisType: result.subject.comparisonCompanyIds?.length ? 'comparison' : 'company_assessment',
        summary: result.summaryHeadline || null,
        evidenceId: result.sources?.[0]?.id || null,
        targetThemeId: result.subject.themeId || null,
        targetCompanyId: result.subject.companyId || null,
        companyName: result.subject.companyName || null,
        ticker: result.subject.ticker || null,
        mode: result.mode,
        keyMetrics: result.keyMetrics || null,
        observationPoints: result.observationPoints || null,
        chartPoints: result.chartPoints || null,
        basicQuote: result.basicQuote || null,
        comparison: result.comparison || null,
        sectionStatus: result.sectionStatus,
        createdAt: new Date(result.createdAt),
      })
      .onDuplicateKeyUpdate({
        set: {
          summary: result.summaryHeadline || null,
          keyMetrics: result.keyMetrics || null,
          observationPoints: result.observationPoints || null,
          chartPoints: result.chartPoints || null,
          basicQuote: result.basicQuote || null,
          comparison: result.comparison || null,
          sectionStatus: result.sectionStatus,
        },
      });

    // 2. Upsert evidence_links (분석과 근거의 연결)
    if (result.sources && result.sources.length > 0) {
      for (const src of result.sources) {
        const linkId = `evl_${result.resultId}_${src.id}`;
        await db
          .insert(evidenceLinks)
          .values({
            id: linkId,
            resultId: result.resultId,
            sourceId: src.id,
            label: src.label,
            url: src.url || null,
            sourceAsOf: src.sourceAsOf || null,
            createdAt: new Date(),
          })
          .onDuplicateKeyUpdate({
            set: {
              label: src.label,
              url: src.url || null,
              sourceAsOf: src.sourceAsOf || null,
            },
          });
      }
    }

    // 3. Upsert canvas_views (캔버스 설정 및 옵션)
    const canvasViewId = `cnv_${result.resultId}`;
    await db
      .insert(canvasViews)
      .values({
        id: canvasViewId,
        resultId: result.resultId,
        conversationId: result.conversationId,
        companyId: result.subject.companyId || null,
        activeTab: 'financials',
        metricsConfig: {
          hasRevenue: !!result.keyMetrics?.revenue,
          hasOperatingIncome: !!result.keyMetrics?.operatingIncome,
        },
        periodRange: 'recent_4y',
        displayOptions: {
          zeroBaseline: true,
          showLabels: true,
          tooltipHighContrast: true,
        },
        updatedAt: new Date(),
      })
      .onDuplicateKeyUpdate({
        set: {
          companyId: result.subject.companyId || null,
          updatedAt: new Date(),
        },
      });
  }

  public get(resultId: string): AnalysisResult | undefined {
    return this.cache.get(resultId);
  }

  public async getFromDbOrCache(resultId: string): Promise<AnalysisResult | undefined> {
    const cached = this.cache.get(resultId);
    if (cached) return cached;

    const db = getDb();
    if (!db || !isDatabaseConnected()) return undefined;

    try {
      const rows = await db
        .select()
        .from(analysisResults)
        .where(eq(analysisResults.id, resultId))
        .limit(1);

      if (rows.length === 0) return undefined;
      const r = rows[0];

      // Fetch connected evidence_links
      const srcRows = await db
        .select()
        .from(evidenceLinks)
        .where(eq(evidenceLinks.resultId, resultId));

      const restored: AnalysisResult = {
        resultId: r.id,
        conversationId: r.conversationId,
        subject: {
          themeId: r.targetThemeId || undefined,
          companyId: r.targetCompanyId || undefined,
          companyName: r.companyName || undefined,
          ticker: r.ticker || undefined,
        },
        createdAt: r.createdAt.toISOString(),
        mode: (r.mode as 'live' | 'mock') || 'mock',
        facts: [] as FinancialFact[],
        news: [] as NewsEvidence[],
        sources: srcRows.map((s) => ({
          id: s.sourceId,
          label: s.label,
          url: s.url || undefined,
          sourceAsOf: s.sourceAsOf || undefined,
        })),
        sourceDetails: [] as SourceDetail[],
        sectionStatus: (r.sectionStatus as Record<string, 'ok' | 'missing' | 'error' | 'not_requested'>) || {},
        summaryHeadline: r.summary || undefined,
        keyMetrics: (r.keyMetrics as AnalysisResult['keyMetrics']) || undefined,
        observationPoints: (r.observationPoints as string[]) || undefined,
        chartPoints: (r.chartPoints as AnalysisResult['chartPoints']) || undefined,
        basicQuote: (r.basicQuote as AnalysisResult['basicQuote']) || undefined,
        comparison: (r.comparison as AnalysisResult['comparison']) || undefined,
      };

      this.cache.set(resultId, restored);
      return restored;
    } catch (err) {
      console.error('[DB] Failed to load analysis result from MariaDB:', err);
      return undefined;
    }
  }

  public listByConversation(conversationId: string): AnalysisResult[] {
    return Array.from(this.cache.values()).filter(
      (r) => r.conversationId === conversationId
    );
  }

  public clear(): void {
    this.cache.clear();
  }
}

export const analysisResultRepository = new ResultStorage();
