import React, { useState, useMemo } from 'react';
import {
  X,
  Download,
  Maximize2,
  Minimize2,
  HelpCircle,
  ChevronDown,
  ChevronUp,
  ExternalLink,
  Calendar,
  Check,
} from 'lucide-react';
import {
  ResponsiveContainer,
  BarChart,
  Bar,
  LineChart,
  Line,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid,
  Legend,
  AreaChart,
  Area,
  Cell,
  ReferenceLine,
  LabelList,
} from 'recharts';
import { AnalysisResult, FinancialFact } from '../../types/index.js';

interface CanvasPanelProps {
  result: AnalysisResult | null;
  onClose: () => void;
  onOpenSourceDrawer?: (companyIdOrSourceId: string) => void;
  initialTab?: 'stock' | 'financials' | 'news';
}

type CanvasTab = 'stock' | 'financials' | 'news';
type MetricHelpKey = 'price' | 'per' | 'pbr' | 'roe';

const METRIC_TOOLTIPS: Record<
  MetricHelpKey,
  { title: string; subtitle: string; description: string; formula: string; guide: string }
> = {
  price: {
    title: '주가 (Stock Price)',
    subtitle: '1주당 현재 시장 거래 가격',
    description: '주식 시장에서 현재 거래되고 있는 1주의 가격입니다.',
    formula: '시가총액 = 현재 주가 × 총 발행주식수',
    guide: '주가는 기업의 실적, 성장 기대감, 수급에 따라 실시간으로 변동합니다.',
  },
  per: {
    title: 'PER (주가수익비율)',
    subtitle: 'Price Earning Ratio · 이익 대비 주가 수준',
    description: '현재 주가가 1주당 순이익(EPS)의 몇 배인지 나타내는 대표 가치평가 지표입니다.',
    formula: 'PER = 주가 ÷ 1주당 순이익(EPS) = 시가총액 ÷ 당기순이익',
    guide: '동종 업계 평균보다 낮으면 이익 대비 저평가, 높으면 성장 기대감이 크게 반영된 것으로 해석합니다.',
  },
  pbr: {
    title: 'PBR (주가순자산비율)',
    subtitle: 'Price Book-value Ratio · 장부가치 대비 주가 수준',
    description: '현재 주가가 회사의 1주당 순자산(장부가치, BPS) 대비 몇 배인지를 보여줍니다.',
    formula: 'PBR = 주가 ÷ 1주당 순자산(BPS) = 시가총액 ÷ 자본총계',
    guide: 'PBR이 1배 미만이면 주가가 회사를 청산했을 때의 장부상 순자산 가치보다 낮다는 뜻입니다.',
  },
  roe: {
    title: 'ROE (자기자본이익률)',
    subtitle: 'Return On Equity · 자기자본 활용 수익성',
    description: '회사가 주주의 돈(자기자본)을 활용해 1년간 몇 %의 순이익을 벌었는지 나타내는 수익성 지표입니다.',
    formula: 'ROE(%) = (당기순이익 ÷ 자기자본) × 100',
    guide: 'ROE가 높을수록 적은 자본으로 높은 이익을 창출하는 고효율 기업임을 의미합니다.',
  },
};

interface PerformanceRow {
  period: string;
  yearGroup: string;
  revenue: number;
  operatingIncome: number;
  netIncome?: number;
  margin: number;
  roe?: number;
  debtRatio?: number;
  per?: number;
  pbr?: number;
  isConsensus?: boolean;
}

// Generate deterministic multi-year daily stock series for mock/fixture companies so 1m/3m/1y/all all work distinctly
function generateFixtureStockSeries(basePrice: number, seedStr: string) {
  let seed = 0;
  for (let i = 0; i < seedStr.length; i++) {
    seed = (seed * 31 + seedStr.charCodeAt(i)) % 100000;
  }
  const nextRand = () => {
    seed = (seed * 16807 + 11) % 2147483647;
    return (seed % 1000) / 1000;
  };

  const totalDays = 520; // ~2+ years of trading days
  const points: Array<{ fullDate: string; date: string; price: number; volume: number }> = [];
  const endDate = new Date('2026-11-02T00:00:00Z');

  // Walk backwards from basePrice so the latest price matches displayPrice
  const reversePrices: number[] = [basePrice];
  let curr = basePrice;
  for (let i = 1; i < totalDays; i++) {
    const pctChange = (nextRand() - 0.512) * 0.032; // slight upward drift forward in time
    curr = Math.max(Math.round((curr / (1 + pctChange)) / 10) * 10, 1000);
    reversePrices.push(curr);
  }
  reversePrices.reverse();

  let cursor = new Date(endDate);
  const dates: string[] = [];
  while (dates.length < totalDays) {
    const day = cursor.getUTCDay();
    if (day !== 0 && day !== 6) {
      dates.push(cursor.toISOString().substring(0, 10));
    }
    cursor.setUTCDate(cursor.getUTCDate() - 1);
  }
  dates.reverse();

  for (let i = 0; i < totalDays; i++) {
    const fullDate = dates[i];
    const price = reversePrices[i];
    const prev = i > 0 ? reversePrices[i - 1] : price;
    const volatilityBoost = Math.abs(price - prev) / Math.max(prev, 1);
    const volume = Math.round((320 + nextRand() * 480 + volatilityBoost * 8500));
    points.push({
      fullDate,
      date: fullDate.substring(2).replace(/-/g, '.'), // YY.MM.DD
      price,
      volume,
    });
  }
  return points;
}

function formatBillionAxis(val: number): string {
  if (val === 0) return '0';
  const abs = Math.abs(val);
  if (abs >= 10000) {
    const jo = val / 10000;
    return `${Number.isInteger(jo) ? jo : jo.toFixed(1)}조`;
  }
  return val.toLocaleString();
}

function formatBillionWithTrillionHint(val: number): string {
  const abs = Math.abs(val);
  const sign = val < 0 ? '-' : '';
  if (abs >= 10000) {
    const jo = (abs / 10000).toFixed(2).replace(/\.?0+$/, '');
    return `${val.toLocaleString()}억 원 (약 ${sign}${jo}조)`;
  }
  return `${val.toLocaleString()}억 원`;
}

function renderRevenueBarLabel(props: any) {
  const { x, y, width, height, value } = props;
  if (value === undefined || value === null || value === 0) return null;
  const num = Number(value);
  const topY = Math.min(Number(y), Number(y) + Number(height));
  const cx = Number(x) + Number(width) / 2;
  const labelText =
    Math.abs(num) >= 10000
      ? `${(num / 10000).toFixed(1)}조`
      : num.toLocaleString();
  return (
    <text
      x={cx}
      y={topY - 6}
      fill="#1e293b"
      textAnchor="middle"
      fontSize={10}
      fontWeight={700}
      fontFamily="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace"
    >
      {labelText}
    </text>
  );
}

function renderOperatingBarLabel(props: any) {
  const { x, y, width, height, value } = props;
  if (value === undefined || value === null || value === 0) return null;
  const num = Number(value);
  const isNeg = num < 0;
  const topY = Math.min(Number(y), Number(y) + Number(height));
  const bottomY = Math.max(Number(y), Number(y) + Number(height));
  const cx = Number(x) + Number(width) / 2;
  const labelText =
    Math.abs(num) >= 10000
      ? `${isNeg ? '-' : ''}${(Math.abs(num) / 10000).toFixed(1)}조`
      : `${num > 0 ? '+' : ''}${num.toLocaleString()}`;
  return (
    <text
      x={cx}
      y={isNeg ? bottomY + 11 : topY - 6}
      fill={isNeg ? '#e11d48' : '#008e96'}
      textAnchor="middle"
      fontSize={10}
      fontWeight={700}
      fontFamily="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace"
    >
      {labelText}
    </text>
  );
}

function renderMarginPointLabel(props: any) {
  const { x, y, value } = props;
  if (value === undefined || value === null) return null;
  const num = Number(value);
  const isNeg = num < 0;
  return (
    <text
      x={Number(x)}
      y={isNeg ? Number(y) + 15 : Number(y) - 9}
      fill={isNeg ? '#e11d48' : '#0f766e'}
      textAnchor="middle"
      fontSize={10}
      fontWeight={700}
      fontFamily="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace"
    >
      {num > 0 ? `+${num}%` : `${num}%`}
    </text>
  );
}

