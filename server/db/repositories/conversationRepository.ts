import { eq, asc } from 'drizzle-orm';
import { getDb, isDatabaseConnected } from '../connection.js';
import { conversations, messages, conversationContext } from '../schema.js';
import { ConversationMessage } from '../../../src/types/index.js';

// In-Memory Fallback Cache
const inMemoryConversations = new Map<string, { id: string; title?: string }>();
const inMemoryContexts = new Map<string, {
  interestThemeId?: string | null;
  interestCompanyId?: string | null;
  comparisonCompanyIds?: string[];
  lastFocus?: string | null;
}>();
const inMemoryMessages = new Map<string, ConversationMessage[]>();

export const conversationRepository = {
  // 1. 대화 세션 및 문맥(conversation_context) 저장/갱신
  async saveConversation(data: {
    id: string;
    currentThemeId?: string | null;
    currentCompanyId?: string | null;
    compareCompanyIds?: string[];
    title?: string;
    lastFocus?: string | null;
  }): Promise<void> {
    inMemoryConversations.set(data.id, { id: data.id, title: data.title });
    inMemoryContexts.set(data.id, {
      interestThemeId: data.currentThemeId,
      interestCompanyId: data.currentCompanyId,
      comparisonCompanyIds: data.compareCompanyIds,
      lastFocus: data.lastFocus,
    });

    const db = getDb();
    if (!db || !isDatabaseConnected()) return;

    try {
      // Upsert conversations
      await db
        .insert(conversations)
        .values({
          id: data.id,
          title: data.title || null,
          updatedAt: new Date(),
        })
        .onDuplicateKeyUpdate({
          set: {
            title: data.title || null,
            updatedAt: new Date(),
          },
        });

      // Upsert conversation_context (아키텍처 명세 분리 테이블)
      const ctxId = `ctx_${data.id}`;
      await db
        .insert(conversationContext)
        .values({
          id: ctxId,
          conversationId: data.id,
          interestThemeId: data.currentThemeId || null,
          interestCompanyId: data.currentCompanyId || null,
          comparisonCompanyIds: data.compareCompanyIds || [],
          lastFocus: data.lastFocus || null,
          updatedAt: new Date(),
        })
        .onDuplicateKeyUpdate({
          set: {
            interestThemeId: data.currentThemeId || null,
            interestCompanyId: data.currentCompanyId || null,
            comparisonCompanyIds: data.compareCompanyIds || [],
            lastFocus: data.lastFocus || null,
            updatedAt: new Date(),
          },
        });
    } catch (err) {
      console.error('[DB] Failed to save conversation & context:', err);
    }
  },

  // 2. 대화 메시지(messages) 저장
  async saveMessage(msg: {
    id: string;
    conversationId: string;
    role: 'user' | 'assistant';
    headline?: string;
    content: string;
    sequenceOrder?: number;
    resultId?: string;
  }): Promise<void> {
    const list = inMemoryMessages.get(msg.conversationId) || [];
    const order = msg.sequenceOrder !== undefined ? msg.sequenceOrder : list.length + 1;

    list.push({
      id: msg.id,
      role: msg.role,
      headline: msg.headline,
      content: msg.content,
      resultId: msg.resultId,
      timestamp: new Date().toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit' }),
    });
    inMemoryMessages.set(msg.conversationId, list);

    const db = getDb();
    if (!db || !isDatabaseConnected()) return;

    try {
      await db.insert(messages).values({
        id: msg.id,
        conversationId: msg.conversationId,
        role: msg.role,
        headline: msg.headline || null,
        content: msg.content,
        sequenceOrder: order,
        resultId: msg.resultId || null,
        createdAt: new Date(),
      });
    } catch (err) {
      console.error('[DB] Failed to save message:', err);
    }
  },

  // 3. 메시지 히스토리 조회
  async getMessages(conversationId: string): Promise<ConversationMessage[]> {
    const db = getDb();
    if (db && isDatabaseConnected()) {
      try {
        const rows = await db
          .select()
          .from(messages)
          .where(eq(messages.conversationId, conversationId))
          .orderBy(asc(messages.sequenceOrder), asc(messages.createdAt));

        if (rows.length > 0) {
          return rows.map((r) => ({
            id: r.id,
            role: r.role as 'user' | 'assistant',
            headline: r.headline || undefined,
            content: r.content,
            resultId: r.resultId || undefined,
            timestamp: r.createdAt.toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit' }),
          }));
        }
      } catch (err) {
        console.error('[DB] Failed to fetch messages, fallback to memory:', err);
      }
    }
    return inMemoryMessages.get(conversationId) || [];
  },

  // 4. 대화 문맥 조회 (사용자 흐름도 2단계: 문맥 조회용)
  async getContext(conversationId: string) {
    const db = getDb();
    if (db && isDatabaseConnected()) {
      try {
        const rows = await db
          .select()
          .from(conversationContext)
          .where(eq(conversationContext.conversationId, conversationId))
          .limit(1);

        if (rows.length > 0) {
          return rows[0];
        }
      } catch (err) {
        console.error('[DB] Failed to get context from DB:', err);
      }
    }
    return inMemoryContexts.get(conversationId);
  },
};
