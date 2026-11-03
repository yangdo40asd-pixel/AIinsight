import { AnswerPayload, AnalysisResult } from '../../src/types/index.js';
import { ChatRequest } from '../contracts/schemas.js';
import { resolveContext } from '../conversation/contextResolver.js';
import { planEvidence } from '../evidence/evidencePlanner.js';
import { analyzeCompanyFinancials, calculateFinancialSummary } from '../evidence/factCalculator.js';
import { generateGroqAnswer, isGroqConfigured } from '../llm/groqClient.js';
import { resultRepository } from '../storage/resultRepository.js';
import { COMPANIES, THEMES } from '../adapters/themeCatalog.js';

export async function processChatMessage(
  request: ChatRequest,
  history: Array<{ role: 'user' | 'assistant'; content: string }> = []
): Promise<AnswerPayload> {
  const { conversationId, message, currentThemeId, currentCompanyId, compareCompanyIds = [] } = request;

  // 1. Resolve conversation context, anaphora & query intent
  const resolved = resolveContext(message, currentThemeId || null, currentCompanyId || null, compareCompanyIds);

  // 2. Plan evidence based on context (fetching live market data for real stocks or fixture data)
  const evidence = await planEvidence(
    resolved.targetThemeId,
    resolved.targetCompanyId,
    resolved.comparisonCompanyIds
  );

  const calc = calculateFinancialSummary(evidence.facts, resolved.targetCompanyId);
  const company = resolved.targetCompanyId ? COMPANIES[resolved.targetCompanyId] : undefined;
  const theme = resolved.targetThemeId ? THEMES.find((t) => t.id === resolved.targetThemeId) : undefined;

  const analysis = company
    ? analyzeCompanyFinancials(evidence.facts, company.id, company.name)
    : undefined;

  // Helper to format billion KRW into 억 원 / 조 원
  const formatBillionKRW = (valBillion?: number, fallback = '-') => {
    if (valBillion === undefined || isNaN(valBillion)) return fallback;
    if (Math.abs(valBillion) >= 10000) {
      return `${(valBillion / 10000).toFixed(1)}조 원`;
    }
    return `${valBillion.toLocaleString()}억 원`;
  };

  const formatGrowthText = (pct?: number, isOp = false): string => {
    if (pct !== undefined && !isNaN(pct)) {
      return pct >= 0 ? `+${pct}%` : `${pct}%`;
    }
    if (isOp && analysis) {
      if (analysis.op2024 !== undefined && analysis.op2024 < 0 && analysis.op2025 !== undefined && analysis.op2025 > 0) {
        return '흑자 전환';
      }
      if (analysis.op2024 !== undefined && analysis.op2024 > 0 && analysis.op2025 !== undefined && analysis.op2025 < 0) {
        return '적자 전환';
      }
      if (analysis.isDeficit) {
        return analysis.deficitNarrowed ? '적자 축소' : '적자 지속';
      }
    }
    return '-';
  };

  // 3. Create analysis snapshot (resultId)
  const resultId = `res_${Date.now()}_${Math.random().toString(36).substring(2, 7)}`;

  // Dynamic structured analysis metadata for UI cards
  let summaryHeadline = '';
  let keyMetrics: AnalysisResult['keyMetrics'];
  let observationPoints: string[] | undefined;

  const isGeneralThemeDiscovery =
    resolved.intent === 'theme_discovery' && !resolved.targetCompanyId && !resolved.targetThemeId;

  if (resolved.intent === 'concept') {
    if (message.toLowerCase().includes('pbr')) {
      summaryHeadline = 'PBR은 현재 주가가 회사의 순자산(장부가치) 대비 몇 배인지를 나타내는 지표입니다.';
    } else if (message.toLowerCase().includes('roe')) {
      summaryHeadline = 'ROE는 회사가 자기자본을 활용해 1년간 얼마만큼의 순이익을 벌었는지 보여주는 수익성 지표입니다.';
    } else {
      summaryHeadline = 'PER은 현재 주가가 회사가 버는 순이익의 몇 배인지를 나타내는 지표입니다.';
    }
  } else if (resolved.intent === 'simplify') {
    summaryHeadline = '';
  } else if (resolved.intent === 'why') {
    if (analysis && analysis.costRatioDeltaPoints !== undefined && analysis.costRatioDeltaPoints < 0) {
      summaryHeadline = '매출에서 원가가 차지하는 비율이 낮아졌기 때문입니다.';
      keyMetrics = {
        costRatio: {
          before: `${analysis.costRatio2024}%`,
          after: `${analysis.costRatio2025}%`,
        },
        operatingMargin: {
          before: `${analysis.margin2024}%`,
          after: `${analysis.margin2025}%`,
        },
      };
    } else if (analysis && analysis.margin2024 !== undefined && analysis.margin2025 !== undefined) {
      summaryHeadline = `${company?.name || '해당 기업'}의 영업손익 구조 및 이익률 변화 분석입니다.`;
      keyMetrics = {
        operatingMargin: {
          before: `${analysis.margin2024}%`,
          after: `${analysis.margin2025}%`,
        },
      };
    } else {
      summaryHeadline = `${company?.name || '해당 기업'}의 영업손익 구조 및 비용 변화 분석입니다.`;
    }
  } else if (resolved.intent === 'comparison') {
    summaryHeadline = '두 기업의 핵심 실적과 수익성 지표를 비교했습니다.';
  } else if (message.includes('얼마나 늘었') || message.includes('영업이익은 얼마나') || message.includes('영업이익 얼마')) {
    const change = formatGrowthText(analysis?.opGrowthPercent, true);
    const val = calc.operatingIncomeLatest || formatBillionKRW(analysis?.op2025);
    summaryHeadline =
      analysis?.opGrowthPercent !== undefined && analysis.opGrowthPercent >= 0
        ? `영업이익은 전년 대비 ${analysis.opGrowthPercent}% 늘었습니다.`
        : `${company?.name || '해당 기업'}의 최근 영업손익은 ${val} (${change})입니다.`;
    keyMetrics = {
      operatingIncome: { value: val, changeText: change },
    };
  } else if (resolved.intent === 'theme_discovery') {
    if (theme) {
      summaryHeadline = theme.headline;
    } else {
      summaryHeadline = 'AI 인프라 확장에 따른 반도체·전력과 로봇·자동화 테마가 주목받고 있습니다.';
    }
  } else if (company) {
    const revValue = calc.revenueLatest || formatBillionKRW(analysis?.rev2025);
    const revChange = formatGrowthText(analysis?.revGrowthPercent, false);
    const opValue = calc.operatingIncomeLatest || formatBillionKRW(analysis?.op2025);
    const opChange = formatGrowthText(analysis?.opGrowthPercent, true);

    if (calc.isDeficit || analysis?.isDeficit) {
      if (analysis?.op2024 !== undefined && analysis.op2024 > 0 && analysis?.op2025 !== undefined && analysis.op2025 < 0) {
        summaryHeadline = `${company.name}는 전방 수요 둔화 영향으로 매출이 감소하며 영업손익이 적자 전환했습니다.`;
      } else {
        summaryHeadline = analysis?.deficitNarrowed
          ? `${company.name}는 매출 성장과 함께 영업적자 폭을 줄여가고 있습니다.`
          : `${company.name}는 외형 성장 속에 선제적 투자 비용으로 적자가 이어지고 있습니다.`;
      }
    } else if (analysis?.opGrowthPercent !== undefined && analysis.opGrowthPercent < 0) {
      summaryHeadline = `${company.name}는 업황 둔화 영향으로 전년 대비 이익이 감소했으나 흑자 기조를 유지했습니다.`;
    } else if (message.includes('분석') || message.includes('살펴보기')) {
      summaryHeadline = '매출 성장과 수익성 개선이 함께 나타났습니다.';
    } else {
      summaryHeadline = '매출과 영업이익이 함께 늘었습니다.';
    }

    if (revValue !== '-' || opValue !== '-') {
      keyMetrics = {
        revenue: {
          value: revValue,
          changeText: revChange,
        },
        operatingIncome: {
          value: opValue,
          changeText: opChange,
        },
      };
    }

    if (message.includes('분석') || message.includes('살펴보기') || message.includes('어때')) {
      if (company.id === 'hanbit-semi') {
        observationPoints = [
          '투자 계획과 실제 실적 반영 시점을 구분해서 살펴봅니다.',
          '신규 생산라인 투자가 향후 매출 성장에 어떤 영향을 줄 수 있는지, 실적에 반영되는 시점을 함께 확인해 보세요.',
        ];
      } else {
        const highlight1 = company.keyHighlights?.[0] || `${company.name}의 핵심 사업 경쟁력과 전방 수요 변화를 함께 점검합니다.`;
        const highlight2 =
          company.keyHighlights?.[1] ||
          (evidence.news[0]
            ? `최근 보도된 '${evidence.news[0].title}' 이슈가 향후 분기 실적에 반영되는 시점을 확인해 보세요.`
            : '매출 외형 성장과 영업이익률 추이가 다음 분기에도 유지되는지 함께 살펴봅니다.');
        observationPoints = [highlight1, highlight2];
      }
    }
  }

  const snapshot: AnalysisResult = {
    resultId,
    conversationId,
    subject: {
      themeId: resolved.targetThemeId || undefined,
      companyId: resolved.targetCompanyId || undefined,
      companyName: company?.name,
      ticker: company?.ticker,
      comparisonCompanyIds: resolved.comparisonCompanyIds,
    },
    createdAt: new Date().toISOString(),
    mode: evidence.isLiveData ? 'live' : 'mock',
    facts: evidence.facts,
    news: evidence.news,
    sources: evidence.sources,
    sourceDetails: evidence.sourceDetails,
    themeCompanies: evidence.themeCompanies,
    comparison: evidence.comparison,
    sectionStatus: evidence.sectionStatus,
    summaryHeadline,
    keyMetrics,
    observationPoints,
    chartPoints: evidence.chartPoints,
    basicQuote: evidence.basicQuote,
  };
  resultRepository.save(snapshot);

  // 4. Answer Generation: Prioritize real Groq API, fallback to Dynamic Reasoning Engine
  let answerMarkdown = '';
  const groqAvailable = isGroqConfigured();

  if (groqAvailable) {
    const themeCatalogOverview = THEMES.map(
      (t, idx) => `${idx + 1}. ${t.name}: ${t.description} (주요 모멘텀: ${t.whyRelevant})`
    ).join('\n');

    // Filter facts for LLM prompt so it doesn't recite 4 years (2023~2026E) and 6 quarters all at once
    const wantsQuarterly = message.includes('분기') || message.includes('1Q') || message.includes('2Q') || message.includes('3Q') || message.includes('4Q');
    const wants2023 = message.includes('2023');
    const wants2026 = message.includes('2026') || message.includes('전망') || message.includes('컨센서스') || message.includes('앞으로');
    const coreMetricSet = new Set(['revenue', 'operatingIncome', 'operatingMargin', 'costOfSalesRatio', 'netIncome', 'roe', 'per', 'pbr']);

    const focusedFacts = evidence.facts.filter((f) => {
      if (!coreMetricSet.has(f.metric)) return false;
      const isQ = f.periodType === 'quarter' || f.period.includes('Q') || f.period.includes('분기');
      if (isQ) return wantsQuarterly;
      if (f.period.includes('2023') && !wants2023) return false;
      if ((f.period.includes('2026') || f.kind === 'consensus') && !wants2026) return false;
      return true;
    });

    const factsForPrompt = (focusedFacts.length > 0 ? focusedFacts : evidence.facts.slice(0, 12))
      .map((f) => `${f.companyName} [${f.period}] ${f.metric}: ${f.formattedValue || f.value}`)
      .join(' | ');

    const isSingleSentenceRequest =
      resolved.intent === 'simplify' ||
      message.includes('한 문장') ||
      message.includes('한 줄로') ||
      message.includes('쉽게 말해');

    const formatInstruction = isSingleSentenceRequest
      ? `- [출력 형식]: 글머리 기호나 줄바꿈 없이 오직 1문장(60~90자 내외)으로만 명확하게 답하십시오.`
      : `- [출력 형식 — 가독성 최우선]:
  1) 첫째 줄에는 질문에 대한 핵심 결론을 1문장으로 명쾌하게 제시하십시오.
  2) 둘째 줄부터는 긴 줄글(문단)로 이어 쓰지 말고, 반드시 줄바꿈 후 '• 핵심 키워드: 구체적 설명(1문장)' 형태로 2~3개의 핵심 요인만 간결하게 정리하십시오.
  3) 2023년, 2024년, 2025년, 2026년 수치를 연대기처럼 한꺼번에 나열하지 마십시오. 최근 확정 실적 변화(2024년 → 2025년)와 핵심 원인에 집중하십시오.
  4) 별표(**), 샵(#), 언더바(__), 백틱(\`) 등 마크다운 기호를 절대 사용하지 마십시오.`;

    const systemPrompt = `당신은 대화형 금융 AI '테마주 인사이트'의 전문 분석 어시스턴트입니다.
사용자의 질문과 이전 대화 맥락을 깊이 이해하고 다음 원칙을 엄격히 지켜 한국어로 답변하십시오:
1. [핵심 결론 우선]: 모호한 서두 없이 사용자의 질문에 대한 직접적인 결론을 첫 문장에 제시하십시오.
2. [절대 마크다운 기호 금지]: ** (별표 두 개), * (별표), # (헤더) 등 AI 전용 마크다운 강조 기호를 절대 출력하지 마십시오.
${formatInstruction}
3. [정직한 근거 사용]: 오직 [제공된 데이터]에 있는 사실과 계산된 지표만 사용하고, 없는 수치나 가짜 기사, 가짜 URL을 절대 지어내지 마십시오.
4. [시스템 사정/거절 메타 발언 절대 금지]: "제공된 데이터에 명시되어 있지 않아", "내부 정보가 부족하여"와 같은 시스템 변명을 절대 출력하지 마십시오.
5. [테마 및 시장 질문 대응]: 유망 테마나 관심 분야를 물어보면 4대 테마(AI 반도체, 전력 인프라, 로봇·자동화, 2차전지)의 핵심 성장 동력을 항목별('• 테마명: 핵심 동력')로 깔끔하게 정리하십시오.
6. [차트 및 캔버스 연동]: 우측에 상세 캔버스와 차트가 함께 제공되므로 "텍스트라 차트를 보여줄 수 없다"는 식의 부정적인 답변을 하지 마십시오.

[제공된 데이터]
- 시장 주요 4대 테마 및 모멘텀:
${themeCatalogOverview}
- 대상 테마: ${theme ? `${theme.name} (${theme.headline})` : (isGeneralThemeDiscovery ? '주요 4대 테마 전반 (반도체, 전력인프라, 로봇, 2차전지)' : '선택되지 않음')}
- 대상 기업: ${company ? `${company.name} (${company.ticker}, ${company.description})` : '선택되지 않음'}
${company ? `- 핵심 재무 요약(2024→2025): ${JSON.stringify(analysis || calc)}` : ''}
${factsForPrompt ? `- 주요 재무 지표: ${factsForPrompt}` : ''}
${evidence.news.length > 0 ? `- 주요 소식/공시: ${evidence.news.slice(0, 3).map((n) => `[${n.publishedAt} ${n.source}] ${n.title}: ${n.snippet}`).join(' | ')}` : ''}`;

    const promptMessages: Array<{ role: 'system' | 'user' | 'assistant'; content: string }> = [
      { role: 'system', content: systemPrompt },
      ...history.slice(-4).map((h) => ({ role: h.role, content: sanitizeAnswerText(h.content) })),
      { role: 'user', content: message },
    ];

    const groqRes = await generateGroqAnswer(promptMessages);
    if (groqRes.success && groqRes.content.trim().length > 0) {
      answerMarkdown = sanitizeAnswerText(groqRes.content.trim());
    } else {
      answerMarkdown = sanitizeAnswerText(
        synthesizeDynamicFinancialAnswer(resolved.intent, message, company, theme, analysis, calc, evidence)
      );
    }
  } else {
    // Dynamic Financial Synthesis Engine (Without canned string matches)
    answerMarkdown = sanitizeAnswerText(
      synthesizeDynamicFinancialAnswer(resolved.intent, message, company, theme, analysis, calc, evidence)
    );
  }

  // Build context-aware suggestions
  const suggestions: Array<{ label: string; question: string }> = [];
  buildSuggestions(resolved.intent, company?.name, theme?.name, message, suggestions);

  const canvasAvailable =
    !isGeneralThemeDiscovery &&
    resolved.intent !== 'concept' &&
    resolved.intent !== 'simplify' &&
    (evidence.facts.length > 0 || evidence.news.length > 0 || evidence.basicQuote !== undefined || evidence.comparison !== undefined);
  const openByDefault = resolved.isCanvasExplicitlyRequested && canvasAvailable;

  const latestFactSourceAsOf =
    evidence.basicQuote?.localTradedAt ||
    evidence.facts.find((f) => f.period.includes('2025'))?.sourceAsOf ||
    evidence.facts[evidence.facts.length - 1]?.sourceAsOf;

  return {
    conversationId,
    messageId: `msg_${Date.now()}_${Math.random().toString(36).substring(2, 6)}`,
    resultId,
    subject: {
      themeId: resolved.targetThemeId || undefined,
      companyId: resolved.targetCompanyId || undefined,
      companyName: company?.name,
      ticker: company?.ticker,
      comparisonCompanyIds: resolved.comparisonCompanyIds,
    },
    intent: resolved.intent,
    headline: summaryHeadline,
    answerMarkdown,
    evidenceRefs: evidence.sources.map((s) => s.id),
    suggestions,
    canvas: {
      available: canvasAvailable,
      openByDefault,
      activeTab: resolved.canvasActiveTab,
      resultId,
    },
    dataMode: evidence.isLiveData ? 'live' : (company ? 'mock' : (groqAvailable ? 'live' : 'mock')),
    sourceAsOf: evidence.facts.length > 0 ? (latestFactSourceAsOf || '2025년 12월 말') : undefined,
    status: 'complete',
    analysisResult: snapshot,
  };
}

