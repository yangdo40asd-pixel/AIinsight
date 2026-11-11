# 📚 테마주 인사이트 기술 문서 라이브러리 (Theme Insight Docs Hub)

테마주 인사이트의 전체 시스템 설계, 하네스 엔지니어링 방법론, 데이터 파이프라인, 금융 UI/UX 규격을 망라한 종합 기술 문서 허브입니다.

---

## 📑 문서 디렉토리 구조 (Documentation Index)

```
/docs
├── README.md                                  (현재 문서: 문서 총람 및 가이드)
│
├── 00-prd-and-specs/                          (종합 설계서 및 기획 명세 원본)
│   ├── 01-종합_설계서_PRD.md                     (제품 요구사항 PRD 및 하네스 설계)
│   ├── 02-통합_구현명세서_v2.md                  (8개 화면 기준 UX/UI 및 대화 루프)
│   ├── 03-멀티턴_대화_수용테스트집.md             (56개 복합 금융 질의 골든 테스트)
│   ├── 04-사용자_흐름_설계서.md                  (탐색-분석-평가 사용자 여정)
│   └── 05-기술스택_아키텍처_요약서.md              (기술 스택 및 아키텍처 요약)
│
├── 01-architecture/                           (시스템 구조 및 기술 스택)
│   ├── tech-stack-and-architecture.md         (공식 기술 스택 및 아키텍처 요약서)
│   └── system-architecture.md                 (3-Tier 구조, 시퀀스 다이어그램 및 API 계약)
│
├── 02-harness-engineering/                    (하네스 엔지니어링 핵심 기법)
│   ├── 01-core-invariants.md                  (5대 불변 규칙 및 금융 가드레일)
│   ├── 02-prompt-and-orchestration-harness.md (Groq LPU 프롬프트 설계 & 2단계 합성 엔진)
│   ├── 03-eval-and-benchmark-harness.md       (4단계 검증 체계 및 골든 QA 벤치마크)
│   └── 04-error-budgets-and-resilience.md     (장애 대응 복원력, 서킷 브레이커 & 타임아웃)
│
├── 03-data-pipeline/                          (증권 데이터 파이프라인)
│   ├── naver-finance-pipeline.md              (네이버 증권 API, FnGuide 실적 & 뉴스 수집)
│   └── financial-fact-schemas.md              (정규화 팩트 스키마 및 PER/PBR/ROE 사전)
│
├── 04-ui-ux-guidelines/                       (대화형 금융 UX 가이드라인)
│   ├── conversational-ux-principles.md        (대화 중심 UX 흐름 및 무결점 타이포그래피)
│   └── canvas-and-visualizations.md           (고대비 차트 접근성 & 정밀 엑셀 내보내기)
│
└── 계획/                                       (단계별 작업 계획 및 이력 관리 폴더)
    ├── README.md                              (계획 폴더 운영 기준 및 목차)
    ├── 현재/                                   (우선순위 순으로 정렬된 현재 작업 계획서 01~06)
    │   ├── 계획01_의도분류_뉴스수집_및_답변생성엔진_정상화.md
    │   ├── 계획02_단일종목_주가실적분석_및_PER밸류에이션_정비.md
    │   ├── 계획03_투자매력도평가_변화의배경_제거_및_지표해석_정비.md
    │   ├── 계획04_기업비교_3열표UI_및_회계기준_비교차단_해체.md
    │   ├── 계획05_테마탐색_본문간결화_및_기업카드_중복제거.md
    │   └── 계획06_후속추가탐색_비상장사차단_및_3줄요약_문맥정비.md
    └── 이력/                                   (이전 단계 계획서 보관)
        └── 계획00_Python_NiceGUI_FastAPI_전환계획.md
```

---

## 🚀 빠른 시작 가이드 (Quick Start)

### 1. 환경 설정
```bash
cp .env.example .env
# GROQ_API_KEY 설정 (Groq LPU 초고속 추론 활성화)
```

### 2. 로컬 실행
* **Windows:** `start.bat` 더블 클릭 (원클릭 자동 실행)
* **터미널:** `python -m pip install -r requirements.txt` 실행 후 `python main.py`
* 브라우저에서 `http://localhost:8080` 접속

---

## 🏛️ 하네스 엔지니어링 5대 불변 법칙 요약

1. **질문 직접 해결 (Direct Conclusion First):** 서두의 군더더기 없이 첫 문장에서 결론 직답.
2. **AI 마크다운 잡음 제거 (No Markdown Noise):** `**`, `###` 특수문자 전면 배제 및 가독성 높은 불릿(`•`) 포맷.
3. **채팅 우선, 캔버스 선택 (Chat First, Canvas Optional):** 대화창만으로 결론 완결, 필요 시 우측 캔버스로 심층 확인.
4. **정직한 출처와 수치 무결성 (Strict Fact Verification):** 공인 재무 데이터만 인용, 실제 클릭 가능한 기사 URL 제공.
5. **독립적 로컬 구동 (100% Local Independence):** 외부 IDE 없이 `start.bat` 단독 구동.

---

## 🌿 Git 브랜치 운영 원칙 (Branch Governance)

* **작업 전용 브랜치 (`develop`):** 모든 작업 결과물은 **`main`이 아닌 내 브랜치(`develop`)에만** 커밋 및 푸시합니다 (`git push origin develop`).
* **`main` 직접 푸시 금지:** 팀 협업 충돌 방지를 위해 `main` 브랜치에는 직접 푸시하지 않습니다.

