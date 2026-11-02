import { FinancialFact } from '../../src/types/index.js';

export interface DetailedFinancialAnalysis {
  companyId: string;
  companyName: string;
  rev2023?: number;
  rev2024?: number;
  rev2025?: number;
  op2023?: number;
  op2024?: number;
  op2025?: number;
  margin2023?: number;
  margin2024?: number;
  margin2025?: number;
  costRatio2024?: number;
  costRatio2025?: number;
  
  // Dynamic Deltas
  revDeltaBillion?: number; // e.g. 200 (200억원)
  revGrowthPercent?: number; // e.g. 20 (%)
  opDeltaBillion?: number; // e.g. 80 (80억원)
  opGrowthPercent?: number; // e.g. 80 (%)
  marginDeltaPoints?: number; // e.g. 5 (%p)
  costRatioDeltaPoints?: number; // e.g. -5 (%p)
  
  isDeficit: boolean;
  deficitNarrowed: boolean;
  price?: string;
  per?: string;
  pbr?: string;
  roe?: string;
}

export function analyzeCompanyFinancials(facts: FinancialFact[], companyId: string, companyName: string): DetailedFinancialAnalysis {
  const isAnnual = (f: FinancialFact) =>
    f.periodType === 'annual' || (!f.periodType && !f.period.includes('Q') && !f.period.includes('분기'));

  const getNum = (metric: string, year: string): number | undefined => {
    const f =
      facts.find((fact) => fact.companyId === companyId && fact.metric === metric && isAnnual(fact) && fact.period.includes(year)) ||
      facts.find((fact) => fact.companyId === companyId && fact.metric === metric && fact.period.includes(year));
    if (!f || !f.value) return undefined;
    const val = parseFloat(f.value);
    return isNaN(val) ? undefined : val;
  };

  const getBillion = (metric: string, year: string): number | undefined => {
    const val = getNum(metric, year);
    return val !== undefined ? Math.round(val / 100000000) : undefined;
  };

  const rev2023 = getBillion('revenue', '2023');
  const rev2024 = getBillion('revenue', '2024');
  const rev2025 = getBillion('revenue', '2025');

  const op2023 = getBillion('operatingIncome', '2023');
  const op2024 = getBillion('operatingIncome', '2024');
  const op2025 = getBillion('operatingIncome', '2025');

  const margin2023 = getNum('operatingMargin', '2023');
  const margin2024 = getNum('operatingMargin', '2024');
  const margin2025 = getNum('operatingMargin', '2025');

  const costRatio2024 = getNum('costOfSalesRatio', '2024');
  const costRatio2025 = getNum('costOfSalesRatio', '2025');

  let revDeltaBillion: number | undefined;
  let revGrowthPercent: number | undefined;
  if (rev2025 !== undefined && rev2024 !== undefined && rev2024 > 0) {
    revDeltaBillion = rev2025 - rev2024;
    revGrowthPercent = Math.round(((rev2025 - rev2024) / rev2024) * 100);
  }

  let opDeltaBillion: number | undefined;
  let opGrowthPercent: number | undefined;
  if (op2025 !== undefined && op2024 !== undefined) {
    opDeltaBillion = op2025 - op2024;
    if (op2024 > 0 && op2025 >= 0) {
      opGrowthPercent = Math.round(((op2025 - op2024) / op2024) * 100);
    }
  }

  let marginDeltaPoints: number | undefined;
  if (margin2025 !== undefined && margin2024 !== undefined) {
    marginDeltaPoints = Math.round((margin2025 - margin2024) * 10) / 10;
  }

  let costRatioDeltaPoints: number | undefined;
  if (costRatio2025 !== undefined && costRatio2024 !== undefined) {
    costRatioDeltaPoints = Math.round((costRatio2025 - costRatio2024) * 10) / 10;
  }

  const isDeficit = (op2025 !== undefined && op2025 < 0) || false;
  let deficitNarrowed = false;
  if (isDeficit && op2025 !== undefined && op2024 !== undefined && op2024 < 0) {
    deficitNarrowed = Math.abs(op2025) < Math.abs(op2024);
  }

  const companyFacts = facts.filter((f) => f.companyId === companyId);
  const priceFact = companyFacts.slice().reverse().find((f) => f.metric === 'price');
  const perFact = companyFacts.slice().reverse().find((f) => f.metric === 'per');
  const pbrFact = companyFacts.slice().reverse().find((f) => f.metric === 'pbr');
  const roeFact = companyFacts.slice().reverse().find((f) => f.metric === 'roe');

  return {
    companyId,
    companyName,
    rev2023,
    rev2024,
    rev2025,
    op2023,
    op2024,
    op2025,
    margin2023,
    margin2024,
    margin2025,
    costRatio2024,
    costRatio2025,
    revDeltaBillion,
    revGrowthPercent,
    opDeltaBillion,
    opGrowthPercent,
    marginDeltaPoints,
    costRatioDeltaPoints,
    isDeficit,
    deficitNarrowed,
    price: priceFact?.formattedValue,
    per: perFact?.formattedValue,
    pbr: pbrFact?.formattedValue,
    roe: roeFact?.formattedValue,
  };
}

