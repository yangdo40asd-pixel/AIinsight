import Groq from 'groq-sdk';

export interface GroqMessage {
  role: 'system' | 'user' | 'assistant';
  content: string;
}

export interface GroqClientResult {
  success: boolean;
  content: string;
  model: string;
  usage?: {
    promptTokens: number;
    completionTokens: number;
    totalTokens: number;
  };
  durationMs: number;
  error?: string;
  isRateLimit?: boolean;
}

let cachedGroqClient: Groq | null = null;

export function getGroqClient(): Groq | null {
  const apiKey = process.env.GROQ_API_KEY;
  if (!apiKey || apiKey.trim() === '' || apiKey === 'MY_GROQ_API_KEY') {
    return null;
  }
  if (!cachedGroqClient) {
    cachedGroqClient = new Groq({ apiKey, maxRetries: 0, timeout: 8000 });
  }
  return cachedGroqClient;
}

export function isGroqConfigured(): boolean {
  return getGroqClient() !== null;
}

export function getGroqModel(): string {
  return process.env.GROQ_MODEL || 'llama-3.3-70b-versatile';
}

export async function generateGroqAnswer(
  messages: GroqMessage[],
  temperature = 0.3
): Promise<GroqClientResult> {
  const client = getGroqClient();
  const primaryModel = getGroqModel();
  const startTime = Date.now();

  if (!client) {
    return {
      success: false,
      content: '',
      model: primaryModel,
      durationMs: 0,
      error: 'GROQ_API_KEY_NOT_CONFIGURED',
    };
  }

  const candidateModels = Array.from(
    new Set([primaryModel, 'llama-3.3-70b-versatile', 'llama-3.1-8b-instant'])
  );

  let lastError = '';
  let lastIsRateLimit = false;

  for (const model of candidateModels) {
    try {
      const requestParams: Record<string, unknown> = {
        model,
        messages,
        temperature,
        max_tokens: 1500,
      };
      if (model.includes('gpt-oss')) {
        requestParams.reasoning_effort = 'low';
      }

      const response = await client.chat.completions.create(
        requestParams as unknown as Parameters<typeof client.chat.completions.create>[0]
      );

      const durationMs = Date.now() - startTime;
      const choice = (response as any).choices?.[0];
      const text = choice?.message?.content || '';

      if (text.trim().length > 0) {
        return {
          success: true,
          content: text,
          model,
          durationMs,
          usage: (response as any).usage
            ? {
                promptTokens: (response as any).usage.prompt_tokens,
                completionTokens: (response as any).usage.completion_tokens,
                totalTokens: (response as any).usage.total_tokens,
              }
            : undefined,
        };
      }
    } catch (err: unknown) {
      lastError = err instanceof Error ? err.message : String(err);
      lastIsRateLimit =
        lastError.includes('429') ||
        lastError.includes('rate limit') ||
        lastError.includes('Rate limit');
      if (lastError.includes('401') || lastError.includes('Invalid API Key')) {
        break;
      }
    }
  }

  return {
    success: false,
    content: '',
    model: primaryModel,
    durationMs: Date.now() - startTime,
    error: lastError,
    isRateLimit: lastIsRateLimit,
  };
}
