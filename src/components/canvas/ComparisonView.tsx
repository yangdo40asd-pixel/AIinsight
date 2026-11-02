import React from 'react';
import { FinancialFact } from '../../types/index.js';

interface ComparisonViewProps {
  facts: FinancialFact[];
  comparisonCompanyIds?: string[];
}

export const ComparisonView: React.FC<ComparisonViewProps> = ({ facts }) => {
  // Collect unique companies
  const companyNames = Array.from(new Set(facts.map((f) => f.companyName)));

  if (companyNames.length < 2) {
    return (
      <div className="p-6 text-center text-xs text-slate-500 bg-white border border-slate-200 rounded-xl">
        현재 단일 기업 데이터만 조회되었습니다. 비교 대상 기업을 질문하시면 (예: "레인보우로보틱스와 비교해줘") 여기에 비교표가 구성됩니다.
      </div>
    );
  }

  const comparisonRows = [
    { key: 'revenue', label: '2025년 매출액' },
    { key: 'operatingIncome', label: '2025년 영업손익' },
    { key: 'operatingMargin', label: '2025년 영업이익률' },
  ];

  return (
    <div className="overflow-x-auto border border-slate-200 rounded-xl bg-white shadow-2xs">
      <table className="w-full text-xs text-left border-collapse">
        <thead>
          <tr className="bg-slate-50 border-b border-slate-200 text-slate-700 font-medium">
            <th className="py-2.5 px-3">비교 지표</th>
            {companyNames.map((name) => (
              <th key={name} className="py-2.5 px-3 text-right">
                {name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100 text-slate-800">
          {comparisonRows.map((row) => (
            <tr key={row.key} className="hover:bg-slate-50/80 transition-colors">
              <td className="py-2.5 px-3 font-medium text-slate-700">{row.label}</td>
              {companyNames.map((name) => {
                const fact = facts.find(
                  (f) =>
                    f.companyName === name &&
                    f.metric === row.key &&
                    f.period.includes('2025')
                );
                const isLoss =
                  fact?.value?.startsWith('-') || fact?.formattedValue?.includes('손실');

                return (
                  <td
                    key={name}
                    className={`py-2.5 px-3 text-right font-mono tabular-nums ${
                      isLoss ? 'text-red-600 font-medium' : 'text-slate-900'
                    }`}
                  >
                    {fact?.formattedValue || fact?.value || '-'}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
};
