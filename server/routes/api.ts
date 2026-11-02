import { Router, Request, Response } from 'express';
import { ChatRequestSchema } from '../contracts/schemas.js';
import { processChatMessage } from '../orchestration/chatOrchestrator.js';
import { resultRepository } from '../storage/resultRepository.js';
import { COMPANIES, THEMES } from '../adapters/themeCatalog.js';
import { getGroqModel, isGroqConfigured } from '../llm/groqClient.js';
import { HealthResponse } from '../../src/types/index.js';

export const apiRouter = Router();

// Health check endpoint
apiRouter.get('/health', (_req: Request, res: Response) => {
  const groqOk = isGroqConfigured();
  const response: HealthResponse = {
    status: 'ok',
    dataMode: groqOk ? 'live' : 'mock',
    groqConfigured: groqOk,
    groqModel: getGroqModel(),
    liveProviders: {
      dart: !!process.env.DART_API_KEY,
      naver: !!(process.env.NAVER_CLIENT_ID && process.env.NAVER_CLIENT_SECRET),
      quote: true,
    },
  };
  res.json(response);
});

// Themes catalog
apiRouter.get('/themes', (_req: Request, res: Response) => {
  res.json({
    themes: THEMES,
    companies: COMPANIES,
  });
});

// Single company
apiRouter.get('/companies/:companyId', (req: Request, res: Response) => {
  const company = COMPANIES[req.params.companyId];
  if (!company) {
    return res.status(404).json({ error: 'COMPANY_NOT_FOUND' });
  }
  res.json(company);
});

// Chat endpoint
apiRouter.post('/chat', async (req: Request, res: Response) => {
  try {
    const parseResult = ChatRequestSchema.safeParse(req.body);
    if (!parseResult.success) {
      return res.status(400).json({
        error: 'INVALID_REQUEST',
        details: parseResult.error.issues,
      });
    }

    const { history = [] } = req.body;
    const answer = await processChatMessage(parseResult.data, history);
    res.json(answer);
  } catch (err: unknown) {
    console.error('Chat error:', err);
    res.status(500).json({
      error: 'CHAT_PROCESSING_FAILED',
      message: err instanceof Error ? err.message : String(err),
    });
  }
});

// Retrieve specific canvas result snapshot
apiRouter.get('/results/:resultId', (req: Request, res: Response) => {
  const result = resultRepository.get(req.params.resultId);
  if (!result) {
    return res.status(404).json({ error: 'RESULT_NOT_FOUND' });
  }
  res.json(result);
});

