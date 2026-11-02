import React from 'react';
import {
  ResponsiveContainer,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid,
  Cell,
  Legend,
  ReferenceLine,
  LabelList,
} from 'recharts';
import { FinancialFact } from '../../types/index.js';

interface FinancialChartsProps {
  facts: FinancialFact[];
  isThemeLevel: boolean;
  subjectTitle: string;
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

function renderBarValueLabel(props: any) {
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
      : num.toLocaleString();
  return (
    <text
      x={cx}
      y={isNeg ? bottomY + 11 : topY - 6}
      fill={isNeg ? '#e11d48' : '#1e293b'}
      textAnchor="middle"
      fontSize={10}
      fontWeight={700}
      fontFamily="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace"
    >
      {labelText}
    </text>
  );
}

const LightChartTooltip: React.FC<any> = ({ active, payload, label, unit = '억 원' }) => {
  if (!active || !payload || payload.length === 0) return null;
  return (
    <div className="bg-white/95 backdrop-blur-xs border border-slate-200 shadow-xl rounded-xl px-3.5 py-2.5 text-xs min-w-[175px] pointer-events-none">
      <div className="font-extrabold text-slate-900 font-mono border-b border-slate-100 pb-1.5 mb-1.5">
        {label}
      </div>
      <div className="space-y-1">
        {payload.map((entry: any, i: number) => {
          const val = Number(entry.value ?? 0);
          const isLoss = val < 0;
          const displayName =
            entry.name === 'revenue'
              ? '매출액'
              : entry.name === 'operatingIncome'
              ? isLoss
                ? '영업손실'
                : '영업이익'
              : entry.name === 'margin'
              ? '영업이익률'
              : entry.name;
          return (
            <div key={i} className="flex items-center justify-between gap-4">
              <span className="flex items-center gap-1.5 text-slate-600 font-medium">
                <span
                  className="w-2.5 h-2.5 rounded-xs shrink-0"
                  style={{ backgroundColor: isLoss ? '#f43f5e' : entry.color || '#008e96' }}
                />
                {displayName}
              </span>
              <span
                className={`font-mono font-extrabold tabular-nums ${
                  isLoss ? 'text-rose-600' : 'text-slate-900'
                }`}
              >
                {val > 0 && entry.name !== 'revenue' ? '+' : ''}
                {val.toLocaleString()}
                {unit}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
};

export const FinancialCharts: React.FC<FinancialChartsProps> = ({
  facts,
  isThemeLevel,
  subjectTitle,
}) => {
  if (!facts || facts.length === 0) {
    return (
      <div className="p-6 text-center text-xs text-slate-500 bg-white border border-slate-200 rounded-xl">
        시각화할 재무 데이터가 부족합니다.
      </div>
    );
  }

  // 1. Theme-level multi-company data preparation
  if (isThemeLevel) {
    const companies = Array.from(new Set(facts.map((f) => f.companyName)));

    const comparisonData = companies.map((name) => {
      const revFact = facts.find(
        (f) => f.companyName === name && f.metric === 'revenue' && f.period.includes('2025')
      );
      const opFact = facts.find(
        (f) => f.companyName === name && f.metric === 'operatingIncome' && f.period.includes('2025')
      );
      const marginFact = facts.find(
        (f) => f.companyName === name && f.metric === 'operatingMargin' && f.period.includes('2025')
      );

      let revBillion = 0;
      if (revFact) {
        revBillion = Math.round(parseFloat(revFact.value) / 100000000);
      }

      let opBillion = 0;
      if (opFact) {
        opBillion = Math.round(parseFloat(opFact.value) / 100000000);
      }

      const margin = marginFact ? parseFloat(marginFact.value) : 0;

      return {
        name,
        revenue: revBillion,
        operatingIncome: opBillion,
        margin,
        rawRev: revFact?.formattedValue,
        rawOp: opFact?.formattedValue,
      };
    });

    return (
      <div className="space-y-6">
        {/* Chart 1: Revenue Comparison Bar Chart */}
        <div className="p-4 bg-white border border-slate-200 rounded-xl shadow-2xs space-y-3">
          <div className="flex items-center justify-between">
            <h4 className="text-xs font-semibold text-slate-800">
              {subjectTitle} 주요 기업 2025년 매출액 비교
            </h4>
            <span className="text-[11px] text-slate-400 font-mono">단위: 억 원</span>
          </div>

          <div className="h-60 w-full pt-2">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={comparisonData} margin={{ top: 22, right: 12, left: 0, bottom: 20 }}>
                <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#E2E8F0" />
                <XAxis
                  dataKey="name"
                  tick={{ fontSize: 11, fill: '#334155', fontWeight: 600 }}
                  interval={0}
                  angle={-10}
                  textAnchor="end"
                />
                <YAxis
                  width={48}
                  tick={{ fontSize: 11, fill: '#64748B' }}
                  tickFormatter={formatBillionAxis}
                  padding={{ top: 16, bottom: 8 }}
                />
                <Tooltip
                  content={<LightChartTooltip unit="억 원" />}
                  cursor={{ fill: '#f1f5f9', opacity: 0.65 }}
                />
                <Bar dataKey="revenue" fill="#334155" radius={[4, 4, 0, 0]} maxBarSize={42}>
                  <LabelList dataKey="revenue" content={renderBarValueLabel} />
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        {/* Chart 2: Operating Income Comparison (Positive / Negative) */}
        <div className="p-4 bg-white border border-slate-200 rounded-xl shadow-2xs space-y-3">
          <div className="flex items-center justify-between">
            <h4 className="text-xs font-semibold text-slate-800">
              {subjectTitle} 주요 기업 2025년 영업손익 비교
            </h4>
            <span className="text-[11px] text-slate-400 font-mono">단위: 억 원 (적자/흑자)</span>
          </div>

          <div className="h-60 w-full pt-2">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={comparisonData} margin={{ top: 22, right: 12, left: 0, bottom: 20 }}>
                <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#E2E8F0" />
                <XAxis
                  dataKey="name"
                  tick={{ fontSize: 11, fill: '#334155', fontWeight: 600 }}
                  interval={0}
                  angle={-10}
                  textAnchor="end"
                />
                <YAxis
                  width={48}
                  tick={{ fontSize: 11, fill: '#64748B' }}
                  tickFormatter={formatBillionAxis}
                  padding={{ top: 16, bottom: 16 }}
                />
                <ReferenceLine y={0} stroke="#94a3b8" strokeWidth={1.2} />
                <Tooltip
                  content={<LightChartTooltip unit="억 원" />}
                  cursor={{ fill: '#f1f5f9', opacity: 0.65 }}
                />
                <Bar dataKey="operatingIncome" radius={[4, 4, 0, 0]} maxBarSize={42}>
                  {comparisonData.map((entry, index) => (
                    <Cell
                      key={`cell-${index}`}
                      fill={entry.operatingIncome >= 0 ? '#008e96' : '#f43f5e'}
                    />
                  ))}
                  <LabelList dataKey="operatingIncome" content={renderBarValueLabel} />
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        {/* Chart 3: Operating Margin Comparison */}
        <div className="p-4 bg-white border border-slate-200 rounded-xl shadow-2xs space-y-3">
          <div className="flex items-center justify-between">
            <h4 className="text-xs font-semibold text-slate-800">
              {subjectTitle} 영업이익률(%) 분포
            </h4>
            <span className="text-[11px] text-slate-400 font-mono">단위: %</span>
          </div>

          <div className="h-52 w-full pt-2">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={comparisonData} margin={{ top: 22, right: 12, left: 0, bottom: 20 }}>
                <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#E2E8F0" />
                <XAxis
                  dataKey="name"
                  tick={{ fontSize: 11, fill: '#334155', fontWeight: 600 }}
                  interval={0}
                  angle={-10}
                  textAnchor="end"
                />
                <YAxis
                  width={48}
                  tick={{ fontSize: 11, fill: '#64748B' }}
                  tickFormatter={(val) => `${val}%`}
                  padding={{ top: 16, bottom: 16 }}
                />
                <ReferenceLine y={0} stroke="#94a3b8" strokeWidth={1.2} />
                <Tooltip
                  content={<LightChartTooltip unit="%" />}
                  cursor={{ fill: '#f1f5f9', opacity: 0.65 }}
                />
                <Bar dataKey="margin" fill="#008e96" radius={[4, 4, 0, 0]} maxBarSize={42}>
                  {comparisonData.map((entry, index) => (
                    <Cell
                      key={`margin-${index}`}
                      fill={entry.margin >= 0 ? '#008e96' : '#f43f5e'}
                    />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      </div>
    );
  }

  // 2. Single company historical trend (2024 vs 2025)
  const rev24 = facts.find((f) => f.metric === 'revenue' && f.period.includes('2024'));
  const rev25 = facts.find((f) => f.metric === 'revenue' && f.period.includes('2025'));
  const op24 = facts.find((f) => f.metric === 'operatingIncome' && f.period.includes('2024'));
  const op25 = facts.find((f) => f.metric === 'operatingIncome' && f.period.includes('2025'));

  const trendData = [
    {
      period: '2024년',
      revenue: rev24 ? Math.round(parseFloat(rev24.value) / 100000000) : 0,
      operatingIncome: op24 ? Math.round(parseFloat(op24.value) / 100000000) : 0,
    },
    {
      period: '2025년',
      revenue: rev25 ? Math.round(parseFloat(rev25.value) / 100000000) : 0,
      operatingIncome: op25 ? Math.round(parseFloat(op25.value) / 100000000) : 0,
    },
  ];

  return (
    <div className="space-y-6">
      <div className="p-4 bg-white border border-slate-200 rounded-xl shadow-2xs space-y-3">
        <div className="flex items-center justify-between">
          <h4 className="text-xs font-semibold text-slate-800">
            {subjectTitle} 연간 실적 추이 (2024 vs 2025)
          </h4>
          <span className="text-[11px] text-slate-400 font-mono">단위: 억 원</span>
        </div>

        <div className="h-64 w-full pt-2">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={trendData} margin={{ top: 22, right: 12, left: 0, bottom: 14 }}>
              <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#E2E8F0" />
              <XAxis dataKey="period" tick={{ fontSize: 12, fill: '#334155', fontWeight: 600 }} />
              <YAxis
                width={48}
                tick={{ fontSize: 11, fill: '#64748B' }}
                tickFormatter={formatBillionAxis}
                padding={{ top: 16, bottom: 16 }}
              />
              <ReferenceLine y={0} stroke="#94a3b8" strokeWidth={1.2} />
              <Tooltip
                content={<LightChartTooltip unit="억 원" />}
                cursor={{ fill: '#f1f5f9', opacity: 0.65 }}
              />
              <Legend
                formatter={(val) => (val === 'revenue' ? '매출액' : '영업손익')}
                wrapperStyle={{ fontSize: '12px' }}
              />
              <Bar dataKey="revenue" fill="#334155" radius={[4, 4, 0, 0]} maxBarSize={42}>
                <LabelList dataKey="revenue" content={renderBarValueLabel} />
              </Bar>
              <Bar dataKey="operatingIncome" fill="#008e96" radius={[4, 4, 0, 0]} maxBarSize={42}>
                {trendData.map((entry, index) => (
                  <Cell
                    key={`trend-op-${index}`}
                    fill={entry.operatingIncome >= 0 ? '#008e96' : '#f43f5e'}
                  />
                ))}
                <LabelList dataKey="operatingIncome" content={renderBarValueLabel} />
              </Bar>
            </BarChart>
          </ResponsiveContainer>
        </div>
      </div>
    </div>
  );
};
