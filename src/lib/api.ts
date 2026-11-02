import { AnswerPayload, AnalysisResult, HealthResponse, Theme, Company } from '../types/index.js';

export async function checkHealth(): Promise<HealthResponse> {
  const res = await fetch('/api/health');
  if (!res.ok) {
    throw new Error('Health check failed');
  }
  return res.json();
}

export async function fetchThemes(): Promise<{ themes: Theme[]; companies: Record<string, Company> }> {
  const res = await fetch('/api/themes');
  if (!res.ok) {
    throw new Error('Failed to fetch themes');
  }
  return res.json();
}

export async function sendChatMessage(params: {
  conversationId: string;
  message: string;
  currentThemeId?: string | null;
  currentCompanyId?: string | null;
  compareCompanyIds?: string[];
  history?: Array<{ role: 'user' | 'assistant'; content: string }>;
}): Promise<AnswerPayload> {
  const res = await fetch('/api/chat', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(params),
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.message || 'Chat request failed');
  }
  return res.json();
}

export async function fetchCanvasResult(resultId: string): Promise<AnalysisResult> {
  const res = await fetch(`/api/results/${resultId}`);
  if (!res.ok) {
    throw new Error('Failed to fetch canvas result');
  }
  return res.json();
}