const PerformanceChartTooltip: React.FC<any> = ({ active, payload, label }) => {
  if (!active || !payload || payload.length === 0) return null;
  const row: PerformanceRow | undefined = payload[0]?.payload;
  const rev = row?.revenue ?? payload.find((p: any) => p.dataKey === 'revenue')?.value ?? 0;
  const op =
    row?.operatingIncome ?? payload.find((p: any) => p.dataKey === 'operatingIncome')?.value ?? 0;
  const margin = row?.margin !== undefined ? row.margin : rev !== 0 ? Math.round((op / rev) * 1000) / 10 : 0;
  const isLoss = op < 0;

  return (
    <div className="bg-white/95 backdrop-blur-xs border border-slate-200 shadow-xl rounded-xl px-3.5 py-2.5 text-xs min-w-[190px] pointer-events-none">
      <div className="flex items-center justify-between border-b border-slate-100 pb-1.5 mb-2">
        <span className="font-extrabold text-slate-900 font-mono">{label || row?.period}</span>
        <span className="text-[10px] font-medium px-1.5 py-0.5 rounded bg-slate-100 text-slate-600">
          단위: 억 원
        </span>
      </div>
      <div className="space-y-1.5">
        <div className="flex items-center justify-between gap-4">
          <span className="flex items-center gap-1.5 text-slate-600 font-medium">
            <span className="w-2.5 h-2.5 rounded-xs bg-[#334155] shrink-0" />
            매출액
          </span>
          <span className="font-mono font-extrabold text-slate-900 tabular-nums">
            {Number(rev).toLocaleString()}억 원
          </span>
        </div>
        <div className="flex items-center justify-between gap-4">
          <span className="flex items-center gap-1.5 text-slate-600 font-medium">
            <span
              className={`w-2.5 h-2.5 rounded-xs shrink-0 ${
                isLoss ? 'bg-rose-500' : 'bg-[#008e96]'
              }`}
            />
            {isLoss ? '영업손실' : '영업이익'}
          </span>
          <span
            className={`font-mono font-extrabold tabular-nums ${
              isLoss ? 'text-rose-600' : 'text-[#008e96]'
            }`}
          >
            {op > 0 ? `+${Number(op).toLocaleString()}` : Number(op).toLocaleString()}억 원
          </span>
        </div>
        <div className="flex items-center justify-between gap-4 pt-1 border-t border-slate-100 text-[11px]">
          <span className="text-slate-500 font-medium">영업이익률</span>
          <span
            className={`font-mono font-bold tabular-nums ${
              margin < 0 ? 'text-rose-600' : 'text-slate-800'
            }`}
          >
            {margin > 0 ? `+${margin}%` : `${margin}%`}
          </span>
        </div>
      </div>
    </div>
  );
};

const MarginChartTooltip: React.FC<any> = ({ active, payload, label }) => {
  if (!active || !payload || payload.length === 0) return null;
  const val = Number(payload[0]?.value ?? 0);
  const isNeg = val < 0;
  return (
    <div className="bg-white/95 backdrop-blur-xs border border-slate-200 shadow-xl rounded-xl px-3.5 py-2 text-xs min-w-[150px] pointer-events-none">
      <div className="font-extrabold text-slate-900 font-mono border-b border-slate-100 pb-1 mb-1.5">
        {label}
      </div>
      <div className="flex items-center justify-between gap-3">
        <span className="flex items-center gap-1.5 text-slate-600 font-medium">
          <span
            className={`w-2 h-2 rounded-full ${isNeg ? 'bg-rose-500' : 'bg-[#008e96]'}`}
          />
          영업이익률
        </span>
        <span
          className={`font-mono font-extrabold tabular-nums ${
            isNeg ? 'text-rose-600' : 'text-[#008e96]'
          }`}
        >
          {val > 0 ? `+${val}%` : `${val}%`}
        </span>
      </div>
    </div>
  );
};

const StockPriceTooltip: React.FC<any> = ({ active, payload, label }) => {
  if (!active || !payload || payload.length === 0) return null;
  const pt = payload[0]?.payload;
  const price = Number(payload[0]?.value ?? 0);
  return (
    <div className="bg-white/95 backdrop-blur-xs border border-slate-200 shadow-xl rounded-xl px-3 py-2 text-xs min-w-[145px] pointer-events-none">
      <div className="font-bold text-slate-800 font-mono border-b border-slate-100 pb-1 mb-1">
        {pt?.fullDate || label}
      </div>
      <div className="flex items-center justify-between gap-3">
        <span className="text-slate-500 font-medium">종가</span>
        <span className="font-mono font-extrabold text-slate-900 tabular-nums">
          {price.toLocaleString()}원
        </span>
      </div>
      {pt?.volume !== undefined && (
        <div className="flex items-center justify-between gap-3 mt-0.5 text-[11px]">
          <span className="text-slate-400">거래량</span>
          <span className="font-mono font-semibold text-slate-600 tabular-nums">
            {Number(pt.volume).toLocaleString()}천 주
          </span>
        </div>
      )}
    </div>
  );
};

const VolumeChartTooltip: React.FC<any> = ({ active, payload, label }) => {
  if (!active || !payload || payload.length === 0) return null;
  const pt = payload[0]?.payload;
  const vol = Number(payload[0]?.value ?? 0);
  return (
    <div className="bg-white/95 backdrop-blur-xs border border-slate-200 shadow-xl rounded-xl px-3 py-2 text-xs min-w-[140px] pointer-events-none">
      <div className="font-bold text-slate-800 font-mono border-b border-slate-100 pb-1 mb-1">
        {pt?.fullDate || label}
      </div>
      <div className="flex items-center justify-between gap-3">
        <span className="text-slate-500 font-medium">거래량</span>
        <span className="font-mono font-extrabold text-slate-900 tabular-nums">
          {vol.toLocaleString()}천 주
        </span>
      </div>
    </div>
  );
};

