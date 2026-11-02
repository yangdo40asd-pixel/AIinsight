import React, { useState } from 'react';
import { Sparkles, Plus, Send } from 'lucide-react';

interface LandingHeroProps {
  onSendMessage: (query: string) => void;
}

export const LandingHero: React.FC<LandingHeroProps> = ({ onSendMessage }) => {
  const [inputText, setInputText] = useState('');

  const handleSubmit = (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    if (!inputText.trim()) return;
    onSendMessage(inputText.trim());
    setInputText('');
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSubmit();
    }
  };

  const exampleQuestions = [
    '요즘 어떤 테마가 주목받고 있어?',
    '삼성SDI는 어때?',
    '삼성전자와 SK하이닉스 실적을 비교해줘',
    'PER이 뭐야?',
  ];

  return (
    <div className="flex-1 flex flex-col items-center justify-center px-4 py-8 max-w-3xl mx-auto w-full">
      {/* Sparkle & Title */}
      <div className="text-center space-y-2.5 mb-8">
        <div className="flex justify-center text-[#2dd4bf]">
          <Sparkles className="w-8 h-8 fill-teal-100 stroke-[#008e96]" />
        </div>
        <h1 className="text-2xl sm:text-3xl font-bold tracking-tight text-slate-900">
          주식 정보, 궁금한 것부터 물어보세요
        </h1>
        <p className="text-sm text-slate-500">
          테마 탐색부터 기업 분석과 금융 용어까지, 질문에 맞춰 설명합니다.
        </p>
      </div>

      {/* Large Rounded Input Box */}
      <div className="w-full bg-white border-2 border-teal-200/90 focus-within:border-[#008e96] rounded-2xl p-4 shadow-sm transition-all mb-2">
        <textarea
          rows={3}
          value={inputText}
          onChange={(e) => setInputText(e.target.value)}
          onKeyDown={handleKeyDown}
          placeholder="예: 반도체 관련 기업들은 어떤 차이가 있어?"
          className="w-full resize-none text-sm text-slate-900 placeholder:text-slate-400 focus:outline-hidden leading-relaxed font-sans"
        />

        <div className="flex items-center justify-between pt-2">
          <button
            type="button"
            className="p-1.5 text-slate-400 hover:text-slate-600 rounded-full hover:bg-slate-100 transition-colors cursor-pointer"
            title="첨부 또는 추가 메뉴"
          >
            <Plus className="w-4 h-4" />
          </button>

          <button
            type="button"
            onClick={() => handleSubmit()}
            disabled={!inputText.trim()}
            className="w-8 h-8 rounded-full bg-[#008e96] hover:bg-[#00777e] disabled:bg-slate-200 disabled:text-slate-400 text-white flex items-center justify-center transition-colors cursor-pointer shadow-2xs"
            aria-label="질문 전송"
          >
            <Send className="w-4 h-4 ml-0.5" />
          </button>
        </div>
      </div>

      <div className="w-full text-right text-[11px] text-slate-400 font-mono mb-10 pr-1">
        Enter 전송 · Shift+Enter 줄바꿈
      </div>

      {/* "이렇게 물어보세요" Section */}
      <div className="w-full space-y-3">
        <div className="flex items-center gap-2">
          <span className="text-xs font-bold text-slate-800">이렇게 물어보세요</span>
          <span className="text-xs text-slate-400">예시 질문을 누르면 바로 대화가 시작됩니다</span>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          {exampleQuestions.map((q, idx) => (
            <button
              key={idx}
              onClick={() => onSendMessage(q)}
              className="text-left p-3.5 bg-white border border-slate-200 hover:border-teal-400 hover:shadow-2xs rounded-xl text-xs font-medium text-slate-700 hover:text-slate-900 transition-all cursor-pointer"
            >
              {q}
            </button>
          ))}
        </div>
      </div>
    </div>
  );
};
