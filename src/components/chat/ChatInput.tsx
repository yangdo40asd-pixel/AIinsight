import React, { useState, useRef, useEffect } from 'react';
import { Send, Plus } from 'lucide-react';

interface ChatInputProps {
  onSendMessage: (text: string) => void;
  isLoading: boolean;
  contextText?: string | null;
}

export const ChatInput: React.FC<ChatInputProps> = ({
  onSendMessage,
  isLoading,
  contextText,
}) => {
  const [text, setText] = useState('');
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (textareaRef.current) {
      textareaRef.current.style.height = 'auto';
      textareaRef.current.style.height = `${Math.min(textareaRef.current.scrollHeight, 120)}px`;
    }
  }, [text]);

  const handleSubmit = (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    if (!text.trim() || isLoading) return;
    onSendMessage(text.trim());
    setText('');
    if (textareaRef.current) {
      textareaRef.current.style.height = 'auto';
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSubmit();
    }
  };

  const placeholder = contextText
    ? `${contextText}에 대해 이어서 질문하세요`
    : '기업을 지정하거나, 분야를 좁혀 질문하세요';

  return (
    <div className="p-3 sm:p-4 bg-white border-t border-slate-200">
      <div className="max-w-3xl mx-auto">
        <form onSubmit={handleSubmit} className="relative flex items-center gap-2">
          {/* Plus action button */}
          <button
            type="button"
            className="w-9 h-9 rounded-full bg-slate-100 hover:bg-slate-200 text-slate-500 flex items-center justify-center transition-colors shrink-0 cursor-pointer"
            title="추가 질문 옵션"
          >
            <Plus className="w-4 h-4" />
          </button>

          {/* Text Input Container */}
          <div className="flex-1 bg-white border border-slate-300 focus-within:border-[#008e96] focus-within:ring-1 focus-within:ring-[#008e96] rounded-full px-4 py-2 transition-all flex items-center">
            <textarea
              ref={textareaRef}
              rows={1}
              value={text}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={handleKeyDown}
              placeholder={placeholder}
              disabled={isLoading}
              className="w-full resize-none text-xs sm:text-sm text-slate-900 placeholder:text-slate-400 focus:outline-hidden max-h-32 disabled:opacity-60 leading-normal font-sans bg-transparent"
            />
          </div>

          {/* Teal Send Button */}
          <button
            type="submit"
            disabled={!text.trim() || isLoading}
            className="w-9 h-9 rounded-full bg-[#008e96] hover:bg-[#00777e] disabled:bg-slate-200 disabled:text-slate-400 text-white flex items-center justify-center transition-colors shadow-2xs shrink-0 cursor-pointer"
            aria-label="질문 전송"
          >
            <Send className="w-4 h-4 ml-0.5" />
          </button>
        </form>
      </div>
    </div>
  );
};