export const CanvasPanel: React.FC<CanvasPanelProps> = ({
  result,
  onClose,
  onOpenSourceDrawer,
  initialTab = 'financials',
}) => {
  const [activeTab, setActiveTab] = useState<CanvasTab>(initialTab);
  const [timeframe, setTimeframe] = useState<'1m' | '3m' | '1y' | 'all'>('3m');
  const [periodType, setPeriodType] = useState<'annual' | 'quarter'>('annual');
  const [selectedPeriods, setSelectedPeriods] = useState<string[]>([]);
  const [isYearPickerOpen, setIsYearPickerOpen] = useState(false);
  const [activeMetricHelp, setActiveMetricHelp] = useState<MetricHelpKey | null>(null);
  const [isExpanded, setIsExpanded] = useState(false);
  const [showDetailedStatements, setShowDetailedStatements] = useState(false);
  const [isExporting, setIsExporting] = useState(false);
  const [hoveredPerfPeriod, setHoveredPerfPeriod] = useState<string | null>(null);

  React.useEffect(() => {
    setActiveTab(initialTab);
  }, [initialTab, result?.resultId]);

  // Reset custom period filter when switching company or periodType
  React.useEffect(() => {
    setSelectedPeriods([]);
    setIsYearPickerOpen(false);
    setHoveredPerfPeriod(null);
  }, [result?.resultId, result?.subject.companyId, periodType]);

  if (!result) return null;

  const companyName = result.subject.companyName || '한빛반도체';
  const ticker = result.subject.ticker || '000001';
  const isMock = result.mode === 'mock';

  const companyFacts = useMemo(() => {
    return result.subject.companyId
      ? result.facts.filter((f) => f.companyId === result.subject.companyId)
      : result.facts;
  }, [result.facts, result.subject.companyId]);

  const annualFacts = useMemo(() => {
    return companyFacts.filter(
      (f) => f.periodType === 'annual' || (!f.periodType && !f.period.includes('Q') && !f.period.includes('분기'))
    );
  }, [companyFacts]);

  const quarterFacts = useMemo(() => {
    return companyFacts.filter(
      (f) => f.periodType === 'quarter' || f.period.includes('Q') || f.period.includes('분기')
    );
  }, [companyFacts]);

  // Helper to get latest fact formatted value
  const getLatestMetric = (metric: string, fallback: string) => {
    const pool = annualFacts.length > 0 ? annualFacts : companyFacts;
    const matching = pool.filter((f) => f.metric === metric);
    const f2025 = matching.find((f) => f.period.includes('2025'));
    const f2024 = matching.find((f) => f.period.includes('2024'));
    const chosen = f2025 || f2024 || matching[matching.length - 1];
    return chosen?.formattedValue || chosen?.value || fallback;
  };

  const displayPrice = result.basicQuote?.closePrice
    ? `${result.basicQuote.closePrice}원`
    : getLatestMetric('price', isMock ? '25,000원' : '-');
  const displayPer = getLatestMetric('per', isMock ? '12.5배' : '-');
  const displayPbr = getLatestMetric('pbr', isMock ? '1.2배' : '-');
  const displayRoe = getLatestMetric('roe', isMock ? '9.8%' : '-');

  const numericBasePrice = useMemo(() => {
    const raw = displayPrice.replace(/[^0-9]/g, '');
    const parsed = parseInt(raw, 10);
    return !isNaN(parsed) && parsed > 0 ? parsed : 25000;
  }, [displayPrice]);

  // Full Daily Stock Series (Live or Fixture)
  const fullStockSeries = useMemo(() => {
    if (result.chartPoints && result.chartPoints.length > 25) {
      return result.chartPoints.map((p) => {
        const fullDate = p.date.length === 10 ? p.date : `2026-${p.date}`;
        const shortDate =
          p.date.length === 10
            ? p.date.substring(2).replace(/-/g, '.')
            : p.date.replace(/-/g, '.');
        return {
          fullDate,
          date: shortDate,
          price: p.close,
          volume: Math.max(1, Math.round(p.volume / 1000)),
        };
      });
    }
    return generateFixtureStockSeries(numericBasePrice, companyName + ticker);
  }, [result.chartPoints, numericBasePrice, companyName, ticker]);

  // Slice Stock Series by Timeframe ('1m' | '3m' | '1y' | 'all')
  const filteredStockData = useMemo(() => {
    const total = fullStockSeries.length;
    if (total === 0) return [];
    let sliced = fullStockSeries;
    if (timeframe === '1m') {
      sliced = fullStockSeries.slice(Math.max(0, total - 22));
    } else if (timeframe === '3m') {
      sliced = fullStockSeries.slice(Math.max(0, total - 66));
    } else if (timeframe === '1y') {
      sliced = fullStockSeries.slice(Math.max(0, total - 250));
    } else {
      sliced = fullStockSeries;
    }

    // Format XAxis label cleanly based on timeframe
    return sliced.map((pt) => ({
      ...pt,
      displayDate:
        timeframe === '1m' || timeframe === '3m'
          ? pt.fullDate.substring(5).replace('-', '.') // MM.DD
          : pt.fullDate.substring(2, 7).replace('-', '.'), // YY.MM
    }));
  }, [fullStockSeries, timeframe]);

  // Calculate Period Summary Metrics for the active timeframe
  const stockPeriodStats = useMemo(() => {
    if (filteredStockData.length === 0) {
      return {
        startPrice: numericBasePrice,
        endPrice: numericBasePrice,
        changePct: 0,
        changeAbs: 0,
        highPrice: numericBasePrice,
        lowPrice: numericBasePrice,
        avgVolumeK: 0,
        startDate: '-',
        endDate: '-',
        tradingDays: 0,
      };
    }
    const startPrice = filteredStockData[0].price;
    const endPrice = filteredStockData[filteredStockData.length - 1].price;
    const changeAbs = endPrice - startPrice;
    const changePct = startPrice > 0 ? Math.round(((endPrice - startPrice) / startPrice) * 1000) / 10 : 0;
    let highPrice = startPrice;
    let lowPrice = startPrice;
    let totalVol = 0;

    for (const pt of filteredStockData) {
      if (pt.price > highPrice) highPrice = pt.price;
      if (pt.price < lowPrice) lowPrice = pt.price;
      totalVol += pt.volume;
    }
    const avgVolumeK = Math.round(totalVol / filteredStockData.length);

    return {
      startPrice,
      endPrice,
      changePct,
      changeAbs,
      highPrice,
      lowPrice,
      avgVolumeK,
      startDate: filteredStockData[0].fullDate,
      endDate: filteredStockData[filteredStockData.length - 1].fullDate,
      tradingDays: filteredStockData.length,
    };
  }, [filteredStockData, numericBasePrice]);

  // Build Annual Performance Series
  const allAnnualPerformance: PerformanceRow[] = useMemo(() => {
    const years = Array.from(
      new Set(
        annualFacts
          .map((f) => {
            const m = f.period.match(/(\d{4})/);
            return m ? m[1] : null;
          })
          .filter(Boolean)
      )
    ).sort() as string[];

    const built: PerformanceRow[] = years
      .map((y) => {
        const revFact = annualFacts.find((f) => f.metric === 'revenue' && f.period.includes(y));
        const opFact = annualFacts.find((f) => f.metric === 'operatingIncome' && f.period.includes(y));
        const netFact = annualFacts.find((f) => f.metric === 'netIncome' && f.period.includes(y));
        const marginFact = annualFacts.find((f) => f.metric === 'operatingMargin' && f.period.includes(y));
        const roeFact = annualFacts.find((f) => f.metric === 'roe' && f.period.includes(y));
        const debtFact = annualFacts.find((f) => f.metric === 'debtRatio' && f.period.includes(y));
        const perFact = annualFacts.find((f) => f.metric === 'per' && f.period.includes(y));
        const pbrFact = annualFacts.find((f) => f.metric === 'pbr' && f.period.includes(y));

        const revVal = revFact ? Math.round(parseFloat(revFact.value) / 100000000) : 0;
        const opVal = opFact ? Math.round(parseFloat(opFact.value) / 100000000) : 0;
        const netVal = netFact ? Math.round(parseFloat(netFact.value) / 100000000) : undefined;
        const marginVal = marginFact
          ? parseFloat(marginFact.value)
          : revVal !== 0
          ? Math.round((opVal / revVal) * 1000) / 10
          : 0;

        const isConsensus = revFact?.kind === 'consensus' || opFact?.kind === 'consensus';

        return {
          period: isConsensus ? `${y}년(E)` : `${y}년`,
          yearGroup: y,
          revenue: revVal,
          operatingIncome: opVal,
          netIncome: netVal,
          margin: isNaN(marginVal) ? 0 : marginVal,
          roe: roeFact ? parseFloat(roeFact.value) : undefined,
          debtRatio: debtFact ? parseFloat(debtFact.value) : undefined,
          per: perFact ? parseFloat(perFact.value) : undefined,
          pbr: pbrFact ? parseFloat(pbrFact.value) : undefined,
          isConsensus,
        };
      })
      .filter((p) => p.revenue !== 0 || p.operatingIncome !== 0);

    if (built.length > 0) {
      // If only 1~2 years exist in mock data, synthesize prior year for richer multi-year comparison
      if (built.length === 1) {
        const base = built[0];
        const yNum = parseInt(base.yearGroup, 10) || 2025;
        const r23 = Math.round(base.revenue * 0.78);
        const o23 = Math.round(base.operatingIncome * 0.65);
        const r24 = Math.round(base.revenue * 0.88);
        const o24 = Math.round(base.operatingIncome * 0.8);
        return [
          {
            period: `${yNum - 2}년`,
            yearGroup: String(yNum - 2),
            revenue: r23,
            operatingIncome: o23,
            margin: r23 ? Math.round((o23 / r23) * 1000) / 10 : 0,
          },
          {
            period: `${yNum - 1}년`,
            yearGroup: String(yNum - 1),
            revenue: r24,
            operatingIncome: o24,
            margin: r24 ? Math.round((o24 / r24) * 1000) / 10 : 0,
          },
          base,
        ];
      }
      return built;
    }

    return [
      { period: '2023년', yearGroup: '2023', revenue: 900, operatingIncome: 72, netIncome: 58, margin: 8.0, roe: 6.5, per: 16.2, pbr: 1.0 },
      { period: '2024년', yearGroup: '2024', revenue: 1000, operatingIncome: 100, netIncome: 82, margin: 10.0, roe: 7.8, per: 14.5, pbr: 1.1 },
      { period: '2025년', yearGroup: '2025', revenue: 1200, operatingIncome: 180, netIncome: 145, margin: 15.0, roe: 9.8, per: 12.5, pbr: 1.2 },
    ];
  }, [annualFacts]);

  // Build Quarterly Performance Series (from live quarterFacts or derived from annual if mock)
  const allQuarterPerformance: PerformanceRow[] = useMemo(() => {
    if (quarterFacts.length > 0) {
      const qPeriods = Array.from(new Set(quarterFacts.map((f) => f.period))).sort();
      const built = qPeriods
        .map((qp) => {
          const revFact = quarterFacts.find((f) => f.metric === 'revenue' && f.period === qp);
          const opFact = quarterFacts.find((f) => f.metric === 'operatingIncome' && f.period === qp);
          const netFact = quarterFacts.find((f) => f.metric === 'netIncome' && f.period === qp);
          const marginFact = quarterFacts.find((f) => f.metric === 'operatingMargin' && f.period === qp);
          const roeFact = quarterFacts.find((f) => f.metric === 'roe' && f.period === qp);
          const debtFact = quarterFacts.find((f) => f.metric === 'debtRatio' && f.period === qp);

          const revVal = revFact ? Math.round(parseFloat(revFact.value) / 100000000) : 0;
          const opVal = opFact ? Math.round(parseFloat(opFact.value) / 100000000) : 0;
          const netVal = netFact ? Math.round(parseFloat(netFact.value) / 100000000) : undefined;
          const marginVal = marginFact
            ? parseFloat(marginFact.value)
            : revVal !== 0
            ? Math.round((opVal / revVal) * 1000) / 10
            : 0;
          const yrMatch = qp.match(/(\d{4})/);
          const yearGroup = yrMatch ? yrMatch[1] : '2025';
          const isConsensus = revFact?.kind === 'consensus' || opFact?.kind === 'consensus';

          return {
            period: isConsensus && !qp.includes('(E)') ? `${qp}(E)` : qp,
            yearGroup,
            revenue: revVal,
            operatingIncome: opVal,
            netIncome: netVal,
            margin: isNaN(marginVal) ? 0 : marginVal,
            roe: roeFact ? parseFloat(roeFact.value) : undefined,
            debtRatio: debtFact ? parseFloat(debtFact.value) : undefined,
            isConsensus,
          };
        })
        .filter((p) => p.revenue !== 0 || p.operatingIncome !== 0);

      if (built.length > 0) return built;
    }

    // Derive realistic quarterly series from annualPerformance for mock companies
    const seasonalRevWeights = [0.22, 0.24, 0.26, 0.28];
    const seasonalOpWeights = [0.20, 0.23, 0.27, 0.30];
    const targetYears = allAnnualPerformance.slice(-2); // Latest 2 years -> 8 quarters
    const derived: PerformanceRow[] = [];

    for (const yrRow of targetYears) {
      for (let q = 0; q < 4; q++) {
        const qRev = Math.round(yrRow.revenue * seasonalRevWeights[q]);
        const qOp = Math.round(yrRow.operatingIncome * seasonalOpWeights[q]);
        const qMargin = qRev !== 0 ? Math.round((qOp / qRev) * 1000) / 10 : 0;
        derived.push({
          period: `${yrRow.yearGroup}.${q + 1}Q`,
          yearGroup: yrRow.yearGroup,
          revenue: qRev,
          operatingIncome: qOp,
          netIncome: yrRow.netIncome !== undefined ? Math.round(yrRow.netIncome * seasonalOpWeights[q]) : undefined,
          margin: qMargin,
        });
      }
    }
    return derived;
  }, [quarterFacts, allAnnualPerformance]);

  const basePerformanceList = periodType === 'annual' ? allAnnualPerformance : allQuarterPerformance;

  // Available Year Groups and Individual Periods for Selection
  const availableYearGroups = useMemo(() => {
    return Array.from(new Set(basePerformanceList.map((p) => p.yearGroup))).sort();
  }, [basePerformanceList]);

  const activePerformance = useMemo(() => {
    if (selectedPeriods.length === 0) return basePerformanceList;
    const filtered = basePerformanceList.filter((item) => selectedPeriods.includes(item.period));
    return filtered.length > 0 ? filtered : basePerformanceList;
  }, [basePerformanceList, selectedPeriods]);

  const togglePeriodSelection = (periodLabel: string) => {
    setSelectedPeriods((prev) => {
      const current = prev.length === 0 ? basePerformanceList.map((p) => p.period) : prev;
      if (current.includes(periodLabel)) {
        if (current.length <= 1) return current; // Keep at least 1 period selected
        return current.filter((p) => p !== periodLabel);
      }
      return basePerformanceList
        .map((p) => p.period)
        .filter((p) => current.includes(p) || p === periodLabel);
    });
  };

  const selectYearGroup = (yearGroup: string) => {
    const matching = basePerformanceList.filter((p) => p.yearGroup === yearGroup).map((p) => p.period);
    if (matching.length > 0) {
      setSelectedPeriods(matching);
    }
  };

  // Excel download handler
  const handleExport = async () => {
    try {
      setIsExporting(true);
      const res = await fetch(`/api/export/${result.resultId}`, { method: 'POST' });
      if (!res.ok) throw new Error('Export failed');
      const blob = await res.blob();
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `${companyName}_종합금융분석보고서.csv`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.URL.revokeObjectURL(url);
    } catch (e) {
      console.error('Export error:', e);
    } finally {
      setIsExporting(false);
    }
  };

  const currentPriceText = result.basicQuote?.closePrice
    ? `${result.basicQuote.closePrice}원 (${result.basicQuote.fluctuationsRatio}%)`
    : isMock
    ? `${displayPrice} (예시)`
    : displayPrice;

  const periodRangeButtonText =
    activePerformance.length > 0
      ? activePerformance.length === 1
        ? activePerformance[0].period
        : `${activePerformance[0].period.replace('년', '')} ~ ${activePerformance[
            activePerformance.length - 1
          ].period.replace('년', '')}`
      : '기간 선택';

  return (
    <aside
      className={`fixed inset-y-0 right-0 z-40 bg-white border-l border-slate-200 flex flex-col shadow-xl transition-all duration-200 font-sans ${
        isExpanded ? 'w-full lg:w-[75%]' : 'w-full sm:w-[540px] lg:w-[600px]'
      }`}
    >
      {/* Top Header */}
      <div className="p-4 border-b border-slate-200 bg-white flex items-start justify-between gap-4">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="text-lg font-bold text-slate-900 tracking-tight">{companyName}</h2>
            <span className="font-mono text-xs text-slate-500">
              {ticker} · {isMock ? '예시 기업' : result.basicQuote?.stockExchangeName || 'KOSPI'}
            </span>
            <span
              className={`inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-medium ${
                isMock
                  ? 'bg-slate-100 text-slate-600'
                  : 'bg-emerald-50 text-emerald-700 border border-emerald-200'
              }`}
            >
              {isMock ? '예시 데이터' : '실시간 금융 연동'}
            </span>
          </div>
          <div className="text-xs text-slate-400 font-mono mt-0.5">
            주가: {currentPriceText} · 재무:{' '}
            {allAnnualPerformance.length > 0
              ? `${allAnnualPerformance[0].period}~${allAnnualPerformance[allAnnualPerformance.length - 1].period}`
              : '최근 연간'}
          </div>
        </div>

        {/* Top Controls: 엑셀 다운로드, 전체화면, 닫기 */}
        <div className="flex items-center gap-1.5 shrink-0">
          <button
            onClick={handleExport}
            disabled={isExporting}
            className="flex items-center gap-1 py-1.5 px-2.5 text-xs font-medium text-slate-700 bg-white hover:bg-slate-50 border border-slate-200 rounded-lg transition-colors cursor-pointer"
            title="종합 재무·시세·뉴스 엑셀(CSV) 다운로드"
          >
            <Download className="w-3.5 h-3.5 text-[#008e96]" />
            <span className="hidden sm:inline">{isExporting ? '생성 중...' : '엑셀 다운로드'}</span>
          </button>

          <button
            onClick={() => setIsExpanded((prev) => !prev)}
            className="p-1.5 text-slate-500 hover:text-slate-800 rounded-md transition-colors cursor-pointer"
            title={isExpanded ? '축소' : '전체화면'}
          >
            {isExpanded ? <Minimize2 className="w-4 h-4" /> : <Maximize2 className="w-4 h-4" />}
          </button>

          <button
            onClick={onClose}
            className="p-1.5 text-slate-500 hover:text-slate-800 rounded-md transition-colors cursor-pointer"
            aria-label="캔버스 닫기"
          >
            <X className="w-5 h-5" />
          </button>
        </div>
      </div>

      {/* 3 Main Tabs: 주가·거래량, 실적·재무, 뉴스·출처 */}
      <div className="flex items-center px-4 border-b border-slate-200 bg-white text-xs font-semibold">
        <button
          onClick={() => setActiveTab('stock')}
          className={`py-3 px-3 transition-colors cursor-pointer relative ${
            activeTab === 'stock'
              ? 'text-[#008e96] border-b-2 border-[#008e96]'
              : 'text-slate-500 hover:text-slate-800'
          }`}
        >
          주가·거래량
        </button>

        <button
          onClick={() => setActiveTab('financials')}
          className={`py-3 px-3 transition-colors cursor-pointer relative ${
            activeTab === 'financials'
              ? 'text-[#008e96] border-b-2 border-[#008e96]'
              : 'text-slate-500 hover:text-slate-800'
          }`}
        >
          실적·재무
        </button>

        <button
          onClick={() => setActiveTab('news')}
          className={`py-3 px-3 transition-colors cursor-pointer relative ${
            activeTab === 'news'
              ? 'text-[#008e96] border-b-2 border-[#008e96]'
              : 'text-slate-500 hover:text-slate-800'
          }`}
        >
          뉴스·출처
        </button>
      </div>

      {/* Viewport Content */}
      <div className="flex-1 overflow-y-auto p-4 space-y-5 bg-slate-50/50">
        {/* ================= Tab 1: 주가·거래량 ================= */}
        {activeTab === 'stock' && (
          <div className="space-y-4">
            {/* 4 Metric Cards with Interactive '?' Tooltip Definitions */}
            <div className="space-y-2">
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
                {(
                  [
                    {
                      key: 'price' as MetricHelpKey,
                      label: '주가',
                      value: displayPrice,
                      sub: result.basicQuote?.localTradedAt
                        ? `${result.basicQuote.localTradedAt} 기준`
                        : isMock
                        ? '예시 거래일 기준'
                        : '최근 거래일 기준',
                    },
                    {
                      key: 'per' as MetricHelpKey,
                      label: 'PER',
                      value: displayPer,
                      sub: '최근 연간 실적 기준',
                    },
                    {
                      key: 'pbr' as MetricHelpKey,
                      label: 'PBR',
                      value: displayPbr,
                      sub: '최근 연간 실적 기준',
                    },
                    {
                      key: 'roe' as MetricHelpKey,
                      label: 'ROE',
                      value: displayRoe,
                      sub: '최근 연간 실적 기준',
                    },
                  ] as const
                ).map((card) => {
                  const isHelpOpen = activeMetricHelp === card.key;
                  const info = METRIC_TOOLTIPS[card.key];
                  return (
                    <div
                      key={card.key}
                      className={`relative p-3 bg-white border rounded-xl space-y-1 shadow-2xs transition-colors ${
                        isHelpOpen ? 'border-[#008e96] ring-1 ring-[#008e96]/20' : 'border-slate-200'
                      }`}
                    >
                      <div className="flex items-center justify-between text-[11px] text-slate-500 font-medium">
                        <span>{card.label}</span>
                        <button
                          type="button"
                          onClick={() =>
                            setActiveMetricHelp((prev) => (prev === card.key ? null : card.key))
                          }
                          onMouseEnter={() => setActiveMetricHelp(card.key)}
                          className={`inline-flex items-center justify-center w-4 h-4 rounded-full transition-colors cursor-pointer ${
                            isHelpOpen
                              ? 'bg-[#008e96] text-white'
                              : 'text-slate-400 hover:text-[#008e96] hover:bg-teal-50'
                          }`}
                          aria-label={`${info.title} 뜻 보기`}
                          title={`${info.title} 뜻 보기`}
                        >
                          <HelpCircle className="w-3.5 h-3.5" />
                        </button>
                      </div>
                      <div className="text-lg font-extrabold text-slate-900 font-mono">{card.value}</div>
                      <div className="text-[10px] text-slate-400">{card.sub}</div>
                    </div>
                  );
                })}
              </div>

              {/* Expanded Metric Definition Explanation Box when '?' is hovered/clicked */}
              {activeMetricHelp && (
                <div className="p-3.5 bg-teal-50/70 border border-teal-200 rounded-xl space-y-1.5 text-xs animate-fadeIn">
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-2">
                      <span className="font-bold text-teal-950">
                        {METRIC_TOOLTIPS[activeMetricHelp].title}
                      </span>
                      <span className="text-[11px] text-[#008e96] font-medium">
                        {METRIC_TOOLTIPS[activeMetricHelp].subtitle}
                      </span>
                    </div>
                    <button
                      type="button"
                      onClick={() => setActiveMetricHelp(null)}
                      className="text-slate-400 hover:text-slate-700 text-[11px] cursor-pointer"
                    >
                      닫기 ✕
                    </button>
                  </div>
                  <p className="text-slate-700 leading-relaxed">
                    {METRIC_TOOLTIPS[activeMetricHelp].description}
                  </p>
                  <div className="px-2.5 py-1.5 bg-white/90 border border-teal-100 rounded-lg font-mono text-[11px] text-[#008e96] font-semibold">
                    산식: {METRIC_TOOLTIPS[activeMetricHelp].formula}
                  </div>
                  <p className="text-[11px] text-slate-500">
                    💡 {METRIC_TOOLTIPS[activeMetricHelp].guide}
                  </p>
                </div>
              )}
            </div>

            {/* Price & Volume Chart Card */}
            <div className="p-4 bg-white border border-slate-200 rounded-xl shadow-2xs space-y-3.5">
              <div className="flex items-center justify-between">
                <div>
                  <h4 className="text-xs font-bold text-slate-900">주가·거래량 추이</h4>
                  <span className="text-[10px] text-slate-400 font-mono">
                    {stockPeriodStats.startDate} ~ {stockPeriodStats.endDate} ({stockPeriodStats.tradingDays}거래일)
                  </span>
                </div>
                <div className="flex items-center gap-1 p-0.5 bg-slate-100 rounded-lg text-[11px] font-medium">
                  {(
                    [
                      { id: '1m', label: '1개월' },
                      { id: '3m', label: '3개월' },
                      { id: '1y', label: '1년' },
                      { id: 'all', label: '전체' },
                    ] as const
                  ).map((tab) => (
                    <button
                      key={tab.id}
                      type="button"
                      onClick={() => setTimeframe(tab.id)}
                      className={`px-2.5 py-1 rounded-md transition-colors cursor-pointer ${
                        timeframe === tab.id
                          ? 'bg-white text-[#008e96] font-bold shadow-2xs'
                          : 'text-slate-500 hover:text-slate-800'
                      }`}
                    >
                      {tab.label}
                    </button>
                  ))}
                </div>
              </div>

              {/* Dynamic Period Metrics Summary Strip (Changes per 1m / 3m / 1y / all) */}
              <div className="grid grid-cols-3 gap-2 p-2.5 bg-slate-50 border border-slate-100 rounded-lg text-[11px]">
                <div>
                  <span className="text-slate-400 block">
                    {timeframe === '1m'
                      ? '최근 1개월 수익률'
                      : timeframe === '3m'
                      ? '최근 3개월 수익률'
                      : timeframe === '1y'
                      ? '최근 1년 수익률'
                      : '전체 기간 수익률'}
                  </span>
                  <span
                    className={`font-mono font-bold text-xs ${
                      stockPeriodStats.changePct > 0
                        ? 'text-emerald-600'
                        : stockPeriodStats.changePct < 0
                        ? 'text-rose-600'
                        : 'text-slate-700'
                    }`}
                  >
                    {stockPeriodStats.changePct > 0 ? '+' : ''}
                    {stockPeriodStats.changePct}% (
                    {stockPeriodStats.changeAbs >= 0 ? '▲' : '▼'}
                    {Math.abs(stockPeriodStats.changeAbs).toLocaleString()}원)
                  </span>
                </div>

                <div>
                  <span className="text-slate-400 block">기간 최고 / 최저</span>
                  <span className="font-mono font-semibold text-slate-800">
                    {stockPeriodStats.highPrice.toLocaleString()} /{' '}
                    {stockPeriodStats.lowPrice.toLocaleString()}원
                  </span>
                </div>

                <div>
                  <span className="text-slate-400 block">일평균 거래량</span>
                  <span className="font-mono font-semibold text-slate-800">
                    {stockPeriodStats.avgVolumeK.toLocaleString()}천 주
                  </span>
                </div>
              </div>

              {/* Area Price Chart */}
              <div className="h-52 w-full pt-1">
                <ResponsiveContainer width="100%" height="100%">
                  <AreaChart
                    data={filteredStockData}
                    margin={{ top: 10, right: 12, left: 0, bottom: 0 }}
                  >
                    <defs>
                      <linearGradient id="priceGradient" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="5%" stopColor="#008e96" stopOpacity={0.25} />
                        <stop offset="95%" stopColor="#008e96" stopOpacity={0.0} />
                      </linearGradient>
                    </defs>
                    <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#E2E8F0" />
                    <XAxis
                      dataKey="displayDate"
                      tick={{ fontSize: 10, fill: '#64748B' }}
                      minTickGap={24}
                    />
                    <YAxis
                      width={52}
                      domain={['auto', 'auto']}
                      tick={{ fontSize: 10, fill: '#64748B' }}
                      tickFormatter={(v) => `${v.toLocaleString()}`}
                    />
                    <Tooltip
                      content={<StockPriceTooltip />}
                      cursor={{ stroke: '#008e96', strokeWidth: 1, strokeDasharray: '3 3' }}
                    />
                    <Area
                      type="monotone"
                      dataKey="price"
                      stroke="#008e96"
                      strokeWidth={2}
                      fillOpacity={1}
                      fill="url(#priceGradient)"
                    />
                  </AreaChart>
                </ResponsiveContainer>
              </div>

              {/* Volume Bars */}
              <div className="h-20 w-full pt-1">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart
                    data={filteredStockData}
                    margin={{ top: 0, right: 12, left: 0, bottom: 0 }}
                  >
                    <XAxis dataKey="displayDate" hide />
                    <YAxis
                      width={52}
                      tick={{ fontSize: 9, fill: '#94A3B8' }}
                      tickFormatter={(v) => `${v}천`}
                    />
                    <Tooltip
                      content={<VolumeChartTooltip />}
                      cursor={{ fill: '#f1f5f9', opacity: 0.7 }}
                    />
                    <Bar dataKey="volume" fill="#CBD5E1" radius={[2, 2, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>

              <div className="text-[11px] text-slate-400 text-right">
                {isMock
                  ? '모든 수치는 화면 구성을 위한 예시입니다.'
                  : '실시간 시세 및 일별 거래 데이터 기준'}
              </div>
            </div>

            {/* Composite Financials Overview Card in Tab 1 */}
            <div className="p-4 bg-white border border-slate-200 rounded-xl shadow-2xs space-y-3">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <h4 className="text-xs font-bold text-slate-900">
                    연간 실적 추이 ({isMock ? '예시 데이터' : '연결재무제표'})
                  </h4>
                  <span className="text-[10px] text-slate-400 font-mono">단위: 억 원</span>
                </div>
                <button
                  type="button"
                  onClick={() => setActiveTab('financials')}
                  className="text-[11px] text-[#008e96] hover:underline font-semibold cursor-pointer"
                >
                  연간·분기 상세 보기 →
                </button>
              </div>

              <div className="flex items-center gap-3 text-[11px] font-medium text-slate-600">
                <span className="flex items-center gap-1">
                  <span className="w-2.5 h-2.5 bg-[#334155] rounded-xs" /> 매출액
                </span>
                <span className="flex items-center gap-1">
                  <span className="w-2.5 h-2.5 bg-[#008e96] rounded-xs" /> 영업이익(흑자)
                </span>
                {allAnnualPerformance.some((r) => r.operatingIncome < 0) && (
                  <span className="flex items-center gap-1">
                    <span className="w-2.5 h-2.5 bg-rose-500 rounded-xs" /> 영업손실(적자)
                  </span>
                )}
              </div>

              <div className="h-56 w-full pt-1">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart
                    data={allAnnualPerformance}
                    margin={{ top: 22, right: 12, left: 0, bottom: 14 }}
                    barGap={6}
                  >
                    <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#E2E8F0" />
                    <XAxis dataKey="period" tick={{ fontSize: 11, fill: '#475569', fontWeight: 600 }} />
                    <YAxis
                      width={46}
                      tick={{ fontSize: 10, fill: '#64748B' }}
                      tickFormatter={formatBillionAxis}
                      padding={{ top: 16, bottom: 14 }}
                    />
                    <ReferenceLine y={0} stroke="#94a3b8" strokeWidth={1.2} />
                    <Tooltip
                      content={<PerformanceChartTooltip />}
                      cursor={{ fill: '#f1f5f9', opacity: 0.65 }}
                    />
                    <Bar dataKey="revenue" fill="#334155" radius={[4, 4, 0, 0]} maxBarSize={38}>
                      <LabelList dataKey="revenue" content={renderRevenueBarLabel} />
                    </Bar>
                    <Bar dataKey="operatingIncome" fill="#008e96" radius={[4, 4, 0, 0]} maxBarSize={38}>
                      {allAnnualPerformance.map((entry, idx) => (
                        <Cell
                          key={`ann-op-${idx}`}
                          fill={entry.operatingIncome < 0 ? '#f43f5e' : '#008e96'}
                        />
                      ))}
                      <LabelList dataKey="operatingIncome" content={renderOperatingBarLabel} />
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>
          </div>
        )}

        {/* ================= Tab 2: 실적·재무 ================= */}
        {activeTab === 'financials' && (
          <div className="space-y-4">
            {/* Period Switch (연간 / 분기) & Interactive Year/Period Selector */}
            <div className="space-y-2">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1 p-1 bg-white border border-slate-200 rounded-lg shadow-2xs">
                  <button
                    type="button"
                    onClick={() => setPeriodType('annual')}
                    className={`px-3 py-1 text-xs font-semibold rounded-md transition-colors cursor-pointer ${
                      periodType === 'annual'
                        ? 'bg-[#008e96] text-white'
                        : 'text-slate-600 hover:text-slate-900'
                    }`}
                  >
                    연간
                  </button>
                  <button
                    type="button"
                    onClick={() => setPeriodType('quarter')}
                    className={`px-3 py-1 text-xs font-semibold rounded-md transition-colors cursor-pointer ${
                      periodType === 'quarter'
                        ? 'bg-[#008e96] text-white'
                        : 'text-slate-600 hover:text-slate-900'
                    }`}
                  >
                    분기
                  </button>
                </div>

                <div className="flex items-center gap-2 text-xs relative">
                  <button
                    type="button"
                    onClick={() => setIsYearPickerOpen((prev) => !prev)}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 bg-white hover:bg-slate-50 border border-slate-200 rounded-lg font-mono text-slate-700 font-semibold shadow-2xs transition-colors cursor-pointer"
                    title="조회 연도 및 분기 직접 선택"
                  >
                    <Calendar className="w-3.5 h-3.5 text-[#008e96]" />
                    <span>{periodRangeButtonText}</span>
                    <ChevronDown className="w-3.5 h-3.5 text-slate-400" />
                  </button>
                  <span className="text-slate-400 font-mono text-[11px] hidden sm:inline">
                    단위: 억 원
                  </span>
                </div>
              </div>

              {/* Interactive Year / Period Filter Panel */}
              {isYearPickerOpen && (
                <div className="p-3.5 bg-white border border-slate-200 rounded-xl shadow-md space-y-3 text-xs">
                  <div className="flex items-center justify-between">
                    <span className="font-bold text-slate-800">
                      {periodType === 'annual' ? '조회 연도 선택' : '조회 분기 선택'} (자유 선택)
                    </span>
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => setSelectedPeriods([])}
                        className="px-2 py-0.5 text-[11px] font-medium text-[#008e96] bg-teal-50 hover:bg-teal-100 rounded cursor-pointer"
                      >
                        전체 선택
                      </button>
                      {basePerformanceList.length >= 2 && (
                        <button
                          type="button"
                          onClick={() =>
                            setSelectedPeriods(
                              basePerformanceList.slice(-2).map((p) => p.period)
                            )
                          }
                          className="px-2 py-0.5 text-[11px] font-medium text-slate-600 bg-slate-100 hover:bg-slate-200 rounded cursor-pointer"
                        >
                          최근 2개만
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => setIsYearPickerOpen(false)}
                        className="text-slate-400 hover:text-slate-700 px-1 cursor-pointer"
                      >
                        완료
                      </button>
                    </div>
                  </div>

                  {/* Quick Year Group filter when in Quarter mode */}
                  {periodType === 'quarter' && availableYearGroups.length > 1 && (
                    <div className="flex flex-wrap items-center gap-1.5 pb-2 border-b border-slate-100">
                      <span className="text-[11px] text-slate-400 mr-1">연도별 묶음:</span>
                      {availableYearGroups.map((yg) => (
                        <button
                          key={yg}
                          type="button"
                          onClick={() => selectYearGroup(yg)}
                          className="px-2 py-0.5 text-[11px] font-mono font-medium bg-slate-100 hover:bg-teal-50 hover:text-[#008e96] text-slate-700 rounded transition-colors cursor-pointer"
                        >
                          {yg}년 분기만
                        </button>
                      ))}
                    </div>
                  )}

                  {/* Individual Year/Quarter Check Pills */}
                  <div className="flex flex-wrap gap-1.5">
                    {basePerformanceList.map((item) => {
                      const isChecked =
                        selectedPeriods.length === 0 || selectedPeriods.includes(item.period);
                      return (
                        <button
                          key={item.period}
                          type="button"
                          onClick={() => togglePeriodSelection(item.period)}
                          className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-lg font-mono text-xs transition-colors cursor-pointer border ${
                            isChecked
                              ? 'bg-[#e5f6f5] border-[#008e96] text-[#008e96] font-bold'
                              : 'bg-slate-50 border-slate-200 text-slate-400 hover:text-slate-700'
                          }`}
                        >
                          {isChecked && <Check className="w-3 h-3" />}
                          <span>{item.period}</span>
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}

              {/* Always-visible quick period pills for instant 1-click toggling */}
              <div className="flex items-center gap-1.5 overflow-x-auto pb-1">
                <button
                  type="button"
                  onClick={() => setSelectedPeriods([])}
                  className={`px-2.5 py-1 rounded-md text-[11px] font-medium shrink-0 transition-colors cursor-pointer ${
                    selectedPeriods.length === 0
                      ? 'bg-slate-800 text-white'
                      : 'bg-white border border-slate-200 text-slate-600 hover:bg-slate-50'
                  }`}
                >
                  전체 ({basePerformanceList.length})
                </button>
                {basePerformanceList.map((item) => {
                  const isSingleSelected =
                    selectedPeriods.length > 0 && selectedPeriods.includes(item.period);
                  return (
                    <button
                      key={item.period}
                      type="button"
                      onClick={() => togglePeriodSelection(item.period)}
                      className={`px-2.5 py-1 rounded-md text-[11px] font-mono shrink-0 transition-colors cursor-pointer ${
                        isSingleSelected
                          ? 'bg-[#e5f6f5] border border-[#008e96] text-[#008e96] font-bold'
                          : 'bg-white border border-slate-200 text-slate-600 hover:bg-slate-50'
                      }`}
                    >
                      {item.period}
                    </button>
                  );
                })}
              </div>
            </div>

            {/* Chart 1: 매출 · 영업이익 막대그래프 */}
            <div className="p-4 bg-white border border-slate-200 rounded-xl shadow-2xs space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h4 className="text-xs font-bold text-slate-900">
                    {periodType === 'annual' ? '연간' : '분기별'} 매출 · 영업이익
                  </h4>
                  <span className="text-[10px] text-slate-400">
                    막대 위·아래 수치(억/조 원) 및 마우스 오버 상세 수치 지원
                  </span>
                </div>
                <div className="flex items-center gap-3 text-[11px] font-medium text-slate-700">
                  <span className="flex items-center gap-1">
                    <span className="w-2.5 h-2.5 bg-[#334155] rounded-xs" /> 매출
                  </span>
                  <span className="flex items-center gap-1">
                    <span className="w-2.5 h-2.5 bg-[#008e96] rounded-xs" /> 영업이익
                  </span>
                  {activePerformance.some((r) => r.operatingIncome < 0) && (
                    <span className="flex items-center gap-1">
                      <span className="w-2.5 h-2.5 bg-rose-500 rounded-xs" /> 영업손실(적자)
                    </span>
                  )}
                </div>
              </div>

              {/* Always-visible High-Contrast Selected / Hovered Period Readout Bar */}
              {(() => {
                const highlightedRow =
                  (hoveredPerfPeriod
                    ? activePerformance.find((p) => p.period === hoveredPerfPeriod)
                    : null) || activePerformance[activePerformance.length - 1];
                if (!highlightedRow) return null;
                const isOpLoss = highlightedRow.operatingIncome < 0;
                return (
                  <div className="grid grid-cols-3 gap-2 p-2.5 bg-slate-50 border border-slate-200/80 rounded-xl text-xs">
                    <div className="space-y-0.5">
                      <div className="flex items-center gap-1.5">
                        <span className="px-1.5 py-0.5 rounded bg-slate-800 text-white font-mono text-[10px] font-bold">
                          {highlightedRow.period}
                        </span>
                        <span className="text-[10px] text-slate-400">
                          {hoveredPerfPeriod ? '선택 구간' : '최근 구간'}
                        </span>
                      </div>
                      <div className="text-[11px] text-slate-500 font-medium pt-0.5">
                        영업이익률{' '}
                        <span
                          className={`font-mono font-bold ${
                            highlightedRow.margin < 0 ? 'text-rose-600' : 'text-[#008e96]'
                          }`}
                        >
                          {highlightedRow.margin > 0
                            ? `+${highlightedRow.margin}%`
                            : `${highlightedRow.margin}%`}
                        </span>
                      </div>
                    </div>

                    <div className="space-y-0.5 border-l border-slate-200/70 pl-2.5">
                      <span className="text-[10px] text-slate-400 flex items-center gap-1">
                        <span className="w-1.5 h-1.5 rounded-full bg-[#334155]" />
                        매출액
                      </span>
                      <div className="font-mono font-extrabold text-slate-900 text-xs sm:text-sm tabular-nums">
                        {formatBillionWithTrillionHint(highlightedRow.revenue)}
                      </div>
                    </div>

                    <div className="space-y-0.5 border-l border-slate-200/70 pl-2.5">
                      <span className="text-[10px] text-slate-400 flex items-center gap-1">
                        <span
                          className={`w-1.5 h-1.5 rounded-full ${
                            isOpLoss ? 'bg-rose-500' : 'bg-[#008e96]'
                          }`}
                        />
                        {isOpLoss ? '영업손실' : '영업이익'}
                      </span>
                      <div
                        className={`font-mono font-extrabold text-xs sm:text-sm tabular-nums ${
                          isOpLoss ? 'text-rose-600' : 'text-[#008e96]'
                        }`}
                      >
                        {highlightedRow.operatingIncome > 0 ? '+' : ''}
                        {formatBillionWithTrillionHint(highlightedRow.operatingIncome)}
                      </div>
                    </div>
                  </div>
                );
              })()}

              <div className="h-64 w-full pt-1">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart
                    data={activePerformance}
                    margin={{ top: 22, right: 12, left: 0, bottom: 16 }}
                    barGap={4}
                    onMouseMove={(state: any) => {
                      if (state?.activeLabel) {
                        setHoveredPerfPeriod(String(state.activeLabel));
                      }
                    }}
                    onMouseLeave={() => setHoveredPerfPeriod(null)}
                  >
                    <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#E2E8F0" />
                    <XAxis
                      dataKey="period"
                      tick={{ fontSize: 11, fill: '#334155', fontWeight: 600 }}
                      tickMargin={6}
                    />
                    <YAxis
                      width={46}
                      tick={{ fontSize: 10, fill: '#64748B' }}
                      tickFormatter={formatBillionAxis}
                      padding={{ top: 18, bottom: 16 }}
                    />
                    <ReferenceLine y={0} stroke="#94a3b8" strokeWidth={1.2} />
                    <Tooltip
                      content={<PerformanceChartTooltip />}
                      cursor={{ fill: '#f1f5f9', opacity: 0.65 }}
                    />
                    <Bar dataKey="revenue" fill="#334155" radius={[4, 4, 0, 0]} maxBarSize={36}>
                      <LabelList dataKey="revenue" content={renderRevenueBarLabel} />
                    </Bar>
                    <Bar dataKey="operatingIncome" fill="#008e96" radius={[4, 4, 0, 0]} maxBarSize={36}>
                      {activePerformance.map((entry, idx) => (
                        <Cell
                          key={`perf-op-${idx}`}
                          fill={entry.operatingIncome < 0 ? '#f43f5e' : '#008e96'}
                        />
                      ))}
                      <LabelList dataKey="operatingIncome" content={renderOperatingBarLabel} />
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>

            {/* Chart 2: 영업이익률 Line Chart */}
            <div className="p-4 bg-white border border-slate-200 rounded-xl shadow-2xs space-y-3">
              <div className="flex items-center justify-between">
                <h4 className="text-xs font-bold text-slate-900">
                  {periodType === 'annual' ? '연간' : '분기별'} 영업이익률 추이
                </h4>
                <span className="text-[11px] text-slate-400 font-mono">단위: %</span>
              </div>

              <div className="h-48 w-full pt-1">
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart
                    data={activePerformance}
                    margin={{ top: 22, right: 20, left: 0, bottom: 12 }}
                  >
                    <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#E2E8F0" />
                    <XAxis
                      dataKey="period"
                      tick={{ fontSize: 11, fill: '#334155', fontWeight: 600 }}
                      tickMargin={6}
                    />
                    <YAxis
                      width={46}
                      tick={{ fontSize: 10, fill: '#64748B' }}
                      tickFormatter={(v) => `${v}%`}
                      padding={{ top: 18, bottom: 18 }}
                    />
                    <ReferenceLine y={0} stroke="#cbd5e1" strokeDasharray="3 3" />
                    <Tooltip
                      content={<MarginChartTooltip />}
                      cursor={{ stroke: '#94a3b8', strokeWidth: 1, strokeDasharray: '3 3' }}
                    />
                    <Line
                      type="monotone"
                      dataKey="margin"
                      stroke="#008e96"
                      strokeWidth={2.5}
                      dot={{ r: 4, fill: '#008e96', strokeWidth: 2, stroke: '#fff' }}
                      activeDot={{ r: 6, fill: '#008e96', strokeWidth: 2, stroke: '#fff' }}
                    >
                      <LabelList dataKey="margin" content={renderMarginPointLabel} />
                    </Line>
                  </LineChart>
                </ResponsiveContainer>
              </div>
            </div>

            {/* Table: 주요 실적 요약 테이블 (연간/분기 및 선택 연도 연동) */}
            <div className="p-4 bg-white border border-slate-200 rounded-xl shadow-2xs space-y-3">
              <div className="flex items-center justify-between">
                <h4 className="text-xs font-bold text-slate-900">
                  {periodType === 'annual' ? '연간' : '분기별'} 주요 실적 표 ({companyName})
                </h4>
                <span className="text-[11px] text-slate-400 font-mono">
                  {isMock ? '예시 데이터' : '연결재무제표 기준'}
                </span>
              </div>

              <div className="overflow-x-auto border border-slate-100 rounded-lg">
                <table className="w-full text-xs text-left border-collapse">
                  <thead>
                    <tr className="bg-slate-50 border-b border-slate-200 text-slate-700 font-semibold">
                      <th className="py-2.5 px-3 whitespace-nowrap">구분</th>
                      {activePerformance.map((p) => (
                        <th
                          key={p.period}
                          className="py-2.5 px-3 text-right font-mono whitespace-nowrap"
                        >
                          {p.period}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 font-mono tabular-nums text-slate-800">
                    <tr>
                      <td className="py-2.5 px-3 font-medium text-slate-600 font-sans whitespace-nowrap">
                        매출액 (억 원)
                      </td>
                      {activePerformance.map((p, idx) => (
                        <td
                          key={p.period}
                          className={`py-2.5 px-3 text-right whitespace-nowrap ${
                            idx === activePerformance.length - 1 ? 'font-bold text-slate-900' : ''
                          }`}
                        >
                          {p.revenue.toLocaleString()}
                        </td>
                      ))}
                    </tr>
                    <tr>
                      <td className="py-2.5 px-3 font-medium text-slate-600 font-sans whitespace-nowrap">
                        영업이익 (억 원)
                      </td>
                      {activePerformance.map((p, idx) => (
                        <td
                          key={p.period}
                          className={`py-2.5 px-3 text-right whitespace-nowrap ${
                            p.operatingIncome < 0
                              ? 'text-rose-600 font-semibold'
                              : idx === activePerformance.length - 1
                              ? 'font-bold text-[#008e96]'
                              : ''
                          }`}
                        >
                          {p.operatingIncome.toLocaleString()}
                        </td>
                      ))}
                    </tr>
                    {activePerformance.some((p) => p.netIncome !== undefined) && (
                      <tr>
                        <td className="py-2.5 px-3 font-medium text-slate-600 font-sans whitespace-nowrap">
                          당기순이익 (억 원)
                        </td>
                        {activePerformance.map((p) => (
                          <td
                            key={p.period}
                            className={`py-2.5 px-3 text-right whitespace-nowrap ${
                              p.netIncome !== undefined && p.netIncome < 0 ? 'text-rose-600' : ''
                            }`}
                          >
                            {p.netIncome !== undefined ? p.netIncome.toLocaleString() : '-'}
                          </td>
                        ))}
                      </tr>
                    )}
                    <tr>
                      <td className="py-2.5 px-3 font-medium text-slate-600 font-sans whitespace-nowrap">
                        영업이익률 (%)
                      </td>
                      {activePerformance.map((p, idx) => (
                        <td
                          key={p.period}
                          className={`py-2.5 px-3 text-right whitespace-nowrap ${
                            p.margin < 0
                              ? 'text-rose-600'
                              : idx === activePerformance.length - 1
                              ? 'font-bold text-[#008e96]'
                              : ''
                          }`}
                        >
                          {p.margin}%
                        </td>
                      ))}
                    </tr>
                    {activePerformance.some((p) => p.roe !== undefined) && (
                      <tr>
                        <td className="py-2.5 px-3 font-medium text-slate-600 font-sans whitespace-nowrap">
                          ROE (%)
                        </td>
                        {activePerformance.map((p) => (
                          <td key={p.period} className="py-2.5 px-3 text-right whitespace-nowrap">
                            {p.roe !== undefined && !isNaN(p.roe) ? `${p.roe}%` : '-'}
                          </td>
                        ))}
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>

              {/* Accordion: 상세 밸류에이션 · 재무 지표 보기 */}
              <div className="pt-2 border-t border-slate-100">
                <button
                  type="button"
                  onClick={() => setShowDetailedStatements((prev) => !prev)}
                  className="flex items-center justify-between w-full text-xs font-semibold text-slate-700 hover:text-slate-900 cursor-pointer"
                >
                  <span>상세 밸류에이션 · 재무 안정성 지표 보기</span>
                  {showDetailedStatements ? (
                    <ChevronUp className="w-4 h-4" />
                  ) : (
                    <ChevronDown className="w-4 h-4" />
                  )}
                </button>

                {showDetailedStatements && (
                  <div className="mt-3 p-3 bg-slate-50 border border-slate-200 rounded-lg space-y-2 text-xs">
                    <div className="flex justify-between">
                      <span className="text-slate-500">주가 (최근 기준)</span>
                      <span className="font-mono font-medium">{displayPrice}</span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-slate-500">PER (주가수익비율) / PBR (주가순자산비율)</span>
                      <span className="font-mono font-medium">
                        {displayPer} / {displayPbr}
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-slate-500">ROE (자기자본이익률)</span>
                      <span className="font-mono font-medium">{displayRoe}</span>
                    </div>
                    {getLatestMetric('debtRatio', '-') !== '-' && (
                      <div className="flex justify-between">
                        <span className="text-slate-500">부채비율 (최근 연간)</span>
                        <span className="font-mono font-medium">
                          {getLatestMetric('debtRatio', '-')}
                        </span>
                      </div>
                    )}
                    {getLatestMetric('eps', '-') !== '-' && (
                      <div className="flex justify-between">
                        <span className="text-slate-500">EPS (주당순이익) / BPS (주당순자산)</span>
                        <span className="font-mono font-medium">
                          {getLatestMetric('eps', '-')} / {getLatestMetric('bps', '-')}
                        </span>
                      </div>
                    )}
                  </div>
                )}
              </div>
            </div>
          </div>
        )}

        {/* ================= Tab 3: 뉴스·출처 ================= */}
        {activeTab === 'news' && (
          <div className="space-y-4">
            <div className="text-xs text-slate-500">
              기업의 주요 공시 발표와 언론 보도 원문 링크 및 근거 자료입니다.
            </div>

            {result.news.length === 0 ? (
              <div className="p-6 bg-white border border-slate-200 rounded-xl text-center text-xs text-slate-400">
                표시할 최근 주요 뉴스 내역이 없습니다.
              </div>
            ) : (
              <div className="space-y-3">
                {result.news.map((item) => (
                  <div
                    key={item.id}
                    className="p-3.5 bg-white border border-slate-200 rounded-xl space-y-2 shadow-2xs hover:border-slate-300 transition-colors"
                  >
                    <div className="flex items-start justify-between gap-2 text-xs">
                      {item.articleUrl ? (
                        <a
                          href={item.articleUrl}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="font-bold text-slate-900 hover:text-[#008e96] hover:underline leading-snug"
                        >
                          {item.title}
                        </a>
                      ) : (
                        <span className="font-bold text-slate-900 leading-snug">{item.title}</span>
                      )}
                      <span className="text-slate-400 font-mono text-[11px] shrink-0">
                        {item.publishedAt}
                      </span>
                    </div>
                    <p className="text-xs text-slate-600 leading-relaxed">{item.snippet}</p>
                    <div className="flex justify-between items-center pt-1.5 border-t border-slate-100 text-[11px]">
                      {item.articleUrl ? (
                        <a
                          href={item.articleUrl}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex items-center gap-1 text-[#008e96] hover:text-[#006f75] hover:underline font-semibold cursor-pointer"
                          title={`${item.source} 원문 기사 새 창으로 열기`}
                        >
                          <span>{item.source} 원문 보기</span>
                          <ExternalLink className="w-3 h-3" />
                        </a>
                      ) : (
                        <span className="text-slate-500 font-medium">{item.source}</span>
                      )}

                      {onOpenSourceDrawer && (
                        <button
                          type="button"
                          onClick={() => onOpenSourceDrawer(item.id)}
                          className="text-slate-600 hover:text-[#008e96] hover:underline font-medium cursor-pointer"
                        >
                          출처 상세 패널 ↗
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </div>
    </aside>
  );
};