export interface CalculatedFinancialSummary {
  revenueLatest?: string;
  revenuePrevious?: string;
  revenueYoYPercent?: number;
  operatingIncomeLatest?: string;
  operatingIncomePrevious?: string;
  operatingMarginPercent?: number;
  isDeficit: boolean;
  deficitNarrowed?: boolean;
  per?: string;
  price?: string;
}

export function calculateFinancialSummary(facts: FinancialFact[], companyId?: string | null): CalculatedFinancialSummary {
  const allCompanyFacts = companyId ? facts.filter((f) => f.companyId === companyId) : facts;
  const annualOnly = allCompanyFacts.filter(
    (f) => f.periodType === 'annual' || (!f.periodType && !f.period.includes('Q') && !f.period.includes('분기'))
  );
  const targetFacts = annualOnly.length > 0 ? annualOnly : allCompanyFacts;
  const rev2025 = targetFacts.find((f) => f.metric === 'revenue' && f.period.includes('2025'));
  const rev2024 = targetFacts.find((f) => f.metric === 'revenue' && f.period.includes('2024'));
  const op2025 = targetFacts.find((f) => f.metric === 'operatingIncome' && f.period.includes('2025'));
  const op2024 = targetFacts.find((f) => f.metric === 'operatingIncome' && f.period.includes('2024'));
  const margin2025 = targetFacts.find((f) => f.metric === 'operatingMargin' && f.period.includes('2025'));
  const perFact = targetFacts.slice().reverse().find((f) => f.metric === 'per');
  const priceFact = allCompanyFacts.slice().reverse().find((f) => f.metric === 'price');

  let revenueYoYPercent: number | undefined;
  if (rev2025 && rev2024) {
    const val25 = parseFloat(rev2025.value);
    const val24 = parseFloat(rev2024.value);
    if (!isNaN(val25) && !isNaN(val24) && val24 > 0) {
      revenueYoYPercent = Math.round(((val25 - val24) / val24) * 1000) / 10;
    }
  }

  let operatingMarginPercent: number | undefined;
  if (margin2025) {
    operatingMarginPercent = parseFloat(margin2025.value);
  } else if (rev2025 && op2025) {
    const r = parseFloat(rev2025.value);
    const o = parseFloat(op2025.value);
    if (r > 0) {
      operatingMarginPercent = Math.round((o / r) * 1000) / 10;
    }
  }

  const isDeficit = op2025 ? parseFloat(op2025.value) < 0 : false;
  let deficitNarrowed = false;
  if (isDeficit && op2025 && op2024) {
    const currLoss = Math.abs(parseFloat(op2025.value));
    const prevLoss = Math.abs(parseFloat(op2024.value));
    deficitNarrowed = currLoss < prevLoss;
  }

  return {
    revenueLatest: rev2025?.formattedValue || rev2024?.formattedValue,
    revenuePrevious: rev2024?.formattedValue,
    revenueYoYPercent,
    operatingIncomeLatest: op2025?.formattedValue || op2024?.formattedValue,
    operatingIncomePrevious: op2024?.formattedValue,
    operatingMarginPercent,
    isDeficit,
    deficitNarrowed,
    per: perFact?.formattedValue,
    price: priceFact?.formattedValue,
  };
}
