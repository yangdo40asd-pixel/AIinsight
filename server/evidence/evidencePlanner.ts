import {
  FinancialFact,
  NewsEvidence,
  SourceDetail,
  Theme,
  ThemeRoleCompany,
  ComparisonSummary,
} from '../../src/types/index.js';
import { COMPANY_FINANCIALS } from '../adapters/mockFinancials.js';
import { COMPANY_NEWS } from '../adapters/mockNews.js';
import { DETAILED_SOURCES } from '../adapters/mockSources.js';
import { COMPANIES, THEMES } from '../adapters/themeCatalog.js';
import { fetchLiveMarketData, isRealStock } from '../adapters/liveMarketAdapter.js';

export interface EvidenceBundle {
  theme?: Theme;
  companyId?: string;
  companyName?: string;
  comparisonCompanyIds?: string[];
  facts: FinancialFact[];
  news: NewsEvidence[];
  sources: Array<{ id: string; label: string; url?: string; sourceAsOf?: string }>;
  sourceDetails: SourceDetail[];
  themeCompanies?: ThemeRoleCompany[];
  comparison?: ComparisonSummary;
  isLiveData: boolean;
  chartPoints?: Array<{ date: string; close: number; volume: number }>;
  basicQuote?: {
    closePrice: string;
    fluctuationsRatio: string;
    localTradedAt: string;
    stockExchangeName: string;
    pcUrl?: string;
  };
  sectionStatus: Record<string, 'ok' | 'missing' | 'error' | 'not_requested'>;
}

