# 📐 금융 팩트 스키마 및 용어 사전 (Financial Fact Schemas & Glossary)

## 1. 금융 팩트 DTO 규격 (`FinancialFact`)

백엔드와 프론트엔드가 공유하는 정규화된 금융 팩트 구조입니다.

```typescript
export interface FinancialFact {
  companyId: string;       // 종목 코드 또는 가상 기업 ID (예: '006400')
  metric: string;          // 지표 식별자 ('revenue', 'operatingIncome', 'per', 등)
  value: string;           // 기계 판독용 정밀 수치 문자열 (예: '13300000000000')
  formattedValue: string;  // 인간 판독용 포맷 문자열 (예: '13.3조 원', '12.5%')
  period: string;          // 결산 분기/연도 (예: '2025.12', '2025.3Q')
  periodType?: 'annual' | 'quarter'; // 연간 또는 분기 구분
  source: string;          // 출처명 (예: 'FnGuide', 'DART', '네이버증권')
}
```

---

## 2. 3대 핵심 밸류에이션 지표 용어 사전

캔버스 상단 지표 카드 내 `?` 툴팁 및 분석 보고서에서 제공하는 표준 금융 용어 해설입니다:

### 2.1. PER (주가수익비율, Price-to-Earnings Ratio)
* **공식:** $\text{PER} = \frac{\text{현재 주가}}{\text{1주당 순이익(EPS)}}$
* **설명:** 기업이 벌어들이는 1주당 순이익 대비 주가가 몇 배로 거래되고 있는지를 나타내는 지표입니다.
* **해석:** 낮을수록 기업 실적 대비 저평가되어 있음을 의미하며, 동일 업종 평균과 비교하여 평가합니다.

### 2.2. PBR (주가순자산비율, Price-to-Book Ratio)
* **공식:** $\text{PBR} = \frac{\text{현재 주가}}{\text{1주당 순자산(BPS)}}$
* **설명:** 기업의 순자산(총자산 - 총부채) 장부 가치 대비 주가의 상대적 수준을 나타냅니다.
* **해석:** PBR이 1배 미만이면 회사를 당장 청산했을 때의 자산 가치보다도 시가총액이 낮게 형성된 상태를 뜻합니다.

### 2.3. ROE (자기자본이익률, Return on Equity)
* **공식:** $\text{ROE} = \frac{\text{당기순이익}}{\text{자기자본}} \times 100\ (\%)$
* **설명:** 주주가 투자한 순수 자기자본으로 1년 동안 얼마나 효과적으로 돈을 벌었는지를 보여주는 수익성 지표입니다.
* **해석:** 보통 ROE가 10~15% 이상 지속되면 높은 주주가치 창출력을 지닌 우량 기업으로 평가받습니다.
