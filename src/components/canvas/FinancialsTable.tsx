import React from 'react';
import { FinancialFact } from '../../types/index.js';

interface FinancialsTableProps {
  facts: FinancialFact[];
}

export const FinancialsTable: React.FC<FinancialsTableProps> = ({ facts }) => {
  if (!facts || facts.length === 0) {
    return (
      <div className="p-6 text-center text-xs text-slate-500">
        조회된 재무제표 공시 내역이 없습니다.
      </div>
    );
  }

  // Group facts by period
  const periods = Array.from(new Set(facts.map((f) => f.period))).sort().reverse();
  const metrics = [
    { key: 'revenue', label: '매출액' },
    { key: 'operatingIncome', label: '영업이익' },
    { key: 'operatingMargin', label: '영업이익률' },
    { key: 'price', label: '주가' },
    { key: 'per', label: '주가수익비율(PER)' },
  ];

  return (
    <div className="overflow-x-auto border border-slate-200 rounded-xl bg-white shadow-2xs">
      <table className="w-full text-xs text-left border-collapse">
        <thead>
          <tr className="bg-slate-50 border-b border-slate-200 text-slate-600 font-medium">
            <th className="py-2.5 px-3 whitespace-nowrap">계정 항목</th>
            {periods.map((p) => (
              <th key={p} className="py-2.5 px-3 text-right whitespace-nowrap font-mono">
                {p}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100 text-slate-800">
          {metrics.map((metric) => {
            const hasData = facts.some((f) => f.metric === metric.key);
            if (!hasData) return null;

            return (
              <tr key={metric.key} className="hover:bg-slate-50/80 transition-colors">
                <td className="py-2.5 px-3 font-medium text-slate-700 whitespace-nowrap">
                  {metric.label}
                </td>
                {periods.map((p) => {
                  const fact = facts.find((f) => f.metric === metric.key && f.period === p);
                  const isNegative =
                    fact?.value &&
                    (fact.value.startsWith('-') || fact.formattedValue?.includes('손실'));

                  return (
                    <td
                      key={p}
                      className={`py-2.5 px-3 text-right font-mono tabular-nums whitespace-nowrap ${
                        isNegative ? 'text-red-600 font-medium' : 'text-slate-900'
                      }`}
                    >
                      {fact?.formattedValue || fact?.value || '-'}
                    </td>
                  );
                })}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
};