export async function planEvidence(
  themeId?: string | null,
  companyId?: string | null,
  comparisonCompanyIds: string[] = []
): Promise<EvidenceBundle> {
  const theme = themeId ? THEMES.find((t) => t.id === themeId) : undefined;
  const company = companyId ? COMPANIES[companyId] : undefined;

  const facts: FinancialFact[] = [];
  const news: NewsEvidence[] = [];
  const sources: Array<{ id: string; label: string; url?: string; sourceAsOf?: string }> = [];
  const sourceDetails: SourceDetail[] = [];
  let isLiveData = false;
  let chartPoints: Array<{ date: string; close: number; volume: number }> | undefined;
  let basicQuote: EvidenceBundle['basicQuote'];

  const addCompanyEvidence = async (cid: string) => {
    const compObj = COMPANIES[cid];
    const compName = compObj?.name || cid;

    // Check if this is a real stock to fetch live data
    if (isRealStock(cid) || isRealStock(compName)) {
      try {
        const live = await fetchLiveMarketData(cid, compName);
        if (live && live.financialFacts.length > 0) {
          isLiveData = true;
          facts.push(...live.financialFacts);
          news.push(...live.news);
          sourceDetails.push(...live.sourceDetails);

          live.financialFacts.forEach((f) => {
            if (!sources.some((s) => s.id === f.sourceId)) {
              sources.push({
                id: f.sourceId,
                label: `${compName} 실시간 공시 (${f.period})`,
                url: live.basic?.pcUrl,
                sourceAsOf: f.sourceAsOf,
              });
            }
          });

          live.news.forEach((n) => {
            if (!sources.some((s) => s.id === n.id)) {
              sources.push({
                id: n.id,
                label: `${n.source} 기사 (${n.publishedAt})`,
                url: n.articleUrl,
                sourceAsOf: n.publishedAt,
              });
            }
          });

          if (live.priceChartPoints.length > 0) {
            chartPoints = live.priceChartPoints;
          }
          if (live.basic) {
            basicQuote = {
              closePrice: live.basic.closePrice,
              fluctuationsRatio: live.basic.fluctuationsRatio,
              localTradedAt: live.basic.localTradedAt,
              stockExchangeName: live.basic.stockExchangeName,
              pcUrl: live.basic.pcUrl,
            };
          }
          return;
        }
      } catch (err) {
        console.warn(`[evidencePlanner] Live data fetch failed for ${cid}, falling back to fixture:`, err);
      }
    }

    // Fallback or explicit Fixture data (e.g. hanbit-semi, saerom-equip, hanbit-robotics, etc.)
    const cFacts = COMPANY_FINANCIALS[cid] || [];
    facts.push(...cFacts);

    const cNews = COMPANY_NEWS[cid] || [];
    news.push(...cNews);

    cFacts.forEach((f) => {
      if (!sources.some((s) => s.id === f.sourceId)) {
        const detail = DETAILED_SOURCES[f.sourceId];
        sources.push({
          id: f.sourceId,
          label: detail?.documentTitle || (f.sourceId.startsWith('DART') ? '전자공시(DART)' : '공시 보고서'),
          sourceAsOf: f.sourceAsOf,
        });
        if (detail && !sourceDetails.some((d) => d.id === detail.id)) {
          sourceDetails.push(detail);
        }
      }
    });

    cNews.forEach((n) => {
      if (!sources.some((s) => s.id === n.id)) {
        sources.push({
          id: n.id,
          label: `${n.source} 기사 (${n.publishedAt})`,
          url: n.articleUrl,
          sourceAsOf: n.publishedAt,
        });
      }
    });
  };

  const loadedCompanyIds = new Set<string>();

  if (companyId) {
    loadedCompanyIds.add(companyId);
    await addCompanyEvidence(companyId);
  } else if (theme && theme.featuredCompanyIds && theme.featuredCompanyIds.length > 0) {
    theme.featuredCompanyIds.forEach((cid) => loadedCompanyIds.add(cid));
    await Promise.all(theme.featuredCompanyIds.map((cid) => addCompanyEvidence(cid)));
  }

  if (comparisonCompanyIds && comparisonCompanyIds.length > 0) {
    const extraIds = comparisonCompanyIds.filter((cid) => !loadedCompanyIds.has(cid));
    extraIds.forEach((cid) => loadedCompanyIds.add(cid));
    await Promise.all(extraIds.map((cid) => addCompanyEvidence(cid)));
  }

  // Deduplicate news based on eventId
  const uniqueNews: NewsEvidence[] = [];
  const seenEventIds = new Set<string>();
  for (const item of news) {
    if (item.eventId) {
      if (!seenEventIds.has(item.eventId)) {
        seenEventIds.add(item.eventId);
        uniqueNews.push(item);
      }
    } else {
      uniqueNews.push(item);
    }
  }

  // Build comparison summary ONLY when comparison is explicitly requested (comparisonCompanyIds.length > 0)
  let comparison: ComparisonSummary | undefined;
  const targetC1 = companyId || comparisonCompanyIds[0];
  const targetC2 = comparisonCompanyIds.find((id) => id !== targetC1);

  if (targetC1 && targetC2 && targetC1 !== targetC2) {
    const c1 = COMPANIES[targetC1] || { id: targetC1, name: targetC1 };
    const c2 = COMPANIES[targetC2] || { id: targetC2, name: targetC2 };

    // Check specific known virtual scenarios
    if ((targetC1 === 'hanbit-semi' && targetC2 === 'saerom-memo') || (targetC1 === 'saerom-memo' && targetC2 === 'hanbit-semi')) {
      comparison = {
        company1: { id: 'hanbit-semi', name: '한빛반도체' },
        company2: { id: 'saerom-memo', name: '새롬메모리' },
        metricRows: [
          { label: '매출', company1Value: '1,200억 원', company2Value: '1,500억 원' },
          { label: '매출 증가율', company1Value: '+20%', company2Value: '+10%', isHighlight: true },
          { label: '영업이익', company1Value: '180억 원', company2Value: '150억 원' },
          { label: '영업이익 증가율', company1Value: '+80%', company2Value: '+25%', isHighlight: true },
          { label: '영업이익률', company1Value: '15%', company2Value: '10%' },
        ],
        growthVerdict: '한빛반도체는 매출과 영업이익 증가율이 더 높았습니다.',
        scaleVerdict: '새롬메모리의 매출 규모가 더 크지만, 영업이익률은 한빛반도체가 높았습니다.',
        disclaimer: '실적 차이와 투자 매력은 구분해 살펴봅니다.',
      };
    } else if ((targetC1 === 'hanbit-robotics' && targetC2 === 'precision-drive') || (targetC1 === 'precision-drive' && targetC2 === 'hanbit-robotics')) {
      comparison = {
        company1: { id: 'hanbit-robotics', name: '한빛협동로봇' },
        company2: { id: 'precision-drive', name: '정밀구동시스템' },
        metricRows: [
          { label: '3분기 매출', company1Value: '220억 원', company2Value: '160억 원' },
          { label: '매출 증가율', company1Value: '+31.7%', company2Value: '+21.2%', isHighlight: true },
          { label: '영업손익', company1Value: '-35억 원 (적자 축소)', company2Value: '+12억 원 (흑자)', isHighlight: true },
          { label: '전년 동기 영업익', company1Value: '-52억 원', company2Value: '+6억 원' },
        ],
        growthVerdict: '한빛협동로봇은 매출 성장 속도(+31.7%)와 적자 축소(17억 원 개선)가 두드러집니다.',
        scaleVerdict: '정밀구동시스템은 흑자 경영과 영업이익 2배 증가로 안정적 수익성을 보였습니다.',
        disclaimer: '성장 속도와 현재 수익성은 구분해서 평가해야 합니다.',
      };
    } else {
      // Dynamic comparison generator for ANY pair of companies using latest annual facts (2025 -> 2024 -> latest)
      const isAnnualFact = (f: FinancialFact) =>
        f.periodType === 'annual' || (!f.periodType && !f.period.includes('Q') && !f.period.includes('분기'));

      const getLatestFactVal = (cid: string, metric: string) => {
        const allFacts = facts.filter((fact) => fact.companyId === cid && fact.metric === metric);
        const annualFacts = allFacts.filter(isAnnualFact);
        const companyFacts = annualFacts.length > 0 ? annualFacts : allFacts;
        const f2025 = companyFacts.find((f) => f.period.includes('2025'));
        const f2024 = companyFacts.find((f) => f.period.includes('2024'));
        const chosen = f2025 || f2024 || companyFacts[companyFacts.length - 1];
        return chosen?.formattedValue || chosen?.value || '-';
      };

      const getYoYText = (cid: string, metric: 'revenue' | 'operatingIncome') => {
        const allFacts = facts.filter((fact) => fact.companyId === cid && fact.metric === metric);
        const annualFacts = allFacts.filter(isAnnualFact);
        const companyFacts = annualFacts.length > 0 ? annualFacts : allFacts;
        const f2025 = companyFacts.find((f) => f.period.includes('2025'));
        const f2024 = companyFacts.find((f) => f.period.includes('2024'));
        if (!f2025 || !f2024) return '-';
        const v25 = parseFloat(f2025.value);
        const v24 = parseFloat(f2024.value);
        if (isNaN(v25) || isNaN(v24) || v24 === 0) return '-';
        if (metric === 'operatingIncome') {
          if (v24 < 0 && v25 > 0) return '흑자 전환';
          if (v24 < 0 && v25 < 0) return Math.abs(v25) < Math.abs(v24) ? '적자 축소' : '적자 지속';
          if (v24 > 0 && v25 < 0) return '적자 전환';
        }
        const pct = Math.round(((v25 - v24) / Math.abs(v24)) * 100);
        return pct >= 0 ? `+${pct}%` : `${pct}%`;
      };

      const c1Rev = getLatestFactVal(targetC1, 'revenue');
      const c2Rev = getLatestFactVal(targetC2, 'revenue');
      const c1RevYoY = getYoYText(targetC1, 'revenue');
      const c2RevYoY = getYoYText(targetC2, 'revenue');
      const c1Op = getLatestFactVal(targetC1, 'operatingIncome');
      const c2Op = getLatestFactVal(targetC2, 'operatingIncome');
      const c1OpYoY = getYoYText(targetC1, 'operatingIncome');
      const c2OpYoY = getYoYText(targetC2, 'operatingIncome');
      const c1Margin = getLatestFactVal(targetC1, 'operatingMargin');
      const c2Margin = getLatestFactVal(targetC2, 'operatingMargin');
      const c1Per = getLatestFactVal(targetC1, 'per');
      const c2Per = getLatestFactVal(targetC2, 'per');

      comparison = {
        company1: { id: targetC1, name: c1.name },
        company2: { id: targetC2, name: c2.name },
        metricRows: [
          { label: '매출 (최근 연간)', company1Value: c1Rev, company2Value: c2Rev },
          { label: '매출 증감률', company1Value: c1RevYoY, company2Value: c2RevYoY, isHighlight: true },
          { label: '영업이익', company1Value: c1Op, company2Value: c2Op },
          { label: '영업이익 증감', company1Value: c1OpYoY, company2Value: c2OpYoY, isHighlight: true },
          { label: '영업이익률', company1Value: c1Margin, company2Value: c2Margin },
          { label: 'PER', company1Value: c1Per, company2Value: c2Per },
        ],
        growthVerdict: `${c1.name}(매출 ${c1RevYoY}, 영업이익 ${c1OpYoY})와 ${c2.name}(매출 ${c2RevYoY}, 영업이익 ${c2OpYoY})의 실적 변화 속도에 차이가 있습니다.`,
        scaleVerdict: `매출 규모(${c1.name} ${c1Rev} vs ${c2.name} ${c2Rev})와 영업이익률(${c1Margin} vs ${c2Margin})을 함께 비교해 살펴봅니다.`,
        disclaimer: '실적 차이와 투자 매력(밸류에이션)은 구분해 살펴봅니다.',
      };
    }
  }

  return {
    theme,
    companyId: companyId || undefined,
    companyName: company?.name,
    comparisonCompanyIds,
    facts,
    news: uniqueNews,
    sources,
    sourceDetails,
    themeCompanies: theme?.roleCompanies,
    comparison,
    isLiveData,
    chartPoints,
    basicQuote,
    sectionStatus: {
      financials: facts.length > 0 ? 'ok' : 'not_requested',
      news: uniqueNews.length > 0 ? 'ok' : 'not_requested',
    },
  };
}
