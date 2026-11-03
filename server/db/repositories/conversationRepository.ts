import { eq, asc } from 'drizzle-orm';
import { getDb, isDatabaseConnected } from '../connection.js';
import { conversations, chatMessages } from '../schema.js';
import { ConversationMessage } from '../../../src/types/index.js';

// In-Memory Fallback Cache
const inMemoryConversations = new Map<string, { id: string; currentThemeId?: string | null; currentCompanyId?: string | null }>();
const inMemoryMessages = new Map<string, ConversationMessage[]>();

export const conversationRepository = {
  async saveConversation(data: {
    id: string;
    currentThemeId?: string | null;
    currentCompanyId?: string | null;
    title?: string;
  }): Promise<void> {
    inMemoryConversations.set(data.id, data);

    const db = getDb();
    if (!db || !isDatabaseConnected()) return;

    try {
      await db
        .insert(conversations)
        .values({
          id: data.id,
          currentThemeId: data.currentThemeId || null,
          currentCompanyId: data.currentCompanyId || null,
          title: data.title || null,
          updatedAt: new Date(),
        })
        .onDuplicateKeyUpdate({
          set: {
            currentThemeId: data.currentThemeId || null,
            currentCompanyId: data.currentCompanyId || null,
            title: data.title || null,
            updatedAt: new Date(),
          },
        });
    } catch (err) {
      console.error('[DB] Failed to save conversation:', err);
    }
  },

  async saveMessage(msg: {
    id: string;
    conversationId: string;
    role: 'user' | 'assistant';
    headline?: string;
    content: string;
    resultId?: string;
  }): Promise<void> {
    const list = inMemoryMessages.get(msg.conversationId) || [];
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
      await db.insert(chatMessages).values({
        id: msg.id,
        conversationId: msg.conversationId,
        role: msg.role,
        headline: msg.headline || null,
        content: msg.content,
        resultId: msg.resultId || null,
        createdAt: new Date(),
      });
    } catch (err) {
      console.error('[DB] Failed to save chat message:', err);
    }
  },

  async getMessages(conversationId: string): Promise<ConversationMessage[]> {
    const db = getDb();
    if (db && isDatabaseConnected()) {
      try {
        const rows = await db
          .select()
          .from(chatMessages)
          .where(eq(chatMessages.conversationId, conversationId))
          .orderBy(asc(chatMessages.createdAt));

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
        console.error('[DB] Failed to fetch chat messages, fallback to memory:', err);
      }
    }
    return inMemoryMessages.get(conversationId) || [];
  },
};
