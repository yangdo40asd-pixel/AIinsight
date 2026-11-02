import { NewsEvidence } from '../../src/types/index.js';

export const COMPANY_NEWS: Record<string, NewsEvidence[]> = {
  // 한빛반도체 (Fixture)
  'hanbit-semi': [
    {
      id: 'SRC-HB-NEWS-01',
      companyIds: ['hanbit-semi'],
      eventId: 'evt-hb-facility-investment',
      title: '2027년 양산 목표 신규 제품 설비투자 2,000억 원 발표',
      snippet: '차세대 고성능 반도체 수요에 대응하기 위해 2027년 양산을 목표로 2,000억 원 규모의 신규 생산라인 설비투자를 결정했다고 발표했습니다.',
      publishedAt: '2026-10-27',
      source: '가상 경제뉴스',
      scope: 'title_snippet',
      impactSummary: '설비투자 발표는 미래 양산 계획이며 2025년 확정 매출 증가 원인으로 취급하지 않습니다.',
    },
    {
      id: 'SRC-HB-NEWS-02',
      companyIds: ['hanbit-semi'],
      eventId: 'evt-hb-contract-correction',
      title: '기존 공급계약 해지 금액 정정: 최초 600억 원 → 최종 공시 300억 원',
      snippet: '최초 보도에는 600억 원으로 나타났으나, 정정 공시 기준 최종 계약 해지 금액은 300억 원으로 확정되었습니다.',
      publishedAt: '2026-10-21',
      source: '가상 공시',
      scope: 'title_snippet',
      impactSummary: '정정 후 최종 금액 300억 원이 유효 기준이며, 해지액 전체가 당기 매출 감소로 직결되지는 않습니다.',
    },
  ],

  // 한빛협동로봇 (가상 Fixture)
  'hanbit-robotics': [
    {
      id: 'SRC-HBR-NEWS-01',
      companyIds: ['hanbit-robotics'],
      eventId: 'evt-hbr-new-model',
      title: '신규 고가반하중 협동로봇 모델 공개',
      snippet: '제조 및 물류 작업자를 지원하는 차세대 협동로봇 신규 모델을 공개했습니다. 제품 공개 자체가 당기 확정 매출 증가를 뜻하지는 않습니다.',
      publishedAt: '2026-10-25',
      source: '가상 산업뉴스',
      scope: 'title_snippet',
    },
  ],

  // 정밀구동시스템 (가상 Fixture)
  'precision-drive': [
    {
      id: 'SRC-PD-NEWS-01',
      companyIds: ['precision-drive'],
      eventId: 'evt-pd-supply-contract',
      title: '신규 생산라인 관련 부품 공급계약 90억 원 체결',
      snippet: '로봇 정밀 감속기 관련 90억 원 규모의 공급계약을 체결했습니다. 계약액 전체가 해당 분기 매출로 즉시 인식되는 것은 아닙니다.',
      publishedAt: '2026-10-20',
      source: '가상 공시',
      scope: 'title_snippet',
    },
  ],

  // 미래로봇플랫폼 (가상 Fixture)
  'mirae-robot': [
    {
      id: 'SRC-MR-NEWS-01',
      companyIds: ['mirae-robot'],
      eventId: 'evt-mr-rd-invest',
      title: '지능형 로봇 소프트웨어 연구개발(R&D) 투자 확대 발표',
      snippet: '로봇 자율주행 및 파지 알고리즘 고도화를 위한 연구개발 투자 확대를 발표했습니다. 투자 발표와 실제 실적 인식은 구분됩니다.',
      publishedAt: '2026-10-18',
      source: '가상 기술뉴스',
      scope: 'title_snippet',
    },
  ],
};
