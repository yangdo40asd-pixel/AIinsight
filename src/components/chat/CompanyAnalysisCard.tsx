import React from 'react';
import { BarChart2, Lightbulb, ExternalLink, ChevronRight } from 'lucide-react';
import { AnalysisResult } from '../../types/index.js';
import { FormattedText } from './FormattedText.js';

interface CompanyAnalysisCardProps {
  companyName: string;
  bodyText?: string;
  result: AnalysisResult;
  onOpenCanvas: () => void;
  onOpenSourceDetail: (sourceId?: string) => void;
  onSelectAction: (question: string) => void;
}

export const CompanyAnalysisCard: React.FC<CompanyAnalysisCardProps> = ({
  companyName,
  bodyText,
  result,
  onOpenCanvas,
  onOpenSourceDetail,
  onSelectAction,
}) => {
  const isMock = result.mode === 'mock';
  const revVal = result.keyMetrics?.revenue?.value || '-';
  const revChange = result.keyMetrics?.revenue?.changeText || '-';
  const opVal = result.keyMetrics?.operatingIncome?.value || '-';
  const opChange = result.keyMetrics?.operatingIncome?.changeText || '-';

  const annualFacts = result.facts.filter(
    (f) => f.periodType === 'annual' || (!f.periodType && !f.period.includes('Q') && !f.period.includes('분기'))
  );
  const margin2024 = annualFacts.find((f) => f.metric === 'operatingMargin' && f.period.includes('2024'))?.formattedValue;
  const margin2025 = annualFacts.find((f) => f.metric === 'operatingMargin' && f.period.includes('2025'))?.formattedValue;

  const isOpNegative = opChange.includes('-') || opChange.includes('적자') || opVal.startsWith('-');

  return (
    <div className="space-y-4 max-w-3xl font-sans">
      {/* Header */}
      <div className="flex items-start gap-3">
        <div className="flex flex-col items-center">
          <div className="w-8 h-8 rounded-full bg-teal-50 flex items-center justify-center text-[#008e96]">
            <BarChart2 className="w-4 h-4" />
          </div>
          <span className="text-[10px] font-bold text-slate-500 mt-0.5">인사이트</span>
        </div>

        <div className="space-y-1">
          <div className="text-xs text-slate-400 font-medium">
            {companyName} 분석 · 연간 실적 · 최근 주요 소식
          </div>
          <h2 className="text-lg sm:text-xl font-extrabold text-slate-900 leading-snug">
            {result.summaryHeadline || `${companyName}의 핵심 실적과 최근 흐름을 분석했습니다.`}
          </h2>
        </div>
      </div>

      {/* Block 1: 실적 흐름 */}
      <div className="p-5 bg-white border border-slate-200 rounded-2xl shadow-2xs space-y-3.5">
        <div className="flex items-center justify-between text-xs">
          <h3 className="font-bold text-slate-900 text-sm">실적 흐름</h3>
          <span className="text-slate-400 font-mono text-[11px]">
            2025년 연간 · 연결 기준 · {isMock ? '예시 데이터' : '실시간 공시·재무'}
          </span>
        </div>

        <div className="grid grid-cols-2 gap-4 pt-1">
          <div className="space-y-0.5">
            <span className="text-xs text-slate-500 font-medium">매출</span>
            <div className="text-xl sm:text-2xl font-bold font-mono text-slate-900">
              {revVal}
            </div>
            <div className="text-xs font-bold text-[#008e96] font-mono">
              {revChange !== '-' ? `전년 대비 ${revChange}` : '최근 연간 기준'}
            </div>
          </div>

          <div className="space-y-0.5">
            <span className="text-xs text-slate-500 font-medium">영업이익</span>
            <div className="text-xl sm:text-2xl font-bold font-mono text-slate-900">
              {opVal}
            </div>
            <div className={`text-xs font-bold font-mono ${isOpNegative ? 'text-amber-600' : 'text-[#008e96]'}`}>
              {opChange !== '-' ? (opChange.includes('%') ? `전년 대비 ${opChange}` : opChange) : '최근 연간 기준'}
            </div>
          </div>
        </div>

        <div className="pt-2 border-t border-slate-100">
          <FormattedText
            text={
              bodyText ||
              (margin2024 && margin2025
                ? `영업이익률은 ${margin2024}에서 ${margin2025}로 변화했습니다. 매출 흐름과 함께 수익성 추이를 확인해 보세요.`
                : `${companyName}의 최근 연간 매출과 영업손익 추이입니다.`)
            }
          />
        </div>

        <div className="flex justify-end pt-1">
          <button
            type="button"
            onClick={() => onOpenSourceDetail()}
            className="inline-flex items-center gap-1 text-[11px] text-slate-500 hover:text-slate-800 font-medium cursor-pointer"
          >
            <span>출처 · {isMock ? '예시 재무자료' : `${companyName} 재무제표·시세`}</span>
            <ExternalLink className="w-3 h-3" />
          </button>
        </div>
      </div>

      {/* Block 2: 최근 주요 소식 */}
      {result.news && result.news.length > 0 && (
        <div className="p-5 bg-white border border-slate-200 rounded-2xl shadow-2xs space-y-4">
          <h3 className="font-bold text-slate-900 text-sm">최근 주요 소식</h3>

          <div className="space-y-3.5 divide-y divide-slate-100">
            {result.news.slice(0, 2).map((item, idx) => (
              <div key={item.id} className={`${idx > 0 ? 'pt-3.5' : ''} space-y-1`}>
                <div className="flex items-center justify-between gap-2">
                  {item.articleUrl ? (
                    <a
                      href={item.articleUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="font-bold text-slate-900 hover:text-[#008e96] hover:underline text-xs sm:text-sm transition-colors"
                    >
                      {item.title}
                    </a>
                  ) : (
                    <button
                      type="button"
                      onClick={() => onOpenSourceDetail(item.id)}
                      className="font-bold text-slate-900 hover:text-[#008e96] text-left text-xs sm:text-sm transition-colors cursor-pointer"
                    >
                      {item.title}
                    </button>
                  )}
                  <span className="text-[11px] text-slate-400 font-mono shrink-0">
                    {item.publishedAt}
                  </span>
                </div>
                <p className="text-xs text-slate-600 leading-relaxed">
                  {item.snippet}
                </p>
                <div className="flex justify-end pt-0.5">
                  {item.articleUrl ? (
                    <a
                      href={item.articleUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1 text-[11px] text-[#008e96] hover:text-[#006f75] hover:underline font-semibold py-0.5 px-1.5 rounded hover:bg-teal-50/60 transition-colors cursor-pointer"
                      title={`${item.source} 원문 기사 열기`}
                    >
                      <span>{item.source}</span>
                      <ExternalLink className="w-3 h-3" />
                    </a>
                  ) : (
                    <button
                      type="button"
                      onClick={() => onOpenSourceDetail(item.id)}
                      className="inline-flex items-center gap-1 text-[11px] text-[#008e96] hover:text-[#006f75] hover:underline font-semibold py-0.5 px-1.5 rounded hover:bg-teal-50/60 transition-colors cursor-pointer"
                      title="출처 상세 확인"
                    >
                      <span>{item.source}</span>
                      <ExternalLink className="w-3 h-3" />
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Block 3: 함께 볼 점 */}
      {result.observationPoints && result.observationPoints.length > 0 && (
        <div className="p-4 bg-amber-50/60 border border-amber-200/80 rounded-2xl space-y-2">
          <div className="flex items-center gap-1.5 text-amber-900 font-bold text-xs">
            <Lightbulb className="w-4 h-4 text-amber-600" />
            <span>함께 볼 점</span>
          </div>
          <p className="text-xs text-amber-950 leading-relaxed font-medium">
            {result.observationPoints.map((pt, i) => (
              <React.Fragment key={i}>
                {i > 0 && <br />}
                {pt}
              </React.Fragment>
            ))}
          </p>
        </div>
      )}

      {/* Action Buttons */}
      <div className="flex flex-wrap items-center gap-2 pt-1">
        <button
          type="button"
          onClick={onOpenCanvas}
          className="inline-flex items-center gap-1.5 py-2 px-3.5 text-xs font-bold text-[#008e96] bg-white border border-[#008e96] hover:bg-[#e5f6f5] rounded-xl transition-colors shadow-2xs cursor-pointer"
        >
          <BarChart2 className="w-3.5 h-3.5" />
          <span>차트·재무 보기 ↗</span>
        </button>

        <button
          type="button"
          onClick={() =>
            onSelectAction(
              isOpNegative
                ? `${companyName} 영업손익이 변동한 이유는?`
                : `${companyName} 매출과 영업이익 변화 이유는?`
            )
          }
          className="inline-flex items-center gap-1 py-2 px-3.5 text-xs font-medium text-slate-700 bg-white border border-slate-200 hover:bg-slate-50 rounded-xl transition-colors cursor-pointer"
        >
          <span>실적 변화 이유 살펴보기</span>
          <ChevronRight className="w-3.5 h-3.5 text-slate-400" />
        </button>
      </div>
    </div>
  );
};
