import { FinancialFact, NewsEvidence, SourceDetail } from '../../src/types/index.js';

export interface LiveStockBasic {
  itemCode: string;
  stockName: string;
  closePrice: string;
  fluctuationsRatio: string;
  compareToPreviousPriceText?: string;
  stockExchangeName: string;
  localTradedAt: string;
  pcUrl?: string;
  corporationSummary?: string;
}

export interface LiveMarketData {
  basic?: LiveStockBasic;
  financialFacts: FinancialFact[];
  news: NewsEvidence[];
  sourceDetails: SourceDetail[];
  priceChartPoints: Array<{ date: string; close: number; volume: number }>;
}

const KNOWN_TICKER_MAP: Record<string, string> = {
  'doosan-robotics': '454910',
  'rainbow-robotics': '277810',
  'spg': '058610',
  'robotis': '108490',
  'sfa': '056190',
  'samsung-elec': '005930',
  'sk-hynix': '000660',
  'samsung-sdi': '006400',
  'lg-energy-solution': '373220',
  'posco-futurem': '003670',
  'posco-future-m': '003670',
  'ecopro-bm': '247540',
  'hd-hyundai-electric': '267260',
  'ls-electric': '010120',
  'samsung-cnt': '028260',
  'hyundai-motor': '005380',
  'kia': '000270',
  'naver': '035420',
  'kakao': '035720',
};

const NAME_TO_TICKER: Record<string, string> = {
  '두산로보틱스': '454910',
  '레인보우로보틱스': '277810',
  '에스피지': '058610',
  '로보티즈': '108490',
  '에스에프에이': '056190',
  '삼성전자': '005930',
  'sk하이닉스': '000660',
  '하이닉스': '000660',
  '삼성sdi': '006400',
  'lg에너지솔루션': '373220',
  '포스코퓨처엠': '003670',
  '에코프로비엠': '247540',
  'hd현대일렉트릭': '267260',
  '현대일렉트릭': '267260',
  'ls electric': '010120',
  'ls일렉트릭': '010120',
  '삼성물산': '028260',
  '현대차': '005380',
  '기아': '000270',
  '네이버': '035420',
  '카카오': '035720',
};

export function getTickerForCompany(companyIdOrName: string): string | null {
  const normalized = companyIdOrName.trim().toLowerCase();
  if (KNOWN_TICKER_MAP[normalized]) {
    return KNOWN_TICKER_MAP[normalized];
  }
  for (const [name, ticker] of Object.entries(NAME_TO_TICKER)) {
    if (normalized.includes(name) || name.includes(normalized)) {
      return ticker;
    }
  }
  // Check if it's already a 6-digit numeric ticker
  if (/^\d{6}$/.test(companyIdOrName)) {
    return companyIdOrName;
  }
  return null;
}

export function isRealStock(companyIdOrName: string): boolean {
  return getTickerForCompany(companyIdOrName) !== null;
}

// In-memory cache to avoid excessive external HTTP calls
const cache = new Map<string, { data: LiveMarketData; timestamp: number }>();
const CACHE_TTL_MS = 5 * 60 * 1000; // 5 minutes