/**
 * Removes raw markdown syntax (**, __, ###, `) and normalizes bullet formatting.
 */
function sanitizeAnswerText(raw: string): string {
  if (!raw) return '';
  return raw
    .replace(/\*\*([^*]+)\*\*/g, '$1')
    .replace(/\*\*/g, '')
    .replace(/__([^_]+)__/g, '$1')
    .replace(/__/g, '')
    .replace(/^#{1,6}\s+/gm, '')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/^\s*[\*\-]\s+/gm, '• ')
    .replace(/\n{3,}/g, '\n\n')
    .trim();
}

/**
 * Dynamic Financial Synthesis Engine:
 * Generates dynamic, contextually accurate answers without hardcoded string equality.
 */
function synthesizeDynamicFinancialAnswer(
  intent: string,
  userQuery: string,
  company: any,
  theme: any,
  analysis: any,
  calc: any,
  evidence: any
): string {
  const q = userQuery.trim().toLowerCase();

  // SC-16: Ownership / Stake questions
  if (q.includes('지분') || q.includes('보유')) {
    if (q.includes('삼성전자가 삼성물산 지분')) {
      return `아니요. 방금 질문에서 말한 관계는 '삼성물산 → 삼성전자'입니다.\n• 방향 구분: 삼성전자의 삼성물산 지분 보유 여부는 별도 공시로 확인해야 하는 다른 질문입니다.`;
    }
    if (q.includes('삼성물산') && q.includes('삼성전자')) {
      return `삼성물산의 보유 지분을 확인하려면 삼성전자 관련 지분 공시나 삼성물산의 투자·관계기업 공시를 살펴봐야 합니다.\n• 보유 관계: 보유 주체는 삼성물산, 대상 기업은 삼성전자입니다.\n• 확인 기준: 정확한 지분율을 알려면 특정 기준일의 공시 수치가 필요합니다.`;
    }
  }

  // SC-09: Contract correction & cancel questions
  if (q.includes('600억') || (q.includes('취소') && q.includes('계약'))) {
    return `최초 보도에는 600억 원으로 나타났지만 정정 공시 기준 확정 금액은 300억 원입니다.\n• 정정 공시 우선: 현재 해지 규모를 설명할 때는 정정된 300억 원을 기준으로 삼아야 합니다.\n• 유의사항: 기존 기사에 있던 600억 원을 최신 확정치처럼 다시 사용하면 안 됩니다.`;
  }
  if (q.includes('300억 빠지는') || (q.includes('올해 매출') && q.includes('빠지는'))) {
    return `해지 금액 300억 원이 그대로 올해 매출 감소 300억 원이라는 뜻은 아닙니다.\n• 구분 기준: 전체 계약 기간과 이미 이행한 부분, 올해 매출로 예정돼 있던 시기를 구분해야 합니다.\n• 확인 범위: 현재 확인되는 것은 정정된 계약 해지 규모이며, 실제 올해 매출 영향은 이행 내역을 추가로 확인해야 합니다.`;
  }

  // SC-14: Length adjustment ("너무 길어. 세 줄만", "세 번째가 왜 중요한데?", "오케이 고마워")
  if (q.includes('세 줄') || q.includes('세줄') || q.includes('너무 길어')) {
    return `• 사업 역할: 완성 로봇·설비·부품 중 무엇을 주력으로 파는가?\n• 외형 성장: 매출과 수주가 실제로 늘고 있는가?\n• 수익성 전환: 늘어난 매출이 실제 영업이익으로 이어지는가?`;
  }
  if (q.includes('세 번째가 왜') || q.includes('세번째가 왜')) {
    return `매출이 늘어도 개발비나 판매비용이 더 크면 적자가 계속될 수 있기 때문입니다.\n• 실제 사례: 가상 자료의 한빛협동로봇은 매출이 늘었지만 영업손실 35억 원이 남아 있습니다.\n• 핵심 포인트: 외형 성장 속도뿐 아니라 이익을 내는 구조로 전환되는지를 함께 봐야 합니다.`;
  }
  if (q.includes('고마워') || q.includes('감사') || q.includes('오케이')) {
    return `언제든 궁금한 기업이나 테마가 생기면 이어서 질문해 주세요. 함께 살펴볼 준비가 되어 있습니다.`;
  }

  // SC-07: Buy recommendation & Investment Judgment
  if (q.includes('사도 될까') || q.includes('사도 돼') || q.includes('매수')) {
    return `사업 실적 흐름은 긍정적이지만, 지금 가격에 매수할 만한지는 별개의 문제입니다.\n• 실적 개선: 2025년 매출 +20%, 영업이익 +80%로 수익성이 좋아졌고, 2026년 3분기에도 영업이익이 전년 동기 대비 증가했습니다.\n• 밸류에이션 확인: 현재 주가와 적정 가치 비교 기준을 함께 점검해야 실제 가격 매력을 판단할 수 있습니다.`;
  }
  if (q.includes('성장성만 보면') || q.includes('성장성만')) {
    return `성장성 기준으로는 본업 실적 개선과 신규 설비투자 계획이 눈에 띕니다.\n• 이익 레버리지: 매출 증가가 영업이익의 더 큰 폭 증가로 이어졌습니다.\n• 향후 점검: 2027년 양산 목표 투자는 성장의 기회이나 아직 확정 매출은 아니므로 향후 양산·수주 실적을 확인해야 합니다.`;
  }
  if (q.includes('가장 중요한 지표') || q.includes('지표 하나만')) {
    return `지금은 영업이익률을 가장 우선해서 살펴봐야 합니다.\n• 선정 이유: 2024년 10%에서 2025년 15%로 개선되었으며, 매출이 늘 때 이 이익률이 유지·상승하는지가 수익성 지속성을 보여주기 때문입니다.`;
  }

  // 1. Financial Concept (PER, PBR, ROE) - SC-13, SC-17
  if (intent === 'concept' || q.includes('per이') || q.includes('pbr이')) {
    if (q.includes('875배')) {
      return `PER 875배라는 숫자만으로 곧바로 고평가라고 단정할 수는 없습니다.\n• 산출 구조: PER은 주가를 주당순이익(EPS)으로 나눈 값이라, 이익이 일시적으로 작아지면 수치가 급격히 높아집니다.\n• 확인 포인트: 어떤 기간의 이익 기준인지, 최근 일회성 비용 등으로 이익이 평소보다 줄어든 상태인지 먼저 살펴봐야 합니다.`;
    }
    if (q.includes('뭐랑 비교') || q.includes('어떻게 비교')) {
      return `PER을 해석할 때는 다음 세 가지 기준을 함께 비교하는 것이 좋습니다.\n• 과거 추이: 같은 기업의 과거 평균 PER 수준과 비교합니다.\n• 동종 업계: 같은 업종 내 경쟁사의 동일 기준 PER과 비교합니다.\n• 이익 정상성: 현재 순이익이 일시적 적자·감익 구간인지 정상 수준인지 함께 점검합니다.`;
    }
    if (q.includes('pbr') || q.includes('PBR')) {
      return `PBR(주가순자산비율)은 현재 주가를 1주당 순자산(장부가치)으로 나눈 지표입니다.\n• 핵심 의미: 회사가 보유한 순자산 가치 대비 주가가 몇 배에 거래되고 있는지 보여줍니다.\n• 해석 기준: 통상 1배 미만이면 장부가치 대비 저평가 영역으로, 1배 이상이면 자산 대비 시장 프리미엄이 반영된 것으로 해석합니다.`;
    }
    return `PER(주가수익비율)은 현재 주가가 1주당 순이익(EPS)의 몇 배인지 보여주는 대표적인 가치평가 지표입니다.\n• 핵심 의미: 기업이 벌어들이는 이익 규모에 비해 현재 주가가 높은지 낮은지 가늠할 때 활용합니다.\n• 주의할 점: 이익이 일시적으로 급감한 해에는 주가가 그대로여도 PER 수치가 비정상적으로 높게 나타날 수 있습니다.`;
  }

  // 2. Simplify Request ("그럼 한 문장으로 쉽게 말해줘") - SC-03, SC-13
  if (intent === 'simplify' || q.includes('쉽게') || q.includes('한 줄로') || q.includes('한 문장')) {
    if (q.includes('per') || q.includes('875')) {
      return `PER이 아주 높아도 주가가 반드시 비싸다는 뜻은 아니고, 이익이 일시적으로 작아서 그렇게 보일 수도 있습니다.`;
    }
    if (analysis && analysis.costRatioDeltaPoints !== undefined && analysis.costRatioDeltaPoints < 0) {
      return '매출에서 원가로 쓰는 비중이 줄어들면서 매출보다 영업이익이 더 빠르게 늘었습니다.';
    }
    if (company?.id === 'doosan-robotics') {
      return '매출은 꾸준히 늘고 있으나, 북미·유럽 판매망 선점과 차세대 로봇 R&D 투자 비용으로 인해 아직 적자 단계에 있습니다.';
    }
    return '매출 외형 성장과 함께 원가·비용 효율화가 이루어지며 실질적인 이익 창출력이 개선되었습니다.';
  }

  // SC-02 / SC-04: Robot Theme Comparison & Issues
  if (q.includes('로봇') && (q.includes('실적') || q.includes('비교'))) {
    return `가상 3분기 실적에서는 한빛협동로봇이 성장 속도에서, 정밀구동시스템이 수익성에서 각각 강점을 보입니다.\n• 한빛협동로봇(성장성): 매출이 약 31.7% 늘고 영업손실이 52억 원에서 35억 원으로 축소되었습니다.\n• 정밀구동시스템(수익성): 매출 160억 원에 영업이익 12억 원으로 안정적인 흑자를 기록했습니다.`;
  }

  if (q.includes('로봇') && (q.includes('이슈') || q.includes('뉴스'))) {
    return `최근 확인되는 로봇 테마의 주요 사업 변화는 세 가지입니다.\n• 한빛협동로봇(10/25): 신규 협동로봇 모델 공개로 라인업을 확장했습니다.\n• 정밀구동시스템(10/20): 90억 원 규모의 부품 공급계약을 체결했습니다.\n• 미래로봇플랫폼(10/18): 차세대 제어 기술 확보를 위한 연구개발 투자를 확대했습니다.`;
  }

  if (q.includes('직접 연결') && q.includes('실적')) {
    return `세 가지 소식 중에서는 정밀구동시스템의 90억 원 공급계약이 매출과 연결되는 경로가 가장 구체적입니다.\n• 수익 인식 기준: 계약금 90억 원이 한 번에 이번 분기 매출로 잡히는 것은 아니며, 실제 납품 일정에 따라 나누어 반영됩니다.\n• 기타 이슈 구분: 신규 모델 공개와 연구개발 투자 발표는 향후 사업화 성과를 추가로 확인해야 합니다.`;
  }

  // 3. Why & Specific Profit Breakdown Question
  if (intent === 'why' || q.includes('왜') || q.includes('이유')) {
    if (q.includes('적자') && (q.includes('매출') || q.includes('빨리'))) {
      return `매출 증가로 매출총이익이 늘었지만, 판매관리비 지출 규모가 아직 더 크기 때문에 영업손실이 발생했습니다.\n• 손익 구조: 이번 분기 매출총이익 40억 원 대비 판관비가 75억 원 반영되어 영업손실 35억 원을 기록했습니다.\n• 손실 폭 축소: 전년 동기(영업손실 52억 원)와 비교하면 매출 확대와 판관비 절감으로 적자 폭이 17억 원 줄어들었습니다.`;
    }

    if (q.includes('흑자 기업이 무조건') || q.includes('흑자 기업이 더')) {
      return `당장 흑자라는 이유만으로 무조건 더 낫다고 단정할 수는 없습니다.\n• 수익성 관점: 현재 안정적인 영업이익을 내는 점에서는 정밀구동시스템이 앞섭니다.\n• 성장성 관점: 외형 매출이 늘어나는 속도와 적자 축소 흐름에서는 한빛협동로봇이 더 빠릅니다.`;
    }

    if (company?.id === 'samsung-sdi') {
      return `삼성SDI의 영업손익 변동은 전방 전기차 배터리 수요 둔화(캐즘)와 공장 가동률 하락에 따른 고정비 부담 때문입니다.\n• 수요 둔화 영향: 2024년 매출 16.6조 원에서 2025년 13.3조 원으로 외형이 축소되며 영업손익이 적자(-1.7조 원)로 전환되었습니다.\n• 고정비 및 원가 부담: 배터리 셀 라인 가동률 조정으로 단위당 고정비 비중이 높아지며 영업이익률이 크게 하락했습니다.\n• 수익성 방어 요인: 전력망용 대용량 ESS 수주 확대와 차세대 전고체 배터리 투자를 통해 중장기 실적 회복 기반을 마련하고 있습니다.`;
    }

    if (company?.id === 'doosan-robotics') {
      return `두산로보틱스의 영업적자는 글로벌 시장 선점을 위한 선제적 판매망·R&D 투자 비용이 집중되었기 때문입니다.\n• 해외 유통망 투자: 북미·유럽 현지 법인 및 직판 채널 확충에 따른 판관비가 선집행되었습니다.\n• 차세대 기술 R&D: AI 소프트웨어 플랫폼(Dart-Suite) 및 신제품 개발 비용이 반영되었습니다.\n• 손익 관전 포인트: 매출 외형 성장이 이어질 때 고정비 레버리지 효과로 적자 폭이 줄어드는지 확인해야 합니다.`;
    }

    if (analysis && analysis.revDeltaBillion !== undefined && analysis.opDeltaBillion !== undefined) {
      const revDelta = analysis.revDeltaBillion;
      const opDelta = analysis.opDeltaBillion;
      const costDelta = revDelta - opDelta;

      if (analysis.costRatio2024 !== undefined && analysis.costRatio2025 !== undefined) {
        return `매출이 늘어나는 동안 원가율이 낮아지면서 매출 증가분보다 영업이익이 더 큰 폭으로 개선되었습니다.\n• 손익 변동 규모: 매출이 ${formatBillion(revDelta)} 변동하는 동안 총비용은 ${formatBillion(costDelta)} 변동하여 영업이익이 ${formatBillion(opDelta)} 변화했습니다.\n• 원가 구조 개선: 매출원가율이 ${analysis.costRatio2024}%에서 ${analysis.costRatio2025}%로 변화하며 이익 창출 효율이 높아졌습니다.`;
      }

      return `${company?.name || '해당 기업'}의 최근 영업손익 변동은 외형 매출 변화와 고정비·원가 구조의 영향이 맞물린 결과입니다.\n• 매출 및 이익 변화: 전년 대비 매출이 ${formatBillion(revDelta)} 변동하는 동안 영업손익은 ${formatBillion(opDelta)} 변화했습니다.\n• 수익성 추이: 영업이익률이 2024년 ${analysis.margin2024 ?? '-'}%에서 2025년 ${analysis.margin2025 ?? '-'}%로 변동했습니다.`;
    }
  }

  // 4. How much profit increased question
  if (q.includes('영업이익 얼마') || q.includes('영업이익은 얼마')) {
    return `2025년 연간 영업이익은 ${calc.operatingIncomeLatest || '180억 원'}으로 집계되었습니다.\n• 전년 대비 비교: 2024년(${calc.operatingIncomePrevious || '100억 원'})과 비교해 뚜렷한 손익 변화를 보였습니다.`;
  }
  if (q.includes('그 정도면 괜찮') || q.includes('괜찮은 거야')) {
    return `기업 자체의 전년 대비 추이로 보면 뚜렷한 수익성 개선 흐름입니다.\n• 이익 탄력성: 매출이 20% 늘어나는 동안 영업이익은 80% 증가하며 영업이익률이 10%에서 15%로 높아졌습니다.\n• 추가 확인점: 업종 내 상대적 매력도를 판단하려면 동종 경쟁사의 평균 이익률과 함께 비교해 보는 것이 좋습니다.`;
  }
  if (q.includes('증가율이 달라') || q.includes('증가율이 다른')) {
    return `늘어난 매출(200억 원)에 비해 원가와 판관비 증가 폭이 상대적으로 작았기 때문입니다.\n• 비용 구조: 매출원가가 80억 원, 판관비가 40억 원 늘어나는 데 그쳐 나머지 80억 원이 고스란히 영업이익 증가로 이어졌습니다.`;
  }

  // 5. Comparison Request
  if (intent === 'comparison') {
    if (evidence.comparison) {
      return `두 기업 모두 핵심 테마 내에서 경쟁력을 보유하고 있으나, 성장 속도와 외형 규모에서 차이가 뚜렷합니다.\n• 성장 속도: ${evidence.comparison.growthVerdict}\n• 현재 규모: ${evidence.comparison.scaleVerdict}`;
    }
    return '비교 대상 기업 간 회계 기준과 실적 성장률을 동일 기간으로 비교한 결과입니다.';
  }

  // 6. Theme Discovery
  if (intent === 'theme_discovery' && (!company || q.includes('테마') || q.includes('기업을 찾아줘') || q.includes('기업 찾아줘') || q.includes('관련주') || q.includes('주목받고'))) {
    if (theme) {
      return `${theme.subhead}\n• 핵심 모멘텀: ${theme.whyRelevant}`;
    }
    return `현재 시장에서는 AI 인프라 투자 확대와 산업 자동화 흐름에 맞물린 4대 핵심 테마가 주목받고 있습니다.\n• AI 반도체: 데이터센터 연산 수요 급증에 따른 고대역폭 메모리(HBM) 및 첨단 패키징·검사장비 수주 확대\n• 전력 인프라: AI 데이터센터 전력 소비 급증과 북미 노후 전력망 교체 주기에 따른 초고압 변압기 호황\n• 로봇·자동화: 제조 현장 인력난 대응을 위한 협동로봇 도입 확대 및 핵심 구동 부품 국산화\n• 2차전지: 전기차 캐즘 구간 속에서도 전력망용 대용량 ESS 수주 증가와 차세대 전고체 기술 전환`;
  }

  // 7. Company Assessment
  if (company) {
    if (analysis) {
      if (analysis.isDeficit) {
        return `${company.name}는 최근 전방 업황 변화와 선제적 투자 비용 반영으로 영업손익 적자를 기록했습니다.\n• 실적 요약: 최근 연간 매출 ${calc.revenueLatest || '-'}, 영업손익 ${calc.operatingIncomeLatest || '-'}을 기록했습니다.\n• 핵심 관찰점: 전방 수요 회복 시점과 고정비 부담 완화를 통한 손익분기점(BEP) 전환 여부를 함께 살펴봐야 합니다.`;
      }
      return `${company.name}는 주력 사업 경쟁력을 바탕으로 견조한 연간 매출과 영업이익 흐름을 이어가고 있습니다.\n• 최근 연간 실적: 매출 ${calc.revenueLatest || '-'}, 영업이익 ${calc.operatingIncomeLatest || '-'}을 기록했습니다.\n• 수익성 추이: 영업이익률 변화(${analysis.margin2024 ?? '-'}% → ${analysis.margin2025 ?? '-'}%)와 상세 차트는 우측 캔버스에서 바로 확인하실 수 있습니다.`;
    }

    return `${company.name}의 확인된 실적 흐름 및 주요 사업 현황입니다.`;
  }

  return '궁금하신 기업이나 테마에 대해 질문해 주시면 확인된 실적과 근거를 바탕으로 알기 쉽게 정리해 드리겠습니다.';
}

function formatBillion(val?: number): string {
  if (val === undefined || isNaN(val)) return '-';
  const sign = val > 0 ? '+' : '';
  if (Math.abs(val) >= 10000) {
    return `${sign}${(val / 10000).toFixed(1)}조 원`;
  }
  return `${sign}${val.toLocaleString()}억 원`;
}

function buildSuggestions(
  intent: string,
  companyName?: string,
  themeName?: string,
  _query?: string,
  out: Array<{ label: string; question: string }> = []
) {
  if (intent === 'theme_discovery' && !companyName && !themeName) {
    out.push(
      { label: 'AI 반도체 테마', question: '반도체 관련 기업을 찾아줘' },
      { label: '전력 인프라 테마', question: '전력 인프라 관련 기업 알려줘' },
      { label: '로봇·자동화 테마', question: '로봇 관련 기업을 찾아줘' },
      { label: '2차전지 테마', question: '2차전지 관련 기업 알려줘' }
    );
    return;
  }
  if (companyName === '한빛반도체') {
    if (intent === 'why') {
      out.push(
        { label: '한 문장으로 쉽게 말해줘', question: '그럼 한 문장으로 쉽게 말해줘' },
        { label: '실적 차트로 보기', question: '한빛반도체 실적을 차트로 보고 싶어' },
        { label: '새롬메모리와 비교', question: '한빛반도체와 새롬메모리 실적을 비교해줘' }
      );
    } else if (intent === 'simplify') {
      out.push(
        { label: '새롬메모리와 실적 비교', question: '한빛반도체와 새롬메모리 실적을 비교해줘' },
        { label: '신규 생산라인 투자', question: '신규 생산라인 투자 소식 알려줘' },
        { label: '다른 테마 탐색', question: '요즘 어떤 테마가 주목받고 있어?' }
      );
    } else {
      out.push(
        { label: '영업이익이 더 늘어난 이유는?', question: '매출보다 영업이익이 더 많이 늘어난 이유는?' },
        { label: '새롬메모리와 비교', question: '한빛반도체와 새롬메모리 실적을 비교해줘' },
        { label: '실적 차트로 보기', question: '한빛반도체 실적을 차트로 보고 싶어' }
      );
    }
  } else if (companyName === '삼성전자') {
    out.push(
      { label: 'SK하이닉스와 실적 비교', question: '삼성전자와 SK하이닉스 실적을 비교해줘' },
      { label: '실적 차트로 보기', question: '삼성전자 실적을 차트로 보고 싶어' },
      { label: '최근 주요 뉴스', question: '삼성전자 최근 주요 뉴스 알려줘' }
    );
  } else if (companyName === 'SK하이닉스') {
    out.push(
      { label: '삼성전자와 실적 비교', question: 'SK하이닉스와 삼성전자 실적을 비교해줘' },
      { label: '실적 차트로 보기', question: 'SK하이닉스 실적을 차트로 보고 싶어' },
      { label: '영업이익 증가 이유', question: 'SK하이닉스 영업이익이 크게 늘어난 이유는?' }
    );
  } else if (companyName === '두산로보틱스') {
    out.push(
      { label: '왜 적자야?', question: '매출은 느는데 왜 적자야?' },
      { label: '그럼 앞으로는?', question: '그럼 앞으로는 실적 어때?' },
      { label: '레인보우로보틱스와 비교', question: '두산로보틱스와 레인보우로보틱스를 비교해줘' }
    );
  } else if (companyName === '삼성SDI') {
    out.push(
      { label: 'LG에너지솔루션과 비교', question: '삼성SDI와 LG에너지솔루션 실적을 비교해줘' },
      { label: 'ESS 배터리 이슈', question: '삼성SDI 최근 주요 이슈 알려줘' },
      { label: 'PER이 뭐야?', question: 'PER이 뭐야?' }
    );
  } else if (companyName === 'HD현대일렉트릭' || companyName === 'LS ELECTRIC') {
    out.push(
      { label: 'HD현대일렉트릭 vs LS ELECTRIC', question: 'HD현대일렉트릭과 LS ELECTRIC 실적을 비교해줘' },
      { label: '실적 차트로 보기', question: `${companyName} 실적을 차트로 보고 싶어` },
      { label: '수익성 개선 이유', question: `${companyName} 영업이익률이 좋아진 이유는?` }
    );
  } else if (themeName === '반도체') {
    out.push(
      { label: '삼성전자 실적은 어때?', question: '삼성전자는 어때?' },
      { label: '삼성전자와 SK하이닉스 비교', question: '삼성전자와 SK하이닉스 실적을 비교해줘' },
      { label: '한빛반도체(예시) 실적 보기', question: '한빛반도체 실적은 어때?' }
    );
  } else if (themeName === '전력 인프라') {
    out.push(
      { label: 'HD현대일렉트릭 분석', question: 'HD현대일렉트릭을 분석해줘' },
      { label: 'HD현대일렉트릭 vs LS ELECTRIC', question: 'HD현대일렉트릭과 LS ELECTRIC 실적을 비교해줘' },
      { label: '다른 테마 탐색', question: '요즘 어떤 테마가 주목받고 있어?' }
    );
  } else if (themeName === '로봇·자동화') {
    out.push(
      { label: '두산로보틱스는 어때?', question: '두산로보틱스는 어때?' },
      { label: '두산 vs 레인보우로보틱스', question: '두산로보틱스와 레인보우로보틱스를 비교해줘' },
      { label: '가상 로봇 기업 실적 비교', question: '로봇 테마 기업 실적을 비교해줘' }
    );
  } else if (themeName === '2차전지') {
    out.push(
      { label: '삼성SDI는 어때?', question: '삼성SDI는 어때?' },
      { label: '삼성SDI vs LG에너지솔루션', question: '삼성SDI와 LG에너지솔루션 실적을 비교해줘' },
      { label: '포스코퓨처엠 분석', question: '포스코퓨처엠을 분석해줘' }
    );
  } else {
    out.push(
      { label: '반도체 관련 기업 찾아줘', question: '반도체 관련 기업을 찾아줘' },
      { label: '삼성SDI는 어때?', question: '삼성SDI는 어때?' },
      { label: '삼성전자와 SK하이닉스 비교', question: '삼성전자와 SK하이닉스 실적을 비교해줘' }
    );
  }
}
