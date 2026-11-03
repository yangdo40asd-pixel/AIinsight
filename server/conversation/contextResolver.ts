import { QueryIntent } from '../../src/types/index.js';
import { COMPANIES, THEMES } from '../adapters/themeCatalog.js';

export interface ResolvedContext {
  intent: QueryIntent;
  targetThemeId: string | null;
  targetCompanyId: string | null;
  comparisonCompanyIds: string[];
  isTopicSwitch: boolean;
  isCanvasExplicitlyRequested: boolean;
  canvasActiveTab?: 'stock' | 'financials' | 'news';
  focusPeriod?: string;
  clarificationNeeded?: boolean;
}

export function resolveContext(
  userQuery: string,
  currentThemeId: string | null,
  currentCompanyId: string | null,
  previousCompareCompanyIds: string[] = []
): ResolvedContext {
  const query = userQuery.trim().toLowerCase();

  // 1. Check for explicit canvas/table/chart display request
  const isCanvasExplicitlyRequested =
    query.includes('차트') ||
    query.includes('그래프') ||
    query.includes('지표') ||
    query.includes('표로') ||
    query.includes('표 보여') ||
    query.includes('캔버스') ||
    query.includes('재무표') ||
    query.includes('상세 자료') ||
    query.includes('엑셀');

  let canvasActiveTab: 'stock' | 'financials' | 'news' | undefined;
  if (query.includes('주가') || query.includes('거래량') || query.includes('시세')) {
    canvasActiveTab = 'stock';
  } else if (query.includes('차트') || query.includes('실적') || query.includes('재무') || query.includes('이익률')) {
    canvasActiveTab = 'financials';
  } else if (query.includes('뉴스') || query.includes('공시') || query.includes('소식')) {
    canvasActiveTab = 'news';
  }

  // 2. Entity recognition: Themes
  let detectedThemeId: string | null = null;
  if (query.includes('반도체') || query.includes('hbm') || query.includes('패키징') || query.includes('메모리')) {
    detectedThemeId = 'semiconductor';
  } else if (query.includes('로봇') || query.includes('자동화')) {
    detectedThemeId = 'robotics';
  } else if (query.includes('2차전지') || query.includes('이차전지') || query.includes('배터리') || query.includes('양극재')) {
    detectedThemeId = 'secondary-battery';
  } else if (query.includes('전력') || query.includes('변압기') || query.includes('전력망') || query.includes('인프라')) {
    detectedThemeId = 'power-infra';
  }

  // 3. Entity recognition: Companies (exact name & explicit aliases, sorted longest first to prevent prefix collisions)
  const matchedCompanyIds: string[] = [];
  const addMatchedCompany = (id: string) => {
    if (!matchedCompanyIds.includes(id)) {
      matchedCompanyIds.push(id);
    }
  };

  // Explicit multi-company / alias rules in order of appearance in query
  const aliasEntries: Array<{ pattern: string; id: string }> = [
    { pattern: '한빛협동로봇', id: 'hanbit-robotics' },
    { pattern: '정밀구동시스템', id: 'precision-drive' },
    { pattern: '미래로봇플랫폼', id: 'mirae-robot' },
    { pattern: '한빛반도체', id: 'hanbit-semi' },
    { pattern: '새롬메모리', id: 'saerom-memo' },
    { pattern: '새롬장비', id: 'saerom-equip' },
    { pattern: '정우기판', id: 'jungwoo-sub' },
    { pattern: '레인보우로보틱스', id: 'rainbow-robotics' },
    { pattern: '레인보우로봇', id: 'rainbow-robotics' },
    { pattern: '두산로보틱스', id: 'doosan-robotics' },
    { pattern: '두산로봇', id: 'doosan-robotics' },
    { pattern: 'lg에너지솔루션', id: 'lg-energy-solution' },
    { pattern: '엘지에너지솔루션', id: 'lg-energy-solution' },
    { pattern: '엘지엔솔', id: 'lg-energy-solution' },
    { pattern: 'lg엔솔', id: 'lg-energy-solution' },
    { pattern: 'hd현대일렉트릭', id: 'hd-hyundai-electric' },
    { pattern: '현대일렉트릭', id: 'hd-hyundai-electric' },
    { pattern: '현대일렉', id: 'hd-hyundai-electric' },
    { pattern: 'ls electric', id: 'ls-electric' },
    { pattern: 'ls일렉트릭', id: 'ls-electric' },
    { pattern: 'ls일렉', id: 'ls-electric' },
    { pattern: '엘에스일렉', id: 'ls-electric' },
    { pattern: '포스코퓨처엠', id: 'posco-future-m' },
    { pattern: '퓨처엠', id: 'posco-future-m' },
    { pattern: '삼성sdi', id: 'samsung-sdi' },
    { pattern: '삼성물산', id: 'samsung-cnt' },
    { pattern: '삼성전자', id: 'samsung-elec' },
    { pattern: 'sk하이닉스', id: 'sk-hynix' },
    { pattern: '하이닉스', id: 'sk-hynix' },
    { pattern: '에스에프에이', id: 'sfa' },
    { pattern: '에스피지', id: 'spg' },
    { pattern: 'spg', id: 'spg' },
    { pattern: '로보티즈', id: 'robotis' },
  ];

  // Find all occurrences with their index in query so order of mention is preserved
  const occurrences: Array<{ index: number; id: string; length: number }> = [];
  for (const entry of aliasEntries) {
    const idx = query.indexOf(entry.pattern);
    if (idx !== -1) {
      occurrences.push({ index: idx, id: entry.id, length: entry.pattern.length });
    }
  }

  // Fallback for "한빛" alone when not followed by "협동로봇"
  if (occurrences.length === 0 && query.includes('한빛')) {
    occurrences.push({ index: query.indexOf('한빛'), id: 'hanbit-semi', length: 2 });
  }

  occurrences.sort((a, b) => a.index - b.index || b.length - a.length);
  for (const occ of occurrences) {
    addMatchedCompany(occ.id);
  }

  const detectedCompanyId: string | null = matchedCompanyIds[0] || null;
  const comparisonCompanyIds: string[] = matchedCompanyIds.slice(1);

  // General theme question (e.g. "요즘 어떤 테마가 주목받고 있어?")
  const isBroadThemeQuery =
    (query.includes('어떤 테마') ||
      query.includes('테마주') ||
      query.includes('테마 추천') ||
      query.includes('살펴볼 만한 테마') ||
      query.includes('유망한 테마')) &&
    !detectedCompanyId;

  // Detect explicit topic switch (e.g. "이번엔 2차전지", "로봇으로 바꿔줘", or new company from different theme)
  const isTopicSwitch =
    isBroadThemeQuery ||
    (detectedThemeId !== null && detectedThemeId !== currentThemeId && !detectedCompanyId) ||
    (detectedCompanyId !== null && detectedCompanyId !== currentCompanyId) ||
    query.includes('이번엔') ||
    query.includes('다른 테마') ||
    query.includes('주제 전환');

  // Effective company and theme resolution
  let targetCompanyId: string | null = isBroadThemeQuery ? null : detectedCompanyId;

  // Resolve pronouns & anaphora when no company was explicitly named in this turn
  const isFollowUpContextQuery =
    !isBroadThemeQuery &&
    !detectedThemeId &&
    !detectedCompanyId &&
    currentCompanyId !== null &&
    !(query.includes('per이 뭐야') || query.includes('pbr이 뭐야') || query.includes('roe가 뭐야'));

  if (!targetCompanyId && isFollowUpContextQuery && currentCompanyId) {
    targetCompanyId = currentCompanyId;
  }

  let targetThemeId: string | null = null;
  if (isBroadThemeQuery) {
    targetThemeId = null;
  } else if (detectedThemeId) {
    targetThemeId = detectedThemeId;
  } else if (targetCompanyId && COMPANIES[targetCompanyId]?.themeIds?.length) {
    // Always sync theme to the active company's theme
    targetThemeId = COMPANIES[targetCompanyId].themeIds[0];
  } else {
    targetThemeId = currentThemeId;
  }

  // 4. Intent classification
  let intent: QueryIntent = 'other';

  const isComparisonQuery =
    query.includes('비교') ||
    query.includes('어디가 좋아') ||
    query.includes('누가 더') ||
    query.includes('어느 쪽') ||
    query.includes('차이는') ||
    query.includes('차이가') ||
    (comparisonCompanyIds.length > 0 && !query.includes('지분'));

  if (
    (query.includes('per이 뭐야') ||
      query.includes('pbr이 뭐야') ||
      query.includes('roe가 뭐야') ||
      query.includes('용어') ||
      (query.endsWith('뭐야?') && !targetCompanyId)) &&
    !query.includes('875')
  ) {
    intent = 'concept';
  } else if (query.includes('한 문장으로') || query.includes('쉽게 말해') || query.includes('간단히 말해') || query.includes('세 줄') || query.includes('세줄')) {
    intent = 'simplify';
  } else if (query.includes('요약') || query.includes('정리해줘') || query.includes('지금까지 내용')) {
    intent = 'summary';
  } else if (
    isBroadThemeQuery ||
    query.includes('기업을 찾아줘') ||
    query.includes('기업 찾아줘') ||
    query.includes('관련 기업') ||
    query.includes('관련주') ||
    (targetThemeId && !targetCompanyId && !isComparisonQuery && (query.includes('역할') || query.includes('테마') || query.includes('어떤 기업') || query.includes('알려줘') || query.includes('찾아줘')))
  ) {
    intent = 'theme_discovery';
    if (!detectedCompanyId) targetCompanyId = null;
  } else if (isComparisonQuery) {
    intent = 'comparison';
  } else if (query.includes('왜') || query.includes('이유') || query.includes('원인') || query.includes('달라')) {
    intent = 'why';
  } else if (query.includes('앞으로') || query.includes('전망') || query.includes('내년') || query.includes('성장 가능성') || query.includes('사도 될까') || query.includes('사도 돼') || query.includes('매수')) {
    intent = 'outlook';
  } else if (query.includes('이슈') || query.includes('뉴스') || query.includes('소식') || query.includes('사건') || query.includes('공시')) {
    intent = 'news';
  } else if (query.includes('얼마야') || query.includes('얼마나 늘었') || query.includes('영업이익은 얼마') || query.includes('주가') || query.includes('875')) {
    intent = 'financial_lookup';
  } else if (targetCompanyId) {
    intent = 'company_assessment';
  } else if (targetThemeId && !targetCompanyId) {
    intent = 'theme_discovery';
  }

  // If user asks to compare with another company while already focusing on a company
  if (intent === 'comparison' && detectedCompanyId && currentCompanyId && detectedCompanyId !== currentCompanyId) {
    targetCompanyId = currentCompanyId;
    if (!comparisonCompanyIds.includes(detectedCompanyId)) {
      comparisonCompanyIds.push(detectedCompanyId);
    }
  }

  // Comparison defaults ONLY if intent is explicitly 'comparison'
  if (intent === 'comparison' && comparisonCompanyIds.length === 0) {
    if (previousCompareCompanyIds.length > 0) {
      comparisonCompanyIds.push(...previousCompareCompanyIds.filter((id) => id !== targetCompanyId));
    } else if (targetCompanyId === 'hanbit-semi') {
      comparisonCompanyIds.push('saerom-memo');
    } else if (targetCompanyId === 'saerom-memo') {
      comparisonCompanyIds.push('hanbit-semi');
    } else if (targetCompanyId === 'samsung-elec') {
      comparisonCompanyIds.push('sk-hynix');
    } else if (targetCompanyId === 'sk-hynix') {
      comparisonCompanyIds.push('samsung-elec');
    } else if (targetCompanyId === 'samsung-sdi') {
      comparisonCompanyIds.push('lg-energy-solution');
    } else if (targetCompanyId === 'lg-energy-solution') {
      comparisonCompanyIds.push('samsung-sdi');
    } else if (targetCompanyId === 'doosan-robotics') {
      comparisonCompanyIds.push('rainbow-robotics');
    } else if (targetCompanyId === 'rainbow-robotics') {
      comparisonCompanyIds.push('doosan-robotics');
    } else if (targetCompanyId === 'hd-hyundai-electric') {
      comparisonCompanyIds.push('ls-electric');
    } else if (targetCompanyId === 'ls-electric') {
      comparisonCompanyIds.push('hd-hyundai-electric');
    } else if (targetThemeId === 'robotics') {
      targetCompanyId = 'hanbit-robotics';
      comparisonCompanyIds.push('precision-drive');
    }
  }

  // Clear comparisonCompanyIds if intent is NOT comparison
  const effectiveComparisonIds = intent === 'comparison' ? comparisonCompanyIds : [];

  return {
    intent,
    targetThemeId,
    targetCompanyId,
    comparisonCompanyIds: effectiveComparisonIds,
    isTopicSwitch,
    isCanvasExplicitlyRequested,
    canvasActiveTab,
  };
}
