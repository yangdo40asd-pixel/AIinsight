import React from 'react';
import { X, FileText, ExternalLink } from 'lucide-react';
import { SourceDetail } from '../../types/index.js';

interface SourceDrawerProps {
  isOpen: boolean;
  onClose: () => void;
  sourceDetail: SourceDetail | null;
}

export const SourceDrawer: React.FC<SourceDrawerProps> = ({
  isOpen,
  onClose,
  sourceDetail,
}) => {
  if (!isOpen || !sourceDetail) return null;

  return (
    <>
      {/* Backdrop for mobile */}
      <div
        className="fixed inset-0 z-50 bg-slate-900/30 backdrop-blur-2xs md:hidden"
        onClick={onClose}
      />

      <aside className="fixed inset-y-0 right-0 z-50 w-full sm:w-[420px] bg-white border-l border-slate-200 flex flex-col shadow-2xl transition-all font-sans">
        {/* Header */}
        <div className="p-4 border-b border-slate-200 flex items-start justify-between">
          <div className="space-y-0.5">
            <h3 className="text-base font-bold text-slate-900 tracking-tight">
              출처 확인
            </h3>
            <p className="text-xs text-slate-500">
              이 답변에 사용된 근거
            </p>
          </div>
          <button
            onClick={onClose}
            className="p-1.5 text-slate-400 hover:text-slate-700 rounded-md transition-colors cursor-pointer"
            aria-label="닫기"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Content Body */}
        <div className="flex-1 overflow-y-auto p-4 space-y-5">
          {/* Document Title Header */}
          <div className="p-3.5 bg-white border border-slate-200 rounded-xl space-y-3 shadow-2xs">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <FileText className="w-4 h-4 text-slate-600" />
                <span className="text-xs font-bold text-slate-900">
                  {sourceDetail.documentTitle}
                </span>
              </div>
              {sourceDetail.isMock && (
                <span className="px-2 py-0.5 text-[11px] font-medium text-blue-700 bg-blue-50 border border-blue-200 rounded-sm">
                  예시 자료
                </span>
              )}
            </div>

            {/* Metadata Table */}
            <table className="w-full text-xs border-collapse">
              <tbody className="divide-y divide-slate-100 text-slate-600">
                <tr>
                  <td className="py-1.5 text-slate-400 w-24">자료 종류</td>
                  <td className="py-1.5 font-medium text-slate-800">{sourceDetail.category}</td>
                </tr>
                <tr>
                  <td className="py-1.5 text-slate-400">보고 기간</td>
                  <td className="py-1.5 font-medium text-slate-800">{sourceDetail.reportingPeriod}</td>
                </tr>
                <tr>
                  <td className="py-1.5 text-slate-400">회계 기준</td>
                  <td className="py-1.5 font-medium text-slate-800">{sourceDetail.accountingStandard}</td>
                </tr>
                <tr>
                  <td className="py-1.5 text-slate-400">자료 기준</td>
                  <td className="py-1.5 font-medium text-slate-800">{sourceDetail.sourceAsOf}</td>
                </tr>
                <tr>
                  <td className="py-1.5 text-slate-400">조회 시각</td>
                  <td className="py-1.5 font-medium text-slate-800">{sourceDetail.queryTime}</td>
                </tr>
              </tbody>
            </table>
          </div>

          {/* 인용한 내용 */}
          <div className="space-y-2">
            <h4 className="text-xs font-bold text-slate-900">인용한 내용</h4>
            <div className="p-3.5 bg-[#e5f6f5] border-l-3 border-[#008e96] rounded-r-xl space-y-1 text-xs font-medium text-slate-800">
              {sourceDetail.citedFacts.map((fact, idx) => (
                <div key={idx} className="flex items-center justify-between font-mono">
                  <span>{fact.label}</span>
                  <span className="font-bold text-slate-900">{fact.value}</span>
                </div>
              ))}
            </div>
          </div>

          {/* 계산한 값 */}
          {sourceDetail.calculationFormula && (
            <div className="space-y-2">
              <h4 className="text-xs font-bold text-slate-900">계산한 값</h4>
              <div className="p-3.5 bg-slate-50 border border-slate-200 rounded-xl space-y-1 text-xs">
                <div className="font-mono font-bold text-[#008e96] text-sm">
                  {sourceDetail.calculationFormula}
                </div>
                {sourceDetail.calculationDescription && (
                  <p className="text-[11px] text-slate-500">
                    {sourceDetail.calculationDescription}
                  </p>
                )}
              </div>
            </div>
          )}

          {/* 원문 보기 버튼 (Live 실데이터에 실제 URL이 있는 경우에만 활성화) */}
          <div className="pt-2 space-y-2 text-center">
            {sourceDetail.originalUrl && !sourceDetail.isMock ? (
              <a
                href={sourceDetail.originalUrl}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center justify-center gap-1.5 w-full py-2.5 px-4 text-xs font-semibold text-[#008e96] bg-white border border-[#008e96] hover:bg-[#e5f6f5] rounded-xl transition-colors cursor-pointer shadow-2xs"
              >
                <span>원문 보기</span>
                <ExternalLink className="w-3.5 h-3.5" />
              </a>
            ) : (
              <div className="p-2.5 bg-slate-50 border border-slate-200 rounded-xl text-center">
                <span className="text-xs text-slate-400 font-medium">
                  가상 테스트 자료 (외부 원문 링크 없음)
                </span>
              </div>
            )}
          </div>
        </div>
      </aside>
    </>
  );
};
