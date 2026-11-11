import React from 'react';
import { BarChart2, Plus, BookOpen, History } from 'lucide-react';

export interface SavedConversation {
  conversationId: string;
  title: string;
  updatedAt: number;
}

interface NavbarProps {
  onNewChat: () => void;
  onOpenDocs?: () => void;
  dataMode?: 'mock' | 'live';
  conversations?: SavedConversation[];
  onSelectConversation?: (conversationId: string) => void;
  activeConversationId?: string;
}

export const Navbar: React.FC<NavbarProps> = ({ onNewChat, onOpenDocs, dataMode = 'mock', conversations = [], onSelectConversation, activeConversationId }) => {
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

      {/* Action Zone: Docs + 새 대화 */}
      <div className="flex items-center gap-2">
        {conversations.length > 0 && onSelectConversation && (
          <label className="flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-slate-700 bg-slate-50 border border-slate-200 rounded-lg">
            <History className="w-3.5 h-3.5 text-[#008e96]" />
            <span className="sr-only">저장된 대화</span>
            <select
              aria-label="저장된 대화"
              value={activeConversationId || ''}
              onChange={(event) => onSelectConversation(event.target.value)}
              className="max-w-48 bg-transparent outline-none cursor-pointer"
            >
              <option value="" disabled>대화 기록</option>
              {conversations.map((conversation) => (
                <option key={conversation.conversationId} value={conversation.conversationId}>
                  {conversation.title}
                </option>
              ))}
            </select>
          </label>
        )}
        {onOpenDocs && (
          <button
            onClick={onOpenDocs}
            className="flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-slate-700 bg-slate-50 hover:bg-slate-100 border border-slate-200 rounded-lg transition-colors cursor-pointer"
            title="하네스 엔지니어링 기술 문서"
          >
            <BookOpen className="w-3.5 h-3.5 text-[#008e96]" />
            <span>기술 문서</span>
          </button>
        )}
        <button
          onClick={onNewChat}
          className="flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-white bg-[#008e96] hover:bg-[#00777e] rounded-lg transition-colors shadow-2xs cursor-pointer"
        >
          <Plus className="w-3.5 h-3.5" />
          <span>새 대화</span>
        </button>
      </div>
    </header>
  );
};
