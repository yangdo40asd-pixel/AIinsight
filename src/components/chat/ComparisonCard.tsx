import React from 'react';
import { BarChart2, Info, FileText } from 'lucide-react';
import { ComparisonSummary } from '../../types/index.js';
import { FormattedText } from './FormattedText.js';

interface ComparisonCardProps {
  comparison: ComparisonSummary;
  bodyText?: string;
  isMock?: boolean;
  onOpenCompanyDetail: (companyName: string) => void;
  onOpenSourceDetail: (companyId: string) => void;
}

export const ComparisonCard: React.FC<ComparisonCardProps> = ({
  comparison,
  bodyText,
  isMock = false,
  onOpenCompanyDetail,
  onOpenSourceDetail,
}) => {
  return (
    <div className="space-y-4 max-w-3xl font-sans">
      {/* Header */}
      <div className="flex items-start gap-3">
        <div className="w-8 h-8 rounded-full bg-teal-50 flex items-center justify-center shrink-0 text-[#008e96] mt-0.5">
          <BarChart2 className="w-4 h-4" />
        </div>
        <div className="space-y-1">
          <h2 className="text-base sm:text-lg font-bold text-slate-900 leading-snug">
            {comparison.company1.name} vs {comparison.company2.name} 핵심 실적 비교
          </h2>
          <p className="text-xs text-slate-500 font-mono">
            동일 기준 비교 · 최근 연간 · 연결재무제표 · {isMock ? '예시 데이터' : '실시간 공시·재무'}
          </p>
        </div>
      </div>

      {/* Main Card */}
      <div className="p-4 sm:p-5 bg-white border border-slate-200 rounded-2xl shadow-2xs space-y-4">
        {/* Table */}
        <div className="overflow-x-auto border border-slate-100 rounded-xl">
          <table className="w-full text-xs text-left border-collapse">
            <thead>
              <tr className="bg-slate-50/80 border-b border-slate-200 text-slate-700 font-bold">
                <th className="py-2.5 px-3"></th>
                <th className="py-2.5 px-3 text-center">{comparison.company1.name}</th>
                <th className="py-2.5 px-3 text-center">{comparison.company2.name}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {comparison.metricRows.map((row, idx) => (
                <tr key={idx} className="hover:bg-slate-50/60 transition-colors">
                  <td className="py-2.5 px-3 font-medium text-slate-600 w-32">{row.label}</td>
                  <td
                    className={`py-2.5 px-3 text-center font-mono tabular-nums ${
                      row.isHighlight ? 'text-[#008e96] font-bold text-sm' : 'text-slate-900 font-semibold'
                    }`}
                  >
                    {row.company1Value}
                  </td>
                  <td
                    className={`py-2.5 px-3 text-center font-mono tabular-nums ${
                      row.isHighlight ? 'text-[#008e96] font-bold text-sm' : 'text-slate-900 font-semibold'
                    }`}
                  >
                    {row.company2Value}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        {/* Natural Language Explanation from Groq */}
        {bodyText && (
          <div className="pt-1">
            <FormattedText text={bodyText} />
          </div>
        )}

        {/* Comparison Insight block */}
        <div className="p-3.5 bg-slate-50 border border-slate-200 rounded-xl space-y-2 text-xs">
          <div className="flex items-start gap-2.5">
            <span className="font-bold text-teal-800 shrink-0 w-16">성장 폭</span>
            <span className="text-slate-400">|</span>
            <span className="text-slate-700 font-medium">{comparison.growthVerdict}</span>
          </div>

          <div className="flex items-start gap-2.5">
            <span className="font-bold text-teal-800 shrink-0 w-16">현재 규모</span>
            <span className="text-slate-400">|</span>
            <span className="text-slate-700 font-medium">{comparison.scaleVerdict}</span>
          </div>
        </div>

        {/* Info callout */}
        <div className="flex items-center gap-2 p-2.5 bg-teal-50/50 border border-teal-100 rounded-lg text-xs text-teal-900">
          <Info className="w-4 h-4 text-[#008e96] shrink-0" />
          <span>{comparison.disclaimer || '실적 차이와 투자 매력은 구분해 살펴봅니다.'}</span>
        </div>

        {/* Sources and Action Buttons */}
        <div className="pt-2 border-t border-slate-100 space-y-3">
          <div className="text-[11px] text-slate-500 flex items-center gap-2">
            <span>출처:</span>
            <button
              onClick={() => onOpenSourceDetail(comparison.company1.id)}
              className="text-[#008e96] hover:underline cursor-pointer"
            >
              {comparison.company1.name} {isMock ? '예시 재무자료 [1]' : '재무제표 [1]'}
            </button>
            <span>·</span>
            <button
              onClick={() => onOpenSourceDetail(comparison.company2.id)}
              className="text-[#008e96] hover:underline cursor-pointer"
            >
              {comparison.company2.name} {isMock ? '예시 재무자료 [2]' : '재무제표 [2]'}
            </button>
          </div>

          <div className="flex items-center gap-2 text-xs">
            <button
              type="button"
              onClick={() => onOpenCompanyDetail(comparison.company1.name)}
              className="flex-1 flex items-center justify-center gap-1.5 py-2 px-3 bg-white border border-slate-300 hover:border-slate-400 rounded-lg font-medium text-slate-800 transition-colors cursor-pointer"
            >
              <FileText className="w-3.5 h-3.5 text-slate-500" />
              <span>{comparison.company1.name} 자료 보기</span>
            </button>

            <button
              type="button"
              onClick={() => onOpenCompanyDetail(comparison.company2.name)}
              className="flex-1 flex items-center justify-center gap-1.5 py-2 px-3 bg-white border border-slate-300 hover:border-slate-400 rounded-lg font-medium text-slate-800 transition-colors cursor-pointer"
            >
              <FileText className="w-3.5 h-3.5 text-slate-500" />
              <span>{comparison.company2.name} 자료 보기</span>
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
