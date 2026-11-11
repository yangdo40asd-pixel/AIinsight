import React, { useState, useEffect, useRef } from 'react';
import { Navbar } from './components/layout/Navbar.js';
import { LandingHero } from './components/landing/LandingHero.js';
import { ChatMessageItem } from './components/chat/ChatMessageItem.js';
import { ChatInput } from './components/chat/ChatInput.js';
import { CanvasPanel } from './components/canvas/CanvasPanel.js';
import { SourceDrawer } from './components/drawer/SourceDrawer.js';
import { DocsModal } from './components/docs/DocsModal.js';
import { SavedConversation } from './components/layout/Navbar.js';
import { checkHealth, sendChatMessage, fetchCanvasResult } from './lib/api.js';
import {
  AnalysisResult,
  ConversationMessage,
  HealthResponse,
  SourceDetail,
} from './types/index.js';

const STORAGE_KEY = 'ai-insight-conversations-v1';
type StoredConversation = SavedConversation & {
  messages: ConversationMessage[];
  currentThemeId: string | null;
  currentCompanyId: string | null;
  compareCompanyIds: string[];
  activeCanvasResultId: string | null;
};

function readConversations(): StoredConversation[] {
  try {
    const value = localStorage.getItem(STORAGE_KEY);
    const parsed: unknown = value ? JSON.parse(value) : [];
    return Array.isArray(parsed) ? parsed.filter((item) => item && typeof item.conversationId === 'string' && Array.isArray(item.messages)) : [];
  } catch {
    return [];
  }
}

const initialConversations = readConversations();
const initialActiveConversation = initialConversations[0];

