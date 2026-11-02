import React, { useState } from 'react';
import { BarChart2, FileText, ChevronRight, Plus } from 'lucide-react';
import { ThemeRoleCompany } from '../../types/index.js';
import { FormattedText } from './FormattedText.js';

interface ThemeCompaniesListProps {
  headline?: string;
  subhead?: string;
  companies: ThemeRoleCompany[];
  onSelectCompany: (companyName: string) => void;
  onOpenSourceDetail: (companyId: string) => void;
  onLoadMore?: () => void;
}

export const ThemeCompaniesList: React.FC<ThemeCompaniesListProps> = ({
  headline = '반도체, 기업마다 맡는 역할이 다릅니다.',
  subhead = '칩을 만드는 기업부터 생산 장비를 공급하는 기업까지 살펴볼 수 있습니다.',
  companies,
  onSelectCompany,
  onOpenSourceDetail,
}) => {
  const [visibleCount, setVisibleCount] = useState(3);

  const displayedCompanies = companies.slice(0, visibleCount);
  const hasMore = visibleCount < companies.length;

  return (
    <div className="space-y-4 max-w-3xl font-sans">
      {/* Header */}
      <div className="flex items-start gap-3">
        <div className="w-8 h-8 rounded-full bg-teal-50 flex items-center justify-center shrink-0 text-[#008e96] mt-0.5">
          <BarChart2 className="w-4 h-4" />
        </div>
        <div className="space-y-1.5 flex-1">
          <h2 className="text-base sm:text-lg font-bold text-slate-900 leading-snug">
            {headline}
          </h2>
          <FormattedText text={subhead} compact />
        </div>
      </div>

      {/* Cards List */}
      <div className="space-y-3 pt-1">
        {displayedCompanies.map((item) => (
          <div
            key={item.id}
            className="p-4 sm:p-5 bg-white border border-slate-200 rounded-2xl shadow-2xs space-y-4 hover:border-slate-300 transition-all"
          >
            {/* Top row: Company name + Role Tag */}
            <div className="flex items-center gap-2.5">
              <h3 className="text-base font-bold text-slate-900 tracking-tight">
                {item.name}
              </h3>
              <span className="px-2 py-0.5 text-xs font-medium text-[#008e96] bg-[#e5f6f5] rounded-md">
                {item.roleTag}
              </span>
            </div>

            {/* 2-Column Question/Answer Layout */}
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-xs pt-1">
              <div className="space-y-1">
                <span className="text-slate-400 block font-medium">어떤 사업인가요?</span>
                <p className="font-semibold text-slate-900 leading-relaxed text-sm">
                  {item.whatBusiness}
                </p>
              </div>

              <div className="space-y-1">
                <span className="text-slate-400 block font-medium">테마와의 연결</span>
                <p className="text-slate-700 leading-relaxed text-sm">
                  {item.themeConnection}
                </p>
              </div>
            </div>

            {/* Action buttons */}
            <div className="flex items-center justify-between pt-2 border-t border-slate-100 text-xs">
              <button
                type="button"
                onClick={() => onOpenSourceDetail(item.id)}
                className="inline-flex items-center gap-1.5 text-slate-600 hover:text-slate-900 font-medium transition-colors cursor-pointer"
              >
                <FileText className="w-3.5 h-3.5 text-slate-400" />
                <span>사업 근거 {item.evidenceCount}개</span>
                <ChevronRight className="w-3 h-3 text-slate-400" />
              </button>

              <button
                type="button"
                onClick={() => onSelectCompany(item.name)}
                className="inline-flex items-center gap-1 px-3 py-1.5 text-xs font-semibold text-[#008e96] bg-white border border-[#008e96] hover:bg-[#e5f6f5] rounded-lg transition-colors cursor-pointer"
              >
                <span>이 기업 살펴보기</span>
                <ChevronRight className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
        ))}
      </div>

      {/* "+ 관련 기업 더 보기" Button */}
      {hasMore && (
        <div className="pt-1 text-center">
          <button
            type="button"
            onClick={() => setVisibleCount((prev) => prev + 2)}
            className="inline-flex items-center gap-1.5 px-4 py-2 text-xs font-semibold text-[#008e96] hover:text-[#00737a] bg-white border border-slate-200 hover:border-slate-300 rounded-full transition-all cursor-pointer shadow-2xs"
          >
            <Plus className="w-4 h-4" />
            <span>관련 기업 더 보기</span>
          </button>
        </div>
      )}
    </div>
  );
};
