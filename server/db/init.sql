-- ====================================================================
-- 금융 AI 챗봇 (테마주 인사이트) MariaDB 11.4 LTS DDL 초기화 스크립트
-- 기반: 시스템 아키텍처 주요 테이블 설계 (논리 구조) + OpenDART 식별자 완비
-- 데이터베이스: ai_insight (UTF8MB4 인코딩)
-- ====================================================================

CREATE DATABASE IF NOT EXISTS `ai_insight` 
  DEFAULT CHARACTER SET utf8mb4 
  COLLATE utf8mb4_unicode_ci;

USE `ai_insight`;

-- 1. 대화 세션 테이블 (conversations)
-- 내용: 대화 세션 (ID, 제목, 생성일 등)
CREATE TABLE IF NOT EXISTS `conversations` (
  `id` VARCHAR(64) NOT NULL PRIMARY KEY COMMENT '대화 세션 ID (conv_...)',
  `title` VARCHAR(255) DEFAULT NULL COMMENT '대화 세션 제목',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '생성일',
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '수정일'
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 2. 대화 메시지 테이블 (messages)
-- 내용: 대화 메시지 (세션ID, 역할, 내용, 순서)
CREATE TABLE IF NOT EXISTS `messages` (
  `id` VARCHAR(64) NOT NULL PRIMARY KEY COMMENT '메시지 ID (msg_... or usr_...)',
  `conversation_id` VARCHAR(64) NOT NULL COMMENT '대화 세션 ID',
  `role` VARCHAR(20) NOT NULL COMMENT 'user | assistant',
  `headline` TEXT DEFAULT NULL COMMENT '1문장 핵심 결론 요약',
  `content` TEXT NOT NULL COMMENT '메시지 본문 내용',
  `sequence_order` INT NOT NULL DEFAULT 0 COMMENT '메시지 발화 순서',
  `result_id` VARCHAR(64) DEFAULT NULL COMMENT '연계된 분석 결과 ID',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '생성일',
  INDEX `idx_messages_conv` (`conversation_id`),
  INDEX `idx_messages_order` (`conversation_id`, `sequence_order`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 3. 대화 문맥 테이블 (conversation_context)
-- 내용: 대화 문맥 (관심 테마, 기업, 비교 대상)
CREATE TABLE IF NOT EXISTS `conversation_context` (
  `id` VARCHAR(64) NOT NULL PRIMARY KEY COMMENT '문맥 ID (ctx_...)',
  `conversation_id` VARCHAR(64) NOT NULL UNIQUE COMMENT '대화 세션 ID',
  `interest_theme_id` VARCHAR(64) DEFAULT NULL COMMENT '현재 관심 테마 ID',
  `interest_company_id` VARCHAR(64) DEFAULT NULL COMMENT '현재 관심 기업 ID',
  `comparison_company_ids` JSON DEFAULT NULL COMMENT '비교 대상 기업 ID 목록 (JSON Array)',
  `last_focus` VARCHAR(50) DEFAULT NULL COMMENT '최근 집중 영역 (theme|company|financials|news|valuation|outlook)',
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '최종 갱신 일시',
  INDEX `idx_context_conv` (`conversation_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 4. 기업 기본 정보 테이블 (companies)
-- 내용: 기업 기본 정보 (종목코드, DART 고유번호, 기업명, 섹터)
CREATE TABLE IF NOT EXISTS `companies` (
  `id` VARCHAR(64) NOT NULL PRIMARY KEY COMMENT '기업 고유 슬러그 (hanbit-semi 등)',
  `ticker` VARCHAR(20) NOT NULL COMMENT '종목코드 6자리',
  `corp_code` VARCHAR(8) DEFAULT NULL COMMENT '금융감독원 DART 8자리 고유번호 (OpenDART 연동용)',
  `name` VARCHAR(100) NOT NULL COMMENT '기업명',
  `sector` VARCHAR(100) DEFAULT NULL COMMENT '섹터/업종 분류',
  `market` VARCHAR(20) NOT NULL DEFAULT 'KOSPI' COMMENT 'KOSPI | KOSDAQ',
  `role_tag` VARCHAR(50) DEFAULT NULL COMMENT '테마 내 역할 태그',
  `description` TEXT DEFAULT NULL COMMENT '기업 소개',
  `business_summary` TEXT DEFAULT NULL COMMENT '사업 개요',
  `key_highlights` JSON DEFAULT NULL COMMENT '주요 관전 포인트 (JSON Array)',
  `valuation` JSON DEFAULT NULL COMMENT '현재가, PER, PBR, ROE (JSON Object)',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '등록일시',
  INDEX `idx_companies_ticker` (`ticker`),
  INDEX `idx_companies_corp_code` (`corp_code`),
  INDEX `idx_companies_sector` (`sector`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 5. 재무/지표 데이터 테이블 (financial_facts)
-- 내용: 재무/지표 데이터 (기업ID, 지표, 값, 기간)
CREATE TABLE IF NOT EXISTS `financial_facts` (
  `id` VARCHAR(64) NOT NULL PRIMARY KEY COMMENT '재무 팩트 ID (fact_...)',
  `company_id` VARCHAR(64) NOT NULL COMMENT '기업 ID',
  `company_name` VARCHAR(100) NOT NULL COMMENT '기업명',
  `metric` VARCHAR(50) NOT NULL COMMENT '재무 지표 (revenue, operatingIncome, roe, per, pbr 등)',
  `value` VARCHAR(100) NOT NULL COMMENT '원천 값',
  `formatted_value` VARCHAR(100) DEFAULT NULL COMMENT '포맷팅된 표시값 (예: 1.2조 원, 15.3%)',
  `unit` VARCHAR(50) NOT NULL COMMENT '단위 (KRW, KRW_100M, percent, multiple 등)',
  `period` VARCHAR(50) NOT NULL COMMENT '실적 기간 (예: 2024년, 2025.2Q)',
  `period_type` VARCHAR(20) DEFAULT 'annual' COMMENT 'annual | quarter',
  `basis` VARCHAR(20) DEFAULT 'CFS' COMMENT 'CFS(연결) | OFS(별도)',
  `kind` VARCHAR(20) NOT NULL DEFAULT 'actual' COMMENT 'actual | preliminary | guidance | consensus',
  `source_id` VARCHAR(64) DEFAULT NULL COMMENT '참조 출처 ID',
  `source_as_of` VARCHAR(50) DEFAULT NULL COMMENT '출처 기준 시점',
  `fetched_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '수집 일시',
  INDEX `idx_facts_company` (`company_id`),
  INDEX `idx_facts_metric` (`metric`),
  INDEX `idx_facts_period` (`period`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 6. 뉴스/이슈 정보 테이블 (news_events)
-- 내용: 뉴스/이슈 정보 (기업ID, 제목, 날짜, 원문URL)
CREATE TABLE IF NOT EXISTS `news_events` (
  `id` VARCHAR(64) NOT NULL PRIMARY KEY COMMENT '뉴스 이벤트 ID (news_...)',
  `company_id` VARCHAR(64) DEFAULT NULL COMMENT '연관 기업 ID',
  `title` VARCHAR(255) NOT NULL COMMENT '기사/이슈 제목',
  `event_date` VARCHAR(50) DEFAULT NULL COMMENT '뉴스 발행 날짜/시간',
  `snippet` TEXT NOT NULL COMMENT '기사 본문 요약',
  `article_url` TEXT DEFAULT NULL COMMENT '원문 URL (클릭 가능한 실제 링크)',
  `source` VARCHAR(100) NOT NULL COMMENT '언론사/출처명',
  `scope` VARCHAR(50) DEFAULT 'title_snippet' COMMENT 'title_snippet | full_article',
  `impact_summary` TEXT DEFAULT NULL COMMENT '주가/기업 영향 요약',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '수집 일시',
  INDEX `idx_news_company` (`company_id`),
  INDEX `idx_news_date` (`event_date`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 7. 출처 정보 테이블 (sources)
-- 내용: 출처 정보 (자료 유형, 접수번호, 문서ID, URL, 기준일)
CREATE TABLE IF NOT EXISTS `sources` (
  `id` VARCHAR(64) NOT NULL PRIMARY KEY COMMENT '출처 ID (src_...)',
  `material_type` VARCHAR(50) NOT NULL COMMENT '자료 유형 (정기보고서 | 수시공시 | 기사 | 시장정보)',
  `document_id` VARCHAR(100) DEFAULT NULL COMMENT '문서 고유 식별자',
  `rcept_no` VARCHAR(20) DEFAULT NULL COMMENT '금융감독원 DART 공시 14자리 접수번호 (원문 링크 직결용)',
  `document_title` VARCHAR(255) NOT NULL COMMENT '문서/보고서/기사 제목',
  `company_id` VARCHAR(64) DEFAULT NULL COMMENT '대상 기업 ID',
  `company_name` VARCHAR(100) DEFAULT NULL COMMENT '대상 기업명',
  `url` TEXT DEFAULT NULL COMMENT '공시 원문 또는 기사 URL',
  `base_date` VARCHAR(50) DEFAULT NULL COMMENT '자료 기준일 (예: 2025년 12월 말)',
  `reporting_period` VARCHAR(50) DEFAULT NULL COMMENT '보고 대상 기간',
  `accounting_standard` VARCHAR(50) DEFAULT NULL COMMENT '회계 기준 (연결 | 별도)',
  `cited_facts` JSON DEFAULT NULL COMMENT '해당 출처에서 인용된 수치 팩트 [{label, value}]',
  `calculation_formula` TEXT DEFAULT NULL COMMENT '지표 계산 산식',
  `calculation_description` TEXT DEFAULT NULL COMMENT '산식 해설',
  `quote_text` TEXT DEFAULT NULL COMMENT '원문 인용 구문',
  `is_mock` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '가상 픽스처 여부',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '등록 일시',
  INDEX `idx_sources_comp` (`company_id`),
  INDEX `idx_sources_rcept` (`rcept_no`),
  INDEX `idx_sources_type` (`material_type`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 8. 분석 결과 테이블 (analysis_results)
-- 내용: 분석 결과 (세션ID, 유형, 요약, 근거ID)
CREATE TABLE IF NOT EXISTS `analysis_results` (
  `id` VARCHAR(64) NOT NULL PRIMARY KEY COMMENT '분석 결과 ID (res_...)',
  `conversation_id` VARCHAR(64) NOT NULL COMMENT '대화 세션 ID',
  `analysis_type` VARCHAR(50) NOT NULL DEFAULT 'company_assessment' COMMENT '분석 유형 (why | comparison | theme_discovery | company_assessment 등)',
  `summary` TEXT DEFAULT NULL COMMENT '분석 요약 결론 (1문장 직답 및 핵심)',
  `evidence_id` VARCHAR(64) DEFAULT NULL COMMENT '대표 근거 ID (또는 evidence_links 기준)',
  `target_theme_id` VARCHAR(64) DEFAULT NULL COMMENT '대상 테마 ID',
  `target_company_id` VARCHAR(64) DEFAULT NULL COMMENT '대상 기업 ID',
  `company_name` VARCHAR(100) DEFAULT NULL COMMENT '대상 기업명',
  `ticker` VARCHAR(20) DEFAULT NULL COMMENT '종목코드',
  `mode` VARCHAR(20) NOT NULL DEFAULT 'mock' COMMENT 'live | mock',
  `key_metrics` JSON DEFAULT NULL COMMENT '핵심 재무 지표 (매출, 영업손익, 증감률 등)',
  `observation_points` JSON DEFAULT NULL COMMENT '함께 볼 점 (관전 포인트)',
  `chart_points` JSON DEFAULT NULL COMMENT '차트 시계열 데이터',
  `basic_quote` JSON DEFAULT NULL COMMENT '현재가 및 등락률 시세',
  `comparison` JSON DEFAULT NULL COMMENT '기업 간 비교 요약 데이터',
  `section_status` JSON DEFAULT NULL COMMENT '캔버스 섹션별 상태 ok/missing/error',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '생성 일시',
  INDEX `idx_analysis_results_conv` (`conversation_id`),
  INDEX `idx_analysis_results_comp` (`target_company_id`),
  INDEX `idx_analysis_results_type` (`analysis_type`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 9. 분석과 근거의 연결 테이블 (evidence_links)
-- 내용: 분석과 근거의 연결 (결과ID, 수치ID, 출처ID)
CREATE TABLE IF NOT EXISTS `evidence_links` (
  `id` VARCHAR(64) NOT NULL PRIMARY KEY COMMENT '연결 매핑 ID (evl_...)',
  `result_id` VARCHAR(64) NOT NULL COMMENT '분석 결과 ID',
  `fact_id` VARCHAR(64) DEFAULT NULL COMMENT '인용된 재무 수치 ID (financial_facts.id)',
  `source_id` VARCHAR(64) NOT NULL COMMENT '인용된 원천 출처 ID (sources.id)',
  `label` VARCHAR(255) NOT NULL COMMENT '표시 라벨',
  `url` TEXT DEFAULT NULL COMMENT '원문 바로가기 URL',
  `source_as_of` VARCHAR(50) DEFAULT NULL COMMENT '출처 기준 시점',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '연결 일시',
  INDEX `idx_evl_result` (`result_id`),
  INDEX `idx_evl_fact` (`fact_id`),
  INDEX `idx_evl_source` (`source_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 10. 캔버스 설정 테이블 (canvas_views)
-- 내용: 캔버스 설정 (기업, 지표, 기간, 표시 옵션)
CREATE TABLE IF NOT EXISTS `canvas_views` (
  `id` VARCHAR(64) NOT NULL PRIMARY KEY COMMENT '캔버스 설정 ID (cnv_...)',
  `result_id` VARCHAR(64) NOT NULL COMMENT '연계된 분석 결과 ID',
  `conversation_id` VARCHAR(64) NOT NULL COMMENT '대화 세션 ID',
  `company_id` VARCHAR(64) DEFAULT NULL COMMENT '표시 대상 기업 ID',
  `active_tab` VARCHAR(50) NOT NULL DEFAULT 'financials' COMMENT '기본 활성 탭 (stock | financials | news)',
  `metrics_config` JSON DEFAULT NULL COMMENT '표시할 지표 설정 (매출, 영업이익, 이익률 등)',
  `period_range` VARCHAR(50) DEFAULT 'recent_4y' COMMENT '표시 기간 범위 (recent_4y | recent_6q)',
  `display_options` JSON DEFAULT NULL COMMENT '시각화 옵션 (영점 기준선, 툴팁, 수치 라벨 직접 표시 등)',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '생성 일시',
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '수정 일시',
  INDEX `idx_canvas_result` (`result_id`),
  INDEX `idx_canvas_conv` (`conversation_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 11. 테마 마스터 테이블 (themes)
CREATE TABLE IF NOT EXISTS `themes` (
  `id` VARCHAR(64) NOT NULL PRIMARY KEY COMMENT '테마 슬러그 (semiconductor, power-infra 등)',
  `name` VARCHAR(100) NOT NULL COMMENT '테마명',
  `headline` VARCHAR(255) NOT NULL COMMENT '헤드라인',
  `subhead` TEXT DEFAULT NULL COMMENT '서브헤드',
  `description` TEXT DEFAULT NULL COMMENT '상세 설명',
  `why_relevant` TEXT DEFAULT NULL COMMENT '주목받는 이유',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 12. 테마 - 기업 매핑 테이블 (theme_companies)
CREATE TABLE IF NOT EXISTS `theme_companies` (
  `id` VARCHAR(64) NOT NULL PRIMARY KEY COMMENT '매핑 ID',
  `theme_id` VARCHAR(64) NOT NULL COMMENT '테마 ID',
  `company_id` VARCHAR(64) NOT NULL COMMENT '기업 ID',
  `role_tag` VARCHAR(50) NOT NULL COMMENT '역할 태그 (메모리 제조, 패키징 부품 등)',
  `what_business` TEXT DEFAULT NULL COMMENT '어떤 사업인가요?',
  `theme_connection` TEXT DEFAULT NULL COMMENT '테마와의 연결',
  `evidence_count` INT NOT NULL DEFAULT 0 COMMENT '사업 근거 개수',
  `is_featured` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '대표 종목 여부',
  INDEX `idx_tc_theme` (`theme_id`),
  INDEX `idx_tc_company` (`company_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