export default function App() {
  const [conversationId, setConversationId] = useState<string>(initialActiveConversation?.conversationId || `conv_${Date.now()}_${Math.random().toString(36).substring(2, 7)}`);
  const [messages, setMessages] = useState<ConversationMessage[]>(initialActiveConversation?.messages || []);
  const [currentThemeId, setCurrentThemeId] = useState<string | null>(initialActiveConversation?.currentThemeId || null);
  const [currentCompanyId, setCurrentCompanyId] = useState<string | null>(initialActiveConversation?.currentCompanyId || null);
  const [compareCompanyIds, setCompareCompanyIds] = useState<string[]>(initialActiveConversation?.compareCompanyIds || []);
  const [savedConversations, setSavedConversations] = useState<StoredConversation[]>(initialConversations);

  // Canvas State
  const [activeCanvasResultId, setActiveCanvasResultId] = useState<string | null>(null);
  const [canvasResult, setCanvasResult] = useState<AnalysisResult | null>(null);
  const [isCanvasOpen, setIsCanvasOpen] = useState(false);
  const [canvasInitialTab, setCanvasInitialTab] = useState<'stock' | 'financials' | 'news'>('financials');

  // Source Drawer State
  const [isSourceDrawerOpen, setIsSourceDrawerOpen] = useState(false);
  const [activeSourceDetail, setActiveSourceDetail] = useState<SourceDetail | null>(null);

  // Docs Modal State
  const [isDocsOpen, setIsDocsOpen] = useState(false);

  const [isLoading, setIsLoading] = useState(false);
  const [health, setHealth] = useState<HealthResponse | null>(null);

  const messagesEndRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    checkHealth()
      .then(setHealth)
      .catch((err) => console.error('Health check error:', err));
  }, []);

  // Sync canvasResult when activeCanvasResultId changes
  useEffect(() => {
    if (activeCanvasResultId) {
      fetchCanvasResult(activeCanvasResultId)
        .then(setCanvasResult)
        .catch((err) => console.error('Canvas result fetch error:', err));
    } else {
      setCanvasResult(null);
    }
  }, [activeCanvasResultId]);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, isLoading]);

  useEffect(() => {
    if (messages.length === 0) return;
    const current: StoredConversation = {
      conversationId,
      title: messages.find((message) => message.role === 'user')?.content.slice(0, 60) || '새 대화',
      updatedAt: Date.now(),
      messages,
      currentThemeId,
      currentCompanyId,
      compareCompanyIds,
      activeCanvasResultId,
    };
    setSavedConversations((previous) => {
      const next = [current, ...previous.filter((item) => item.conversationId !== conversationId)].slice(0, 50);
      try { localStorage.setItem(STORAGE_KEY, JSON.stringify(next)); } catch (error) { console.error('대화 기록 저장 실패:', error); }
      return next;
    });
  }, [conversationId, messages, currentThemeId, currentCompanyId, compareCompanyIds, activeCanvasResultId]);

  const handleSendMessage = async (userText: string) => {
    if (!userText.trim() || isLoading) return;

    const userMessage: ConversationMessage = {
      id: `usr_${Date.now()}`,
      role: 'user',
      content: userText,
      timestamp: new Date().toLocaleTimeString('ko-KR', {
        hour: '2-digit',
        minute: '2-digit',
      }),
    };

    setMessages((prev) => [...prev, userMessage]);
    setIsLoading(true);

    try {
      const history = messages.map((m) => ({
        role: m.role,
        content: m.content,
      }));

      const response = await sendChatMessage({
        conversationId,
        message: userText,
        currentThemeId,
        currentCompanyId,
        compareCompanyIds,
        history,
      });

      const assistantMessage: ConversationMessage = {
        id: response.messageId,
        role: 'assistant',
        headline: response.headline,
        content: response.answerMarkdown,
        resultId: response.resultId,
        timestamp: new Date().toLocaleTimeString('ko-KR', {
          hour: '2-digit',
          minute: '2-digit',
        }),
        suggestions: response.suggestions,
        subject: {
          themeId: response.subject.themeId,
          companyId: response.subject.companyId,
          companyName: response.subject.companyName,
        },
        status: response.status,
        dataMode: response.dataMode,
        sourceAsOf: response.sourceAsOf,
        evidenceRefs: response.evidenceRefs,
        intent: response.intent,
        analysisResult: response.analysisResult,
        canvas: response.canvas,
      };

      setMessages((prev) => [...prev, assistantMessage]);

      setCurrentThemeId(response.subject.themeId || null);
      setCurrentCompanyId(response.subject.companyId || null);
      setCompareCompanyIds(response.subject.comparisonCompanyIds || []);

      if (response.resultId && response.canvas.available) {
        setActiveCanvasResultId(response.resultId);
        if (response.canvas.openByDefault) {
          if (response.canvas.activeTab) {
            setCanvasInitialTab(response.canvas.activeTab);
          }
          setIsCanvasOpen(true);
        }
      }
    } catch (err: unknown) {
      console.error('Failed to get answer:', err);
      const errorMessage: ConversationMessage = {
        id: `err_${Date.now()}`,
        role: 'assistant',
        content:
          '일시적인 네트워크 또는 요청 처리 오류가 발생했습니다. 잠시 후 다시 질문해 주세요.',
        timestamp: new Date().toLocaleTimeString('ko-KR', {
          hour: '2-digit',
          minute: '2-digit',
        }),
        status: 'unavailable',
      };
      setMessages((prev) => [...prev, errorMessage]);
    } finally {
      setIsLoading(false);
    }
  };

  const handleNewChat = () => {
    setConversationId(`conv_${Date.now()}_${Math.random().toString(36).substring(2, 7)}`);
    setMessages([]);
    setCurrentThemeId(null);
    setCurrentCompanyId(null);
    setCompareCompanyIds([]);
    setActiveCanvasResultId(null);
    setCanvasResult(null);
    setIsCanvasOpen(false);
    setIsSourceDrawerOpen(false);
  };

  const handleSelectConversation = (selectedId: string) => {
    const selected = savedConversations.find((item) => item.conversationId === selectedId);
    if (!selected) return;
    setConversationId(selected.conversationId);
    setMessages(selected.messages);
    setCurrentThemeId(selected.currentThemeId);
    setCurrentCompanyId(selected.currentCompanyId);
    setCompareCompanyIds(selected.compareCompanyIds);
    setActiveCanvasResultId(selected.activeCanvasResultId);
    setIsCanvasOpen(false);
    setIsSourceDrawerOpen(false);
  };

  const handleOpenCanvas = (resultId?: string, tab?: 'stock' | 'financials' | 'news') => {
    if (resultId) {
      setActiveCanvasResultId(resultId);
    }
    if (tab) {
      setCanvasInitialTab(tab);
    }
    setIsCanvasOpen(true);
  };

  const handleOpenSourceDrawer = (companyIdOrSourceId: string) => {
    // Collect sourceDetails from all messages (most recent first) plus canvasResult
    const allDetails: SourceDetail[] = [];
    for (let i = messages.length - 1; i >= 0; i--) {
      const msgDetails = messages[i].analysisResult?.sourceDetails || [];
      for (const d of msgDetails) {
        if (!allDetails.some((existing) => existing.id === d.id)) {
          allDetails.push(d);
        }
      }
    }
    if (canvasResult?.sourceDetails) {
      for (const d of canvasResult.sourceDetails) {
        if (!allDetails.some((existing) => existing.id === d.id)) {
          allDetails.push(d);
        }
      }
    }

    const q = companyIdOrSourceId.toLowerCase();
    let found = allDetails.find(
      (d) =>
        d.id === companyIdOrSourceId ||
        d.id.toLowerCase().includes(q) ||
        d.companyName.toLowerCase().includes(q)
    );

    if (!found && allDetails.length > 0) {
      found = allDetails[0];
    }

    if (!found) {
      found = {
        id: 'SRC-HANBIT-2025-01',
        documentTitle: '[1] 한빛반도체 사업보고서',
        companyName: '한빛반도체',
        category: '정기보고서',
        reportingPeriod: '2025년 연간',
        accountingStandard: '연결',
        sourceAsOf: '2025년 12월 말',
        queryTime: '예시',
        citedFacts: [
          { label: '영업이익: 당기', value: '180억 원' },
          { label: '영업이익: 전기', value: '100억 원' },
        ],
        calculationFormula: '(180 - 100) ÷ 100 × 100 = 80%',
        calculationDescription: '증가율은 위 수치를 바탕으로 계산했습니다.',
        isMock: true,
      };
    }

    setActiveSourceDetail(found);
    setIsSourceDrawerOpen(true);
  };

  const lastAssistantMessage = messages.slice().reverse().find((m) => m.role === 'assistant');
  const currentCompanyName = lastAssistantMessage?.subject?.companyName || null;

  return (
    <div className="flex flex-col h-screen w-full bg-[#f8fbfd] text-slate-900 font-sans overflow-hidden">
      {/* Top Navbar */}
      <Navbar
        onNewChat={handleNewChat}
        onOpenDocs={() => setIsDocsOpen(true)}
        dataMode={health?.dataMode || 'mock'}
        conversations={savedConversations}
        onSelectConversation={handleSelectConversation}
        activeConversationId={conversationId}
      />

      {/* Main Workspace Body */}
      <div className="flex flex-1 overflow-hidden relative">
        <main className="flex-1 flex flex-col h-full overflow-hidden bg-[#f8fbfd]">
          {messages.length === 0 ? (
            /* Screen 1: Landing Hero matching 첫화면.png */
            <LandingHero onSendMessage={handleSendMessage} />
          ) : (
            <>
              {/* Context Pill Tag (Matching 05_연속대화.png: "한빛반도체에 대해 대화 중") */}
              {currentCompanyName && (
                <div className="flex justify-center pt-3 pb-1">
                  <span className="px-3 py-1 bg-white border border-slate-200 rounded-full text-xs font-medium text-slate-600 shadow-2xs">
                    {currentCompanyName}에 대해 대화 중
                  </span>
                </div>
              )}

              {/* Chat Message Stream */}
              <div className="flex-1 overflow-y-auto px-4 md:px-8 py-4 space-y-4">
                {messages.map((msg) => (
                  <ChatMessageItem
                    key={msg.id}
                    message={msg}
                    onOpenCanvas={handleOpenCanvas}
                    onOpenSourceDrawer={handleOpenSourceDrawer}
                    onSelectSuggestion={handleSendMessage}
                    isCanvasActive={isCanvasOpen && activeCanvasResultId === msg.resultId}
                  />
                ))}

                {/* Loading indicator */}
                {isLoading && (
                  <div className="flex items-center gap-2.5 text-xs text-slate-500 max-w-3xl mr-auto p-3.5 bg-white border border-slate-200 rounded-2xl rounded-tl-xs shadow-2xs">
                    <span className="inline-block w-2 h-2 rounded-full bg-[#008e96] animate-ping" />
                    <span>금융 자료와 공시를 분석하고 있습니다...</span>
                  </div>
                )}

                <div ref={messagesEndRef} />
              </div>

              {/* Chat Input View */}
              <ChatInput
                onSendMessage={handleSendMessage}
                isLoading={isLoading}
                contextText={currentCompanyName}
              />
            </>
          )}
        </main>

        {/* Right Canvas Panel (Matching 07_캔버스_실적재무.png & 세번째화면.png) */}
        {isCanvasOpen && (
          <CanvasPanel
            result={canvasResult}
            onClose={() => setIsCanvasOpen(false)}
            onOpenSourceDrawer={handleOpenSourceDrawer}
            initialTab={canvasInitialTab}
          />
        )}

        {/* Right Source Detail Drawer (Matching 08_출처상세패널(2).png) */}
        <SourceDrawer
          isOpen={isSourceDrawerOpen}
          onClose={() => setIsSourceDrawerOpen(false)}
          sourceDetail={activeSourceDetail}
        />

        {/* Harness Engineering Docs Modal */}
        <DocsModal
          isOpen={isDocsOpen}
          onClose={() => setIsDocsOpen(false)}
        />
      </div>
    </div>
  );
}
