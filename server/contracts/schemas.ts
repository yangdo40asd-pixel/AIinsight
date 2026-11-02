import { z } from 'zod';

export const ChatRequestSchema = z.object({
  conversationId: z.string().min(1),
  message: z.string().min(1),
  currentThemeId: z.string().nullable().optional(),
  currentCompanyId: z.string().nullable().optional(),
  compareCompanyIds: z.array(z.string()).optional(),
  lastFocus: z.enum(['theme', 'company', 'financials', 'news', 'valuation', 'outlook']).nullable().optional(),
  lastReferencedPeriod: z.string().nullable().optional(),
});

export type ChatRequest = z.infer<typeof ChatRequestSchema>;
