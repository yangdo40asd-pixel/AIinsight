import { AnalysisResult } from '../../src/types/index.js';

class ResultRepository {
  private results = new Map<string, AnalysisResult>();

  public save(result: AnalysisResult): void {
    this.results.set(result.resultId, result);
  }

  public get(resultId: string): AnalysisResult | undefined {
    return this.results.get(resultId);
  }

  public listByConversation(conversationId: string): AnalysisResult[] {
    return Array.from(this.results.values()).filter(
      (r) => r.conversationId === conversationId
    );
  }

  public clear(): void {
    this.results.clear();
  }
}

export const resultRepository = new ResultRepository();
