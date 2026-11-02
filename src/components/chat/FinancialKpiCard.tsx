import React from 'react';
import { BarChart2, FileText, ArrowRight, PanelRight } from 'lucide-react';
import { AnalysisResult } from '../../types/index.js';
import { FormattedText } from './FormattedText.js';

interface FinancialKpiCardProps {
  headline?: string;
  bodyText?: string;
  keyMetrics?: AnalysisResult['keyMetrics'];
  onOpenSourceDetail: () => void;
  onOpenCanvas?: () => void;
  metaText?: string;
  isIncreasedProfitQuery?: boolean;
  isMock?: boolean;
  sourceAsOf?: string;
}

export const FinancialKpiCard: React.FC<FinancialKpiCardProps> = ({
  headline,
  bodyText,
  keyMetrics,
  onOpenSourceDetail,
  onOpenCanvas,
  metaText,
  isIncreasedProfitQuery,
  isMock = false,
  sourceAsOf,
}) => {
  const effectiveMetaText =
    metaText ||
    `${sourceAsOf ? `${sourceAsOf} 기준` : '2025년 연간'} · 연결 · ${isMock ? '예시 데이터' : '실시간 공시·시세'}`;

  return (
    <div className="space-y-3 max-w-2xl font-sans">
      {/* Header */}
      <div className="flex items-start gap-3">
        <div className="w-8 h-8 rounded-full bg-teal-50 flex items-center justify-center shrink-0 text-[#008e96] mt-0.5">
          <BarChart2 className="w-4 h-4" />
        </div>
        <div className="space-y-2 flex-1">
          {headline && (
            <h2 className="text-base sm:text-lg font-bold text-slate-900 leading-snug">
              {headline}
            </h2>
          )}

          {/* Main Card */}
          <div className="p-4 sm:p-5 bg-white border border-slate-200 rounded-2xl shadow-2xs space-y-3">
            {/* Case 1: 2-column KPI Card (매출 / 영업이익) */}
            {keyMetrics?.revenue && keyMetrics?.operatingIncome && !keyMetrics.costRatio && !isIncreasedProfitQuery && (
              <div className="grid grid-cols-2 gap-3 p-4 bg-slate-50 border border-slate-100 rounded-xl">
                <div className="space-y-1">
                  <span className="text-xs font-medium text-slate-500">매출</span>
                  <div className="text-xl sm:text-2xl font-extrabold text-[#008e96] font-mono tabular-nums">
                    {keyMetrics.revenue.changeText !== '-' ? keyMetrics.revenue.changeText : keyMetrics.revenue.value}
                  </div>
                  {keyMetrics.revenue.changeText !== '-' && (
                    <div className="text-xs text-slate-500 font-mono">{keyMetrics.revenue.value}</div>
                  )}
                </div>

                <div className="space-y-1">
                  <span className="text-xs font-medium text-slate-500">영업이익</span>
                  <div className="text-xl sm:text-2xl font-extrabold text-[#008e96] font-mono tabular-nums">
                    {keyMetrics.operatingIncome.changeText !== '-'
                      ? keyMetrics.operatingIncome.changeText
                      : keyMetrics.operatingIncome.value}
                  </div>
                  {keyMetrics.operatingIncome.changeText !== '-' && (
                    <div className="text-xs text-slate-500 font-mono">{keyMetrics.operatingIncome.value}</div>
                  )}
                </div>
              </div>
            )}

            {/* Case 2: Cost of Sales Ratio vs Margin Ratio */}
            {keyMetrics?.costRatio && keyMetrics?.operatingMargin && (
              <div className="grid grid-cols-2 gap-3 p-4 bg-slate-50 border border-slate-100 rounded-xl">
                <div className="space-y-1">
                  <span className="text-xs font-medium text-slate-500">매출원가율</span>
                  <div className="text-lg sm:text-xl font-bold font-mono tabular-nums text-slate-800 flex items-center gap-1.5">
                    <span className="text-slate-500">{keyMetrics.costRatio.before}</span>
                    <ArrowRight className="w-4 h-4 text-slate-400" />
                    <span className="text-[#008e96]">{keyMetrics.costRatio.after}</span>
                  </div>
                </div>

                <div className="space-y-1">
                  <span className="text-xs font-medium text-slate-500">영업이익률</span>
                  <div className="text-lg sm:text-xl font-bold font-mono tabular-nums text-slate-800 flex items-center gap-1.5">
                    <span className="text-slate-500">{keyMetrics.operatingMargin.before}</span>
                    <ArrowRight className="w-4 h-4 text-slate-400" />
                    <span className="text-[#008e96]">{keyMetrics.operatingMargin.after}</span>
                  </div>
                </div>
              </div>
            )}

            {/* Case 2b: Operating Margin only (when costOfSalesRatio is not in live feed) */}
            {!keyMetrics?.costRatio && keyMetrics?.operatingMargin && (
              <div className="p-4 bg-slate-50 border border-slate-100 rounded-xl space-y-1">
                <span className="text-xs font-medium text-slate-500">영업이익률 변화</span>
                <div className="text-lg sm:text-xl font-bold font-mono tabular-nums text-slate-800 flex items-center gap-2 pt-0.5">
                  <span className="text-slate-500">{keyMetrics.operatingMargin.before}</span>
                  <ArrowRight className="w-4 h-4 text-slate-400" />
                  <span className="text-[#008e96]">{keyMetrics.operatingMargin.after}</span>
                </div>
              </div>
            )}

            {/* Case 3: Specific profit increase */}
            {isIncreasedProfitQuery && keyMetrics?.operatingIncome && (
              <div className="p-4 bg-slate-50 border border-slate-100 rounded-xl space-y-1">
                <span className="text-xs font-medium text-slate-500">영업이익 (연결 기준)</span>
                <div className="text-lg sm:text-xl font-bold font-mono tabular-nums text-slate-800 flex items-center gap-3 pt-1">
                  <div>
                    <span className="text-[11px] text-slate-400 block font-sans">최근 연간 영업이익</span>
                    <span className="text-[#008e96] font-extrabold text-2xl">
                      {keyMetrics.operatingIncome.value} ({keyMetrics.operatingIncome.changeText})
                    </span>
                  </div>
                </div>
              </div>
            )}

            {/* Explanation Prose */}
            {bodyText && <FormattedText text={bodyText} />}

            {/* Metadata and Source / Canvas links */}
            <div className="pt-2 border-t border-slate-100 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-500">
              <span className="font-mono text-[11px] text-slate-400">{effectiveMetaText}</span>
              <div className="flex items-center gap-3">
                <button
                  type="button"
                  onClick={onOpenSourceDetail}
                  className="inline-flex items-center gap-1 text-[#008e96] hover:underline font-medium cursor-pointer"
                >
                  <FileText className="w-3.5 h-3.5" />
                  <span>{isMock ? '예시 재무자료 [1]' : '실시간 공시·재무 출처'}</span>
                </button>
                {onOpenCanvas && (
                  <button
                    type="button"
                    onClick={onOpenCanvas}
                    className="inline-flex items-center gap-1 text-[#008e96] hover:underline font-medium cursor-pointer"
                  >
                    <PanelRight className="w-3.5 h-3.5" />
                    <span>상세 캔버스 열기</span>
                  </button>
                )}
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
