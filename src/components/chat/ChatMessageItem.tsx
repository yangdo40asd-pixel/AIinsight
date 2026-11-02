import React from 'react';
import { BarChart2, User, ArrowRight, PanelRight } from 'lucide-react';
import { ConversationMessage } from '../../types/index.js';
import { ThemeCompaniesList } from './ThemeCompaniesList.js';
import { ComparisonCard } from './ComparisonCard.js';
import { FinancialKpiCard } from './FinancialKpiCard.js';
import { CompanyAnalysisCard } from './CompanyAnalysisCard.js';
import { FormattedText, cleanMarkdownArtifacts } from './FormattedText.js';

interface ChatMessageItemProps {
  message: ConversationMessage;
  onOpenCanvas: (resultId?: string, tab?: 'stock' | 'financials' | 'news') => void;
  onOpenSourceDrawer: (sourceIdOrCompanyId: string) => void;
  onSelectSuggestion: (question: string) => void;
  isCanvasActive: boolean;
}

export const ChatMessageItem: React.FC<ChatMessageItemProps> = ({
  message,
  onOpenCanvas,
  onOpenSourceDrawer,
  onSelectSuggestion,
}) => {
  const isUser = message.role === 'user';

  if (isUser) {
    return (
      <div className="flex justify-end gap-3 max-w-3xl ml-auto mb-6">
        <div className="flex flex-col items-end max-w-[85%]">
          <div className="py-2.5 px-4 bg-[#e7f1ff] text-slate-900 rounded-2xl rounded-tr-xs text-sm leading-relaxed shadow-2xs font-sans">
            {message.content}
          </div>
          <span className="text-[11px] text-slate-400 mt-1 font-mono tabular-nums">
            {message.timestamp}
          </span>
        </div>
        <div className="w-8 h-8 rounded-full bg-slate-200 flex items-center justify-center shrink-0 text-slate-600 mt-0.5">
          <User className="w-4 h-4" />
        </div>
      </div>
    );
  }

  const analysis = message.analysisResult;
  const isIncreasedProfitQuery =
    message.content.includes('영업이익은 전년 대비') ||
    message.headline?.includes('영업이익은 전년 대비') ||
    message.headline?.includes('최근 영업손익은');

  return (
    <div className="flex flex-col max-w-3xl mr-auto mb-7 w-full font-sans">
      {/* 1. Theme Companies List Card (Matching 04_테마탐색결과.png) */}
      {analysis?.themeCompanies && analysis.themeCompanies.length > 0 && message.intent === 'theme_discovery' ? (
        <ThemeCompaniesList
          headline={analysis.summaryHeadline}
          subhead={message.content}
          companies={analysis.themeCompanies}
          onSelectCompany={(name) => onSelectSuggestion(`${name}를 분석해줘`)}
          onOpenSourceDetail={(cid) => onOpenSourceDrawer(cid)}
        />
      ) : message.intent === 'comparison' && analysis?.comparison ? (
        /* 2. Company Comparison Card (Matching 06_기업비교.png) */
        <ComparisonCard
          comparison={analysis.comparison}
          bodyText={message.content}
          isMock={analysis.mode === 'mock'}
          onOpenCompanyDetail={(name) => onSelectSuggestion(`${name}를 분석해줘`)}
          onOpenSourceDetail={(cid) => onOpenSourceDrawer(cid)}
        />
      ) : analysis?.observationPoints && analysis.observationPoints.length > 0 && message.intent === 'company_assessment' ? (
        /* 3. Company Comprehensive Analysis Card (Matching 두번째화면.png) */
        <CompanyAnalysisCard
          companyName={message.subject?.companyName || analysis.subject?.companyName || '기업'}
          bodyText={message.content}
          result={analysis}
          onOpenCanvas={() => onOpenCanvas(message.resultId || undefined, 'financials')}
          onOpenSourceDetail={(sid) =>
            onOpenSourceDrawer(sid || message.subject?.companyId || analysis.subject?.companyId || 'hanbit-semi')
          }
          onSelectAction={(q) => onSelectSuggestion(q)}
        />
      ) : analysis?.keyMetrics ? (
        /* 4. Financial KPI Card (Matching 05_연속대화.png) */
        <FinancialKpiCard
          headline={message.headline}
          bodyText={message.content}
          keyMetrics={analysis.keyMetrics}
          isIncreasedProfitQuery={isIncreasedProfitQuery}
          isMock={analysis.mode === 'mock'}
          sourceAsOf={message.sourceAsOf}
          onOpenCanvas={() => onOpenCanvas(message.resultId || undefined, 'financials')}
          onOpenSourceDetail={() => onOpenSourceDrawer(message.subject?.companyId || analysis.subject?.companyId || 'hanbit-semi')}
        />
      ) : (
        /* 5. Standard Text Answer (e.g. 한 문장 쉽게 재설명 / 금융 용어 정의) */
        <div className="flex gap-3 max-w-2xl">
          <div className="w-8 h-8 rounded-full bg-teal-50 flex items-center justify-center shrink-0 text-[#008e96] mt-0.5">
            <BarChart2 className="w-4 h-4" />
          </div>

          <div className="flex-1 space-y-3">
            <div className="p-4 sm:p-5 bg-white border border-slate-200 rounded-2xl rounded-tl-xs shadow-2xs space-y-2.5">
              {message.headline && (
                <h3 className="text-base font-bold text-slate-900 leading-snug">
                  {cleanMarkdownArtifacts(message.headline)}
                </h3>
              )}
              <FormattedText text={message.content} />

              {message.canvas?.available && (
                <div className="pt-2 border-t border-slate-100 flex items-center justify-between text-xs text-slate-500 font-mono">
                  {message.sourceAsOf ? <span>기준: {message.sourceAsOf}</span> : <span />}
                  <button
                    onClick={() => onOpenCanvas(message.resultId || undefined)}
                    className="inline-flex items-center gap-1 text-[#008e96] hover:underline font-sans font-medium cursor-pointer"
                  >
                    <PanelRight className="w-3.5 h-3.5" />
                    <span>상세 캔버스 열기</span>
                  </button>
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Suggested Next Questions */}
      {message.suggestions && message.suggestions.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5 pt-2 pl-11">
          {message.suggestions.map((sug, idx) => (
            <button
              key={idx}
              onClick={() => onSelectSuggestion(sug.question)}
              className="inline-flex items-center gap-1 px-3 py-1 text-xs font-medium bg-white text-slate-700 hover:text-slate-950 hover:bg-slate-50 border border-slate-200 rounded-lg shadow-2xs transition-colors cursor-pointer"
            >
              <span>{sug.label}</span>
              <ArrowRight className="w-3 h-3 text-slate-400" />
            </button>
          ))}
        </div>
      )}
    </div>
  );
};
