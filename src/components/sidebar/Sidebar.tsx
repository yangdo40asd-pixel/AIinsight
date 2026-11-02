import React from 'react';
import { MessageSquare, Plus, Compass, ChevronRight, X } from 'lucide-react';
import { HealthResponse, Theme } from '../../types/index.js';

interface SidebarProps {
  isOpen: boolean;
  onClose: () => void;
  onNewChat: () => void;
  onSelectTheme: (themeName: string) => void;
  themes: Theme[];
  currentThemeId: string | null;
  health: HealthResponse | null;
}

export const Sidebar: React.FC<SidebarProps> = ({
  isOpen,
  onClose,
  onNewChat,
  onSelectTheme,
  themes,
  currentThemeId,
  health,
}) => {
  return (
    <>
      {/* Mobile backdrop */}
      {isOpen && (
        <div
          className="fixed inset-0 z-40 bg-slate-900/30 backdrop-blur-xs md:hidden"
          onClick={onClose}
        />
      )}

      <aside
        className={`fixed md:static inset-y-0 left-0 z-50 flex flex-col w-64 bg-slate-50 border-r border-slate-200 transition-transform duration-200 ease-in-out shrink-0 ${
          isOpen ? 'translate-x-0' : '-translate-x-full md:translate-x-0'
        }`}
      >
        {/* Top Header */}
        <div className="flex items-center justify-between p-4 border-b border-slate-200">
          <button
            onClick={() => {
              onNewChat();
              onClose();
            }}
            className="flex items-center justify-center gap-2 w-full py-2 px-3 text-xs font-medium text-slate-800 bg-white border border-slate-200 rounded-lg shadow-2xs hover:bg-slate-100 hover:border-slate-300 transition-all cursor-pointer"
          >
            <Plus className="w-4 h-4 text-slate-600" />
            <span>새로운 대화 시작</span>
          </button>
          <button
            onClick={onClose}
            className="p-1.5 ml-2 text-slate-400 hover:text-slate-700 md:hidden"
            aria-label="닫기"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Section 1: Themes catalog */}
        <div className="flex-1 overflow-y-auto p-3 space-y-5">
          <div>
            <div className="flex items-center gap-1.5 px-2 mb-2 text-xs font-semibold text-slate-500 uppercase tracking-wider">
              <Compass className="w-3.5 h-3.5" />
              <span>핵심 테마 탐색</span>
            </div>
            <div className="space-y-1">
              {themes.map((theme) => {
                const isActive = theme.id === currentThemeId;
                return (
                  <button
                    key={theme.id}
                    onClick={() => {
                      onSelectTheme(theme.name);
                      onClose();
                    }}
                    className={`flex items-center justify-between w-full px-2.5 py-2 text-xs font-medium rounded-lg text-left transition-colors cursor-pointer ${
                      isActive
                        ? 'bg-slate-200 text-slate-900 font-semibold'
                        : 'text-slate-700 hover:bg-slate-100'
                    }`}
                  >
                    <span className="truncate">{theme.name}</span>
                    <ChevronRight className="w-3.5 h-3.5 text-slate-400 shrink-0" />
                  </button>
                );
              })}
            </div>
          </div>

          {/* Section 2: Quick Scenarios */}
          <div>
            <div className="flex items-center gap-1.5 px-2 mb-2 text-xs font-semibold text-slate-500 uppercase tracking-wider">
              <MessageSquare className="w-3.5 h-3.5" />
              <span>대표 대화 시나리오</span>
            </div>
            <div className="space-y-1">
              {[
                { title: '로봇 테마 → 두산로보틱스', query: '두산로보틱스는 요즘 어때?' },
                { title: '로봇 관련주 실적 비교', query: '로봇 기업들 실적 비교해줘' },
                { title: '2차전지 배터리 현황', query: '삼성SDI는 요즘 어때?' },
                { title: 'AI 반도체 및 HBM 장비', query: 'AI 반도체 관련주 알려줘' },
                { title: '전력 인프라 및 변압기', query: '전력 인프라 관련주 알려줘' },
              ].map((item, idx) => (
                <button
                  key={idx}
                  onClick={() => {
                    onSelectTheme(item.query);
                    onClose();
                  }}
                  className="w-full text-left px-2.5 py-1.5 text-xs text-slate-600 hover:text-slate-900 hover:bg-slate-100 rounded-md transition-colors truncate block cursor-pointer"
                >
                  {item.title}
                </button>
              ))}
            </div>
          </div>
        </div>

        {/* Footer: Honest System & Data Mode State */}
        <div className="p-3.5 border-t border-slate-200 bg-white/70 text-xs text-slate-500 space-y-1.5">
          <div className="flex items-center justify-between">
            <span className="font-medium text-slate-700">엔진 상태</span>
            <span className="font-mono text-slate-600">
              {health?.groqConfigured ? `Groq (${health.groqModel})` : 'Mock Engine'}
            </span>
          </div>
          <div className="flex items-center justify-between">
            <span className="font-medium text-slate-700">데이터 기준</span>
            <span>{health?.dataMode === 'live' ? '실시간 연동' : '검증된 예시 데이터'}</span>
          </div>
          <p className="text-[11px] text-slate-400 pt-1 border-t border-slate-100 leading-relaxed">
            실제 투자 판단 전 금융감독원 전자공시(DART)와 최신 공시 원문을 필히 확인하세요.
          </p>
        </div>
      </aside>
    </>
  );
};
