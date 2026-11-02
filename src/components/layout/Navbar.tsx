import React from 'react';
import { BarChart2, Plus } from 'lucide-react';

interface NavbarProps {
  onNewChat: () => void;
  dataMode?: 'mock' | 'live';
}

export const Navbar: React.FC<NavbarProps> = ({ onNewChat, dataMode = 'mock' }) => {
  return (
    <header className="flex items-center justify-between px-6 py-3 bg-white border-b border-slate-200 shrink-0">
      {/* Brand Zone */}
      <div className="flex items-center gap-2.5">
        <div className="flex items-center gap-1.5 text-[#008e96]">
          <BarChart2 className="w-5 h-5 stroke-[2.5]" />
          <span className="text-base font-bold tracking-tight text-slate-900 select-none">
            테마주 인사이트
          </span>
        </div>
        {dataMode === 'live' ? (
          <span className="inline-flex items-center gap-1.5 px-2 py-0.5 text-[11px] font-medium text-emerald-800 bg-emerald-50 border border-emerald-200 rounded-sm">
            <span className="w-1.5 h-1.5 rounded-full bg-emerald-500 animate-pulse" />
            실시간 금융 연동
          </span>
        ) : (
          <span className="px-2 py-0.5 text-[11px] font-medium text-slate-600 bg-slate-100 rounded-sm">
            예시 데이터
          </span>
        )}
      </div>

      {/* Action Zone: + 새 대화 */}
      <button
        onClick={onNewChat}
        className="flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-white bg-[#008e96] hover:bg-[#00777e] rounded-lg transition-colors shadow-2xs cursor-pointer"
      >
        <Plus className="w-3.5 h-3.5" />
        <span>새 대화</span>
      </button>
    </header>
  );
};