// Export comprehensive report for canvas result
apiRouter.post('/export/:resultId', (req: Request, res: Response) => {
  const result = resultRepository.get(req.params.resultId);
  if (!result) {
    return res.status(404).json({ error: 'RESULT_NOT_FOUND' });
  }

  const csvEscape = (val: string | number | undefined | null): string => {
    if (val === undefined || val === null) return '""';
    const str = String(val).replace(/"/g, '""');
    return `"${str}"`;
  };

  const row = (cols: Array<string | number | undefined | null>) => cols.map(csvEscape).join(',');

  const companyName = result.subject.companyName || '종합 분석';
  const ticker = result.subject.ticker || '-';
  const market = result.basicQuote?.stockExchangeName || (result.mode === 'live' ? 'KOSPI/KOSDAQ' : '예시 기업');
  const targetFacts = result.subject.companyId
    ? result.facts.filter((f) => f.companyId === result.subject.companyId)
    : result.facts;

  const annualFacts = targetFacts.filter(
    (f) => f.periodType === 'annual' || (!f.periodType && !f.period.includes('Q') && !f.period.includes('분기'))
  );
  const quarterFacts = targetFacts.filter(
    (f) => f.periodType === 'quarter' || f.period.includes('Q') || f.period.includes('분기')
  );

  const getLatestFactFormatted = (metric: string, fallback = '-') => {
    const pool = annualFacts.length > 0 ? annualFacts : targetFacts;
    const matching = pool.filter((f) => f.metric === metric);
    const f2025 = matching.find((f) => f.period.includes('2025'));
    const f2024 = matching.find((f) => f.period.includes('2024'));
    const chosen = f2025 || f2024 || matching[matching.length - 1];
    return chosen?.formattedValue || chosen?.value || fallback;
  };

  const toBillion = (valStr?: string): number | undefined => {
    if (!valStr) return undefined;
    const n = parseFloat(valStr);
    return isNaN(n) ? undefined : Math.round(n / 100000000);
  };

  const csvRows: string[] = [];

  // Section 1: Report Overview
  csvRows.push('\uFEFF' + row(['[테마주 인사이트] 기업 종합 재무·시세·뉴스 분석 보고서']));
  csvRows.push(row(['항목', '내용', '비고']));
  csvRows.push(row(['분석 대상 기업', companyName, `종목코드: ${ticker} (${market})`]));
  csvRows.push(
    row([
      '데이터 구분',
      result.mode === 'live' ? '실시간 금융·공시 연동 데이터' : '시나리오 검증용 예시 데이터',
      `회계기준: 연결재무제표(CFS)`,
    ])
  );
  csvRows.push(
    row([
      '기준 시점',
      result.basicQuote?.localTradedAt || result.sources[0]?.sourceAsOf || '최근 결산 기준',
      `보고서 생성일시: ${new Date(result.createdAt).toLocaleString('ko-KR')}`,
    ])
  );
  if (result.summaryHeadline) {
    csvRows.push(row(['핵심 분석 요약', result.summaryHeadline, '']));
  }
  csvRows.push('');

  // Section 2: Key Valuation & Price Summary
  const closePriceStr = result.basicQuote?.closePrice
    ? `${result.basicQuote.closePrice}원`
    : getLatestFactFormatted('price', '-');
  const fluctStr = result.basicQuote?.fluctuationsRatio ? `${result.basicQuote.fluctuationsRatio}%` : '-';

  csvRows.push(row(['[1] 주가 및 핵심 밸류에이션 지표 요약']));
  csvRows.push(
    row([
      '현재 주가',
      '전일 대비 등락률',
      'PER (주가수익비율)',
      'PBR (주가순자산비율)',
      'ROE (자기자본이익률)',
      '부채비율',
      'EPS (주당순이익)',
      'BPS (주당순자산)',
    ])
  );
  csvRows.push(
    row([
      closePriceStr,
      fluctStr,
      getLatestFactFormatted('per'),
      getLatestFactFormatted('pbr'),
      getLatestFactFormatted('roe'),
      getLatestFactFormatted('debtRatio'),
      getLatestFactFormatted('eps'),
      getLatestFactFormatted('bps'),
    ])
  );
  csvRows.push('');

  // Section 3: Annual Financial Statements Table (Pivoted by Year)
  const annualPeriods = Array.from(new Set(annualFacts.filter((f) => f.metric !== 'price').map((f) => f.period))).sort();
  if (annualPeriods.length > 0) {
    csvRows.push(row(['[2] 연간 손익 및 재무 지표 추이 (연결 기준)']));
    csvRows.push(row(['계정 항목 (단위)', ...annualPeriods, '최근 전년 대비 증감(YoY)']));

    const annualMetrics: Array<{ key: string; label: string; isBillion?: boolean; suffix?: string }> = [
      { key: 'revenue', label: '매출액 (억 원)', isBillion: true },
      { key: 'operatingIncome', label: '영업이익 (억 원)', isBillion: true },
      { key: 'netIncome', label: '당기순이익 (억 원)', isBillion: true },
      { key: 'operatingMargin', label: '영업이익률 (%)', suffix: '%' },
      { key: 'costOfSalesRatio', label: '매출원가율 (%)', suffix: '%' },
      { key: 'roe', label: 'ROE (자기자본이익률, %)', suffix: '%' },
      { key: 'debtRatio', label: '부채비율 (%)', suffix: '%' },
      { key: 'per', label: 'PER (주가수익비율, 배)', suffix: '배' },
      { key: 'pbr', label: 'PBR (주가순자산비율, 배)', suffix: '배' },
      { key: 'eps', label: 'EPS (주당순이익, 원)', suffix: '원' },
      { key: 'bps', label: 'BPS (주당순자산, 원)', suffix: '원' },
    ];

    for (const m of annualMetrics) {
      const mFacts = annualFacts.filter((f) => f.metric === m.key);
      if (mFacts.length === 0) continue;

      const valuesByPeriod = annualPeriods.map((p) => {
        const found = mFacts.find((f) => f.period === p);
        if (!found) return '-';
        if (m.isBillion) {
          const b = toBillion(found.value);
          return b !== undefined ? b.toLocaleString() : found.formattedValue || found.value;
        }
        return found.formattedValue || (m.suffix ? `${found.value}${m.suffix}` : found.value);
      });

      // Compute YoY between last two available actual/consensus periods
      let yoyText = '-';
      if (annualPeriods.length >= 2) {
        const fPrev = mFacts.find((f) => f.period === annualPeriods[annualPeriods.length - 2]);
        const fCurr = mFacts.find((f) => f.period === annualPeriods[annualPeriods.length - 1]);
        if (fPrev && fCurr) {
          const vPrev = m.isBillion ? toBillion(fPrev.value) : parseFloat(fPrev.value);
          const vCurr = m.isBillion ? toBillion(fCurr.value) : parseFloat(fCurr.value);
          if (vPrev !== undefined && vCurr !== undefined && !isNaN(vPrev) && !isNaN(vCurr)) {
            if (m.isBillion && vPrev !== 0) {
              const diff = vCurr - vPrev;
              const pct = Math.round(((vCurr - vPrev) / Math.abs(vPrev)) * 1000) / 10;
              if (m.key === 'operatingIncome' && vPrev < 0 && vCurr > 0) {
                yoyText = `흑자 전환 (${diff > 0 ? '+' : ''}${diff.toLocaleString()}억 원)`;
              } else if (m.key === 'operatingIncome' && vPrev < 0 && vCurr < 0) {
                yoyText = `${Math.abs(vCurr) < Math.abs(vPrev) ? '적자 축소' : '적자 지속'} (${diff > 0 ? '+' : ''}${diff.toLocaleString()}억 원)`;
              } else {
                yoyText = `${pct >= 0 ? '+' : ''}${pct}% (${diff >= 0 ? '+' : ''}${diff.toLocaleString()}억 원)`;
              }
            } else if (m.suffix === '%') {
              const diffPt = Math.round((vCurr - vPrev) * 10) / 10;
              yoyText = `${diffPt >= 0 ? '+' : ''}${diffPt}%p`;
            }
          }
        }
      }

      csvRows.push(row([m.label, ...valuesByPeriod, yoyText]));
    }
    csvRows.push('');
  }

  // Section 4: Quarterly Financial Statements Table (Pivoted by Quarter)
  const quarterPeriods = Array.from(new Set(quarterFacts.map((f) => f.period))).sort();
  if (quarterPeriods.length > 0) {
    csvRows.push(row(['[3] 분기별 손익 및 재무 지표 추이 (연결 기준)']));
    csvRows.push(row(['계정 항목 (단위)', ...quarterPeriods, '최근 전분기 대비 증감(QoQ)']));

    const quarterMetrics: Array<{ key: string; label: string; isBillion?: boolean; suffix?: string }> = [
      { key: 'revenue', label: '분기 매출액 (억 원)', isBillion: true },
      { key: 'operatingIncome', label: '분기 영업이익 (억 원)', isBillion: true },
      { key: 'netIncome', label: '분기 당기순이익 (억 원)', isBillion: true },
      { key: 'operatingMargin', label: '분기 영업이익률 (%)', suffix: '%' },
      { key: 'roe', label: '분기 ROE (%)', suffix: '%' },
      { key: 'debtRatio', label: '분기 부채비율 (%)', suffix: '%' },
    ];

    for (const m of quarterMetrics) {
      const mFacts = quarterFacts.filter((f) => f.metric === m.key);
      if (mFacts.length === 0) continue;

      const valuesByQuarter = quarterPeriods.map((qp) => {
        const found = mFacts.find((f) => f.period === qp);
        if (!found) return '-';
        if (m.isBillion) {
          const b = toBillion(found.value);
          return b !== undefined ? b.toLocaleString() : found.formattedValue || found.value;
        }
        return found.formattedValue || (m.suffix ? `${found.value}${m.suffix}` : found.value);
      });

      let qoqText = '-';
      if (quarterPeriods.length >= 2) {
        const fPrev = mFacts.find((f) => f.period === quarterPeriods[quarterPeriods.length - 2]);
        const fCurr = mFacts.find((f) => f.period === quarterPeriods[quarterPeriods.length - 1]);
        if (fPrev && fCurr) {
          const vPrev = m.isBillion ? toBillion(fPrev.value) : parseFloat(fPrev.value);
          const vCurr = m.isBillion ? toBillion(fCurr.value) : parseFloat(fCurr.value);
          if (vPrev !== undefined && vCurr !== undefined && !isNaN(vPrev) && !isNaN(vCurr)) {
            if (m.isBillion && vPrev !== 0) {
              const diff = vCurr - vPrev;
              const pct = Math.round(((vCurr - vPrev) / Math.abs(vPrev)) * 1000) / 10;
              qoqText = `${pct >= 0 ? '+' : ''}${pct}% (${diff >= 0 ? '+' : ''}${diff.toLocaleString()}억 원)`;
            } else if (m.suffix === '%') {
              const diffPt = Math.round((vCurr - vPrev) * 10) / 10;
              qoqText = `${diffPt >= 0 ? '+' : ''}${diffPt}%p`;
            }
          }
        }
      }

      csvRows.push(row([m.label, ...valuesByQuarter, qoqText]));
    }
    csvRows.push('');
  }

  // Section 5: Stock Price & Volume Period Summary + Daily History
  if (result.chartPoints && result.chartPoints.length > 0) {
    const pts = result.chartPoints;
    csvRows.push(row(['[4] 기간별 주가 및 거래량 변동 요약 (1개월 / 3개월 / 1년 / 전체)']));
    csvRows.push(
      row([
        '기간 구분',
        '거래일수',
        '시작일',
        '종료일',
        '시작 종가(원)',
        '종료 종가(원)',
        '기간 수익률(%)',
        '기간 최고가(원)',
        '기간 최저가(원)',
        '일평균 거래량(주)',
      ])
    );

    const periodDefs = [
      { label: '최근 1개월', count: 22 },
      { label: '최근 3개월', count: 66 },
      { label: '최근 1년', count: 250 },
      { label: '전체 조회 기간', count: pts.length },
    ];

    for (const pd of periodDefs) {
      const slice = pts.slice(Math.max(0, pts.length - pd.count));
      if (slice.length === 0) continue;
      const startP = slice[0].close;
      const endP = slice[slice.length - 1].close;
      const pct = startP > 0 ? Math.round(((endP - startP) / startP) * 1000) / 10 : 0;
      let high = startP;
      let low = startP;
      let volSum = 0;
      for (const s of slice) {
        if (s.close > high) high = s.close;
        if (s.close < low) low = s.close;
        volSum += s.volume;
      }
      const avgVol = Math.round(volSum / slice.length);
      csvRows.push(
        row([
          pd.label,
          `${slice.length}거래일`,
          slice[0].date,
          slice[slice.length - 1].date,
          startP.toLocaleString(),
          endP.toLocaleString(),
          `${pct >= 0 ? '+' : ''}${pct}%`,
          high.toLocaleString(),
          low.toLocaleString(),
          avgVol.toLocaleString(),
        ])
      );
    }
    csvRows.push('');

    // Recent 60 trading days daily series
    const recent60 = pts.slice(Math.max(0, pts.length - 60)).slice().reverse();
    csvRows.push(row(['[5] 최근 일별 주가 및 거래량 시계열 내역 (최근 60거래일 기준, 최신순)']));
    csvRows.push(row(['거래일자', '종가(원)', '전일대비 등락폭(원)', '전일대비 등락률(%)', '거래량(주)']));
    for (let i = 0; i < recent60.length; i++) {
      const curr = recent60[i];
      const prev = recent60[i + 1];
      const diff = prev ? curr.close - prev.close : 0;
      const diffPct = prev && prev.close > 0 ? Math.round(((curr.close - prev.close) / prev.close) * 10000) / 100 : 0;
      csvRows.push(
        row([
          curr.date,
          curr.close.toLocaleString(),
          prev ? `${diff >= 0 ? '+' : ''}${diff.toLocaleString()}` : '-',
          prev ? `${diffPct >= 0 ? '+' : ''}${diffPct}%` : '-',
          curr.volume.toLocaleString(),
        ])
      );
    }
    csvRows.push('');
  }

  // Section 6: Company Comparison (if present)
  if (result.comparison) {
    csvRows.push(
      row([
        `[비교 분석] ${result.comparison.company1.name} vs ${result.comparison.company2.name}`,
      ])
    );
    csvRows.push(
      row(['비교 항목', result.comparison.company1.name, result.comparison.company2.name])
    );
    for (const mr of result.comparison.metricRows) {
      csvRows.push(row([mr.label, mr.company1Value, mr.company2Value]));
    }
    csvRows.push(row(['성장 폭 평가', result.comparison.growthVerdict, '']));
    csvRows.push(row(['현재 규모 평가', result.comparison.scaleVerdict, '']));
    csvRows.push('');
  }

  // Section 7: News & Disclosures with Article URLs
  csvRows.push(row(['[주요 뉴스·공시 및 출처 원문 목록]']));
  csvRows.push(row(['순번', '발행일자', '언론사/출처', '제목', '핵심 요약 내용', '원문 링크(URL)']));
  if (result.news.length > 0) {
    result.news.forEach((n, idx) => {
      csvRows.push(
        row([
          idx + 1,
          n.publishedAt,
          n.source,
          n.title,
          n.snippet,
          n.articleUrl || '내부 시나리오 검증 자료 (외부 URL 없음)',
        ])
      );
    });
  } else {
    csvRows.push(row(['-', '-', '-', '등록된 최근 뉴스 내역이 없습니다.', '-', '-']));
  }

  const filename = encodeURIComponent(`${companyName}_종합금융분석보고서_${result.resultId}.csv`);
  res.setHeader('Content-Type', 'text/csv; charset=utf-8');
  res.setHeader(
    'Content-Disposition',
    `attachment; filename="${filename}"; filename*=UTF-8''${filename}`
  );
  res.send(csvRows.join('\r\n'));
});