export async function fetchLiveMarketData(companyId: string, companyName: string): Promise<LiveMarketData | null> {
  const ticker = getTickerForCompany(companyId) || getTickerForCompany(companyName);
  if (!ticker) {
    return null;
  }

  const cached = cache.get(ticker);
  if (cached && Date.now() - cached.timestamp < CACHE_TTL_MS) {
    return cached.data;
  }

  try {
    const headers = {
      'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
      'Accept': 'application/json',
    };

    const fetchWithTimeout = (url: string, init?: RequestInit, timeoutMs = 3500) =>
      fetch(url, { ...init, signal: AbortSignal.timeout(timeoutMs) }).catch(() => null);

    const naverOpenApiAvailable = !!(process.env.NAVER_CLIENT_ID && process.env.NAVER_CLIENT_SECRET);

    // Fetch Basic Info, Annual Finance, Quarter Finance, News, Multi-Year Daily Chart, Price fallback, and optional Naver OpenAPI News in parallel
    const [basicRes, annualRes, quarterRes, newsRes, chartRes, priceRes, openApiNewsRes] = await Promise.all([
      fetchWithTimeout(`https://m.stock.naver.com/api/stock/${ticker}/basic`, { headers }),
      fetchWithTimeout(`https://m.stock.naver.com/api/stock/${ticker}/finance/annual`, { headers }),
      fetchWithTimeout(`https://m.stock.naver.com/api/stock/${ticker}/finance/quarter`, { headers }),
      fetchWithTimeout(`https://m.stock.naver.com/api/news/stock/${ticker}?page=1&pageSize=6`, { headers }),
      fetchWithTimeout(`https://api.stock.naver.com/chart/domestic/item/${ticker}/day?startDateTime=202201010000&endDateTime=202712310000`, { headers }),
      fetchWithTimeout(`https://m.stock.naver.com/api/stock/${ticker}/price`, { headers }),
      naverOpenApiAvailable
        ? fetchWithTimeout(
            `https://openapi.naver.com/v1/search/news.json?query=${encodeURIComponent(companyName)}&display=4&sort=sim`,
            {
              headers: {
                'X-Naver-Client-Id': process.env.NAVER_CLIENT_ID!,
                'X-Naver-Client-Secret': process.env.NAVER_CLIENT_SECRET!,
              },
            }
          )
        : Promise.resolve(null),
    ]);

    let basicData: any = null;
    let corpSummary = '';
    if (basicRes && basicRes.ok) {
      basicData = await basicRes.json();
    }

    let annualData: any = null;
    if (annualRes && annualRes.ok) {
      annualData = await annualRes.json();
      if (annualData?.corporationSummary) {
        const cs = annualData.corporationSummary;
        corpSummary = [cs.comment1, cs.comment2, cs.comment3].filter(Boolean).join(' ');
      }
    }

    let quarterData: any = null;
    if (quarterRes && quarterRes.ok) {
      quarterData = await quarterRes.json();
    }

    let rawNews: any[] = [];
    if (newsRes && newsRes.ok) {
      rawNews = await newsRes.json();
    }

    let openApiNewsItems: any[] = [];
    if (openApiNewsRes && openApiNewsRes.ok) {
      const openApiJson: any = await openApiNewsRes.json();
      openApiNewsItems = openApiJson?.items || [];
    }

    let chartList: any[] = [];
    if (chartRes && chartRes.ok) {
      chartList = await chartRes.json();
    }

    let priceList: any[] = [];
    if (priceRes && priceRes.ok) {
      priceList = await priceRes.json();
    }

    // Assemble LiveStockBasic
    const basic: LiveStockBasic | undefined = basicData ? {
      itemCode: basicData.itemCode || ticker,
      stockName: basicData.stockName || companyName,
      closePrice: basicData.closePrice || '-',
      fluctuationsRatio: basicData.fluctuationsRatio || '0.0',
      compareToPreviousPriceText: basicData.compareToPreviousPrice?.text || '',
      stockExchangeName: basicData.stockExchangeName || 'KOSPI',
      localTradedAt: basicData.localTradedAt ? basicData.localTradedAt.substring(0, 10) : new Date().toISOString().substring(0, 10),
      pcUrl: basicData.newPcUrl || `https://stock.naver.com/domestic/stock/${ticker}`,
      corporationSummary: corpSummary,
    } : undefined;

    // Helper to parse Naver Finance table (Annual or Quarter)
    const financialFacts: FinancialFact[] = [];
    const sourceDetails: SourceDetail[] = [];

    const parseFinanceTable = (financeInfo: any, pType: 'annual' | 'quarter') => {
      if (!financeInfo?.rowList || !financeInfo?.trTitleList) return;
      const titles = financeInfo.trTitleList;
      const rows = financeInfo.rowList;

      const revRow = rows.find((r: any) => r.title === '매출액');
      const opRow = rows.find((r: any) => r.title === '영업이익');
      const netRow = rows.find((r: any) => r.title === '당기순이익');
      const marginRow = rows.find((r: any) => r.title === '영업이익률');
      const perRow = rows.find((r: any) => r.title === 'PER');
      const pbrRow = rows.find((r: any) => r.title === 'PBR');
      const roeRow = rows.find((r: any) => r.title === 'ROE');
      const debtRow = rows.find((r: any) => r.title === '부채비율');
      const epsRow = rows.find((r: any) => r.title === 'EPS');
      const bpsRow = rows.find((r: any) => r.title === 'BPS');

      for (const t of titles) {
        const periodKey = t.key;
        const isConsensus = t.isConsensus === 'Y';
        let periodLabel = t.title;

        if (pType === 'annual') {
          const yearMatch = t.title.match(/(\d{4})/);
          periodLabel = yearMatch ? `${yearMatch[1]}년` : t.title;
        } else {
          // e.g. "2025.06." -> "2025.2Q"
          const qMatch = t.title.match(/(\d{4})\.(\d{2})/);
          if (qMatch) {
            const yr = qMatch[1];
            const mo = parseInt(qMatch[2], 10);
            const qNum = mo <= 3 ? 1 : mo <= 6 ? 2 : mo <= 9 ? 3 : 4;
            periodLabel = `${yr}.${qNum}Q`;
          } else {
            periodLabel = t.title.replace(/\.$/, '');
          }
        }

        const sourceId = `NAVER-FIN-${ticker}-${pType}-${periodKey}`;
        const stockName = basic?.stockName || companyName;

        if (pType === 'annual' && !sourceDetails.some((s) => s.id === sourceId)) {
          sourceDetails.push({
            id: sourceId,
            documentTitle: `${stockName} 재무제표 (${periodLabel})`,
            companyName: stockName,
            category: '정기보고서',
            reportingPeriod: `${periodLabel} 연간`,
            accountingStandard: '연결재무제표',
            sourceAsOf: t.title,
            queryTime: '실시간 연동',
            citedFacts: [{ label: '연간 실적', value: `${periodLabel} 매출 및 영업손익` }],
            originalUrl: basic?.pcUrl || `https://stock.naver.com/domestic/stock/${ticker}`,
            sourceUrl: basic?.pcUrl || `https://stock.naver.com/domestic/stock/${ticker}`,
            isMock: false,
          });
        }

        const pushBillionMetric = (row: any, metricKey: string) => {
          const raw = row?.columns?.[periodKey]?.value;
          if (!raw || raw === '-') return;
          const cleanVal = String(raw).replace(/,/g, '');
          const billion = parseFloat(cleanVal);
          if (isNaN(billion)) return;
          financialFacts.push({
            id: `${ticker}-${pType}-${metricKey}-${periodKey}`,
            companyId,
            companyName: stockName,
            metric: metricKey,
            value: (billion * 100000000).toString(),
            formattedValue:
              Math.abs(billion) >= 10000
                ? `${(billion / 10000).toFixed(1)}조 원`
                : `${billion.toLocaleString()}억 원`,
            unit: 'KRW_100M',
            period: periodLabel,
            periodType: pType,
            basis: 'CFS',
            kind: isConsensus ? 'consensus' : 'actual',
            sourceId,
            sourceAsOf: t.title,
            fetchedAt: new Date().toISOString().substring(0, 10),
          });
        };

        const pushRatioOrUnitMetric = (row: any, metricKey: string, suffix: string, unitName: string) => {
          const raw = row?.columns?.[periodKey]?.value;
          if (!raw || raw === '-') return;
          const cleanVal = String(raw).replace(/,/g, '');
          if (isNaN(parseFloat(cleanVal))) return;
          financialFacts.push({
            id: `${ticker}-${pType}-${metricKey}-${periodKey}`,
            companyId,
            companyName: stockName,
            metric: metricKey,
            value: cleanVal,
            formattedValue: `${raw}${suffix}`,
            unit: unitName,
            period: periodLabel,
            periodType: pType,
            basis: 'CFS',
            kind: isConsensus ? 'consensus' : 'actual',
            sourceId,
            sourceAsOf: t.title,
            fetchedAt: new Date().toISOString().substring(0, 10),
          });
        };

        pushBillionMetric(revRow, 'revenue');
        pushBillionMetric(opRow, 'operatingIncome');
        pushBillionMetric(netRow, 'netIncome');
        pushRatioOrUnitMetric(marginRow, 'operatingMargin', '%', 'percent');
        pushRatioOrUnitMetric(perRow, 'per', '배', 'times');
        pushRatioOrUnitMetric(pbrRow, 'pbr', '배', 'times');
        pushRatioOrUnitMetric(roeRow, 'roe', '%', 'percent');
        pushRatioOrUnitMetric(debtRow, 'debtRatio', '%', 'percent');
        pushRatioOrUnitMetric(epsRow, 'eps', '원', 'KRW');
        pushRatioOrUnitMetric(bpsRow, 'bps', '원', 'KRW');
      }
    };

    if (annualData?.financeInfo) {
      parseFinanceTable(annualData.financeInfo, 'annual');
    }
    if (quarterData?.financeInfo) {
      parseFinanceTable(quarterData.financeInfo, 'quarter');
    }

    // Add current Price Fact if available
    if (basic?.closePrice && basic.closePrice !== '-') {
      financialFacts.push({
        id: `${ticker}-price-current`,
        companyId,
        companyName: basic.stockName,
        metric: 'price',
        value: basic.closePrice.replace(/,/g, ''),
        formattedValue: `${basic.closePrice}원`,
        unit: 'KRW',
        period: `${basic.localTradedAt} 종가`,
        periodType: 'annual',
        basis: 'CFS',
        kind: 'actual',
        sourceId: `NAVER-PRICE-${ticker}`,
        sourceAsOf: basic.localTradedAt,
        fetchedAt: new Date().toISOString().substring(0, 10),
      });

      sourceDetails.push({
        id: `NAVER-PRICE-${ticker}`,
        documentTitle: `${basic.stockName} 실시간 시세`,
        companyName: basic.stockName,
        category: '시장정보',
        reportingPeriod: basic.localTradedAt,
        accountingStandard: '실시간 시장 체결가',
        sourceAsOf: basic.localTradedAt,
        queryTime: '실시간 연동',
        citedFacts: [{ label: '현재가', value: `${basic.closePrice}원 (${basic.fluctuationsRatio}%)` }],
        originalUrl: basic.pcUrl,
        sourceUrl: basic.pcUrl,
        isMock: false,
      });
    }

    // Assemble News Items with guaranteed valid articleUrl
    const news: NewsEvidence[] = [];
    if (Array.isArray(rawNews)) {
      for (const group of rawNews) {
        const items = group?.items || [];
        for (const item of items) {
          if (!item.id || !item.title) continue;
          const cleanTitle = (item.titleFull || item.title || '').replace(/&quot;/g, '"').replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>');
          const cleanBody = (item.body || '').replace(/&quot;/g, '"').replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>');
          
          let dateStr = item.datetime || '';
          if (dateStr.length >= 8) {
            dateStr = `${dateStr.substring(0, 4)}-${dateStr.substring(4, 6)}-${dateStr.substring(6, 8)}`;
          }

          const resolvedArticleUrl =
            item.mobileNewsUrl ||
            item.url ||
            item.link ||
            (item.officeId && item.articleId
              ? `https://n.news.naver.com/mnews/article/${item.officeId}/${item.articleId}`
              : `https://search.naver.com/search.naver?where=news&query=${encodeURIComponent(cleanTitle || companyName)}`);

          const newsId = `LIVE-NEWS-${item.id}`;
          news.push({
            id: newsId,
            companyIds: [companyId],
            eventId: `EVENT-${item.officeId}-${item.articleId}`,
            title: cleanTitle,
            snippet: cleanBody.substring(0, 150) + '...',
            source: item.officeName || '언론사 보도',
            articleUrl: resolvedArticleUrl,
            publishedAt: dateStr,
            scope: 'title_snippet',
            impactSummary: `${item.officeName || '언론사'} 보도: ${cleanTitle}`,
          });

          sourceDetails.push({
            id: newsId,
            documentTitle: cleanTitle,
            companyName: basic?.stockName || companyName,
            category: '기사',
            reportingPeriod: dateStr,
            accountingStandard: `${item.officeName || '언론사'} 보도`,
            sourceAsOf: dateStr,
            queryTime: '실시간 연동',
            citedFacts: [
              { label: '언론사', value: item.officeName || '언론사 보도' },
              { label: '보도일', value: dateStr },
            ],
            originalUrl: resolvedArticleUrl,
            sourceUrl: resolvedArticleUrl,
            isMock: false,
          });

          if (news.length >= 5) break;
        }
        if (news.length >= 5) break;
      }
    }

    if (news.length < 5 && Array.isArray(openApiNewsItems)) {
      for (const [idx, item] of openApiNewsItems.entries()) {
        if (news.length >= 5) break;
        const cleanTitle = (item.title || '')
          .replace(/<[^>]*>/g, '')
          .replace(/&quot;/g, '"')
          .replace(/&amp;/g, '&')
          .replace(/&lt;/g, '<')
          .replace(/&gt;/g, '>');
        const cleanDesc = (item.description || '')
          .replace(/<[^>]*>/g, '')
          .replace(/&quot;/g, '"')
          .replace(/&amp;/g, '&');
        if (!cleanTitle) continue;
        const pubDate = item.pubDate
          ? new Date(item.pubDate).toISOString().substring(0, 10)
          : new Date().toISOString().substring(0, 10);
        const resolvedUrl =
          item.originallink ||
          item.link ||
          `https://search.naver.com/search.naver?where=news&query=${encodeURIComponent(cleanTitle || companyName)}`;
        const newsId = `NAVER-OPENAPI-${ticker}-${idx}`;
        news.push({
          id: newsId,
          companyIds: [companyId],
          eventId: `OPENAPI-${ticker}-${idx}`,
          title: cleanTitle,
          snippet: cleanDesc.substring(0, 150) + '...',
          source: '네이버 뉴스',
          articleUrl: resolvedUrl,
          publishedAt: pubDate,
          scope: 'title_snippet',
          impactSummary: `네이버 오픈API 보도: ${cleanTitle}`,
        });
        sourceDetails.push({
          id: newsId,
          documentTitle: cleanTitle,
          companyName: basic?.stockName || companyName,
          category: '기사',
          reportingPeriod: pubDate,
          accountingStandard: '실제 언론 보도 (Naver OpenAPI)',
          sourceAsOf: pubDate,
          queryTime: '실시간 연동',
          citedFacts: [{ label: '기사 제목', value: cleanTitle }],
          originalUrl: resolvedUrl,
          sourceUrl: resolvedUrl,
          isMock: false,
        });
      }
    }

    // Assemble Multi-Year Daily Price Chart Points (for 1m, 3m, 1y, all)
    const priceChartPoints: Array<{ date: string; close: number; volume: number }> = [];
    if (Array.isArray(chartList) && chartList.length > 0) {
      for (const pt of chartList) {
        const rawDate = String(pt.localDate || '');
        const dateStr =
          rawDate.length === 8
            ? `${rawDate.substring(0, 4)}-${rawDate.substring(4, 6)}-${rawDate.substring(6, 8)}`
            : rawDate;
        const close = Number(pt.closePrice || 0);
        const volume = Number(pt.accumulatedTradingVolume || 0);
        if (close > 0 && dateStr) {
          priceChartPoints.push({ date: dateStr, close, volume });
        }
      }
    } else if (Array.isArray(priceList)) {
      for (const p of priceList.slice().reverse()) {
        const close = parseInt(String(p.closePrice || '0').replace(/,/g, ''), 10);
        const volume = Number(p.accumulatedTradingVolume || 0);
        const date = p.localTradedAt ? String(p.localTradedAt).substring(0, 10) : '';
        if (close > 0 && date) {
          priceChartPoints.push({ date, close, volume });
        }
      }
    }

    const liveData: LiveMarketData = {
      basic,
      financialFacts,
      news,
      sourceDetails,
      priceChartPoints,
    };

    cache.set(ticker, { data: liveData, timestamp: Date.now() });
    return liveData;
  } catch (error) {
    console.error(`[liveMarketAdapter] Error fetching live data for ${companyId} (${ticker}):`, error);
    return null;
  }
}
