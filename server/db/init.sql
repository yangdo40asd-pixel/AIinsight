-- ====================================================================
-- AIinsight 금융 테마주 어시스턴트 MariaDB DDL 초기화 스크립트
-- 데이터베이스: ai_insight (UTF8MB4 인코딩)
-- ====================================================================

CREATE DATABASE IF NOT EXISTS `ai_insight` 
  DEFAULT CHARACTER SET utf8mb4 
  COLLATE utf8mb4_unicode_ci;

USE `ai_insight`;

-- 1. 대화 세션 테이블
CREATE TABLE IF NOT EXISTS `conversations` (
  `id` VARCHAR(64) NOT NULL PRIMARY KEY,
  `current_theme_id` VARCHAR(64) DEFAULT NULL,
  `current_company_id` VARCHAR(64) DEFAULT NULL,
  `title` VARCHAR(255) DEFAULT NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 2. 대화 메시지 테이블
CREATE TABLE IF NOT EXISTS `chat_messages` (
  `id` VARCHAR(64) NOT NULL PRIMARY KEY,
  `conversation_id` VARCHAR(64) NOT NULL,
  `role` VARCHAR(20) NOT NULL, -- 'user' | 'assistant'
  `headline` TEXT DEFAULT NULL,
  `content` TEXT NOT NULL,
  `result_id` VARCHAR(64) DEFAULT NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  INDEX `idx_chat_messages_conv` (`conversation_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 3. 분석 결과 스냅샷 테이블
CREATE TABLE IF NOT EXISTS `analysis_results` (
  `id` VARCHAR(64) NOT NULL PRIMARY KEY,
  `conversation_id` VARCHAR(64) NOT NULL,
  `target_theme_id` VARCHAR(64) DEFAULT NULL,
  `target_company_id` VARCHAR(64) DEFAULT NULL,
  `company_name` VARCHAR(100) DEFAULT NULL,
  `ticker` VARCHAR(20) DEFAULT NULL,
  `mode` VARCHAR(20) NOT NULL DEFAULT 'mock', -- 'live' | 'mock'
  `summary_headline` TEXT DEFAULT NULL,
  `key_metrics` JSON DEFAULT NULL,
  `observation_points` JSON DEFAULT NULL,
  `chart_points` JSON DEFAULT NULL,
  `basic_quote` JSON DEFAULT NULL,
  `comparison` JSON DEFAULT NULL,
  `section_status` JSON DEFAULT NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  INDEX `idx_analysis_results_conv` (`conversation_id`),
  INDEX `idx_analysis_results_comp` (`target_company_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 4. 출처 정보 테이블
CREATE TABLE IF NOT EXISTS `source_details` (
  `id` VARCHAR(64) NOT NULL PRIMARY KEY,
  `company_id` VARCHAR(64) DEFAULT NULL,
  `company_name` VARCHAR(100) DEFAULT NULL,
  `document_title` VARCHAR(255) NOT NULL,
  `category` VARCHAR(50) NOT NULL, -- '정기보고서' | '수시공시' | '기사' | '시장정보'
  `reporting_period` VARCHAR(50) DEFAULT NULL,
  `accounting_standard` VARCHAR(50) DEFAULT NULL,
  `source_as_of` VARCHAR(50) DEFAULT NULL,
  `query_time` VARCHAR(50) DEFAULT NULL,
  `cited_facts` JSON DEFAULT NULL,
  `calculation_formula` TEXT DEFAULT NULL,
  `calculation_description` TEXT DEFAULT NULL,
  `original_url` TEXT DEFAULT NULL,
  `source_url` TEXT DEFAULT NULL,
  `document_date` VARCHAR(50) DEFAULT NULL,
  `quote_text` TEXT DEFAULT NULL,
  `is_mock` TINYINT(1) NOT NULL DEFAULT 0,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  INDEX `idx_source_details_comp` (`company_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 5. 분석 결과 - 출처 매핑 테이블
CREATE TABLE IF NOT EXISTS `analysis_result_sources` (
  `id` VARCHAR(64) NOT NULL PRIMARY KEY,
  `result_id` VARCHAR(64) NOT NULL,
  `source_id` VARCHAR(64) NOT NULL,
  `label` VARCHAR(255) NOT NULL,
  `url` TEXT DEFAULT NULL,
  `source_as_of` VARCHAR(50) DEFAULT NULL,
  INDEX `idx_ars_result` (`result_id`),
  INDEX `idx_ars_source` (`source_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 6. 테마 마스터 테이블
CREATE TABLE IF NOT EXISTS `themes` (
  `id` VARCHAR(64) NOT NULL PRIMARY KEY,
  `name` VARCHAR(100) NOT NULL,
  `headline` VARCHAR(255) NOT NULL,
  `subhead` TEXT DEFAULT NULL,
  `description` TEXT DEFAULT NULL,
  `why_relevant` TEXT DEFAULT NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 7. 기업 마스터 테이블
CREATE TABLE IF NOT EXISTS `companies` (
  `id` VARCHAR(64) NOT NULL PRIMARY KEY,
  `name` VARCHAR(100) NOT NULL,
  `ticker` VARCHAR(20) NOT NULL,
  `market` VARCHAR(20) NOT NULL DEFAULT 'KOSPI',
  `role_tag` VARCHAR(50) DEFAULT NULL,
  `description` TEXT DEFAULT NULL,
  `business_summary` TEXT DEFAULT NULL,
  `key_highlights` JSON DEFAULT NULL,
  `valuation` JSON DEFAULT NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  INDEX `idx_companies_ticker` (`ticker`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 8. 테마 - 기업 매핑 테이블
CREATE TABLE IF NOT EXISTS `theme_companies` (
  `id` VARCHAR(64) NOT NULL PRIMARY KEY,
  `theme_id` VARCHAR(64) NOT NULL,
  `company_id` VARCHAR(64) NOT NULL,
  `role_tag` VARCHAR(50) NOT NULL,
  `what_business` TEXT DEFAULT NULL,
  `theme_connection` TEXT DEFAULT NULL,
  `evidence_count` INT NOT NULL DEFAULT 0,
  `is_featured` TINYINT(1) NOT NULL DEFAULT 0,
  INDEX `idx_tc_theme` (`theme_id`),
  INDEX `idx_tc_company` (`company_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 9. 재무 지표 팩트 테이블
CREATE TABLE IF NOT EXISTS `financial_facts` (
  `id` VARCHAR(64) NOT NULL PRIMARY KEY,
  `company_id` VARCHAR(64) NOT NULL,
  `company_name` VARCHAR(100) NOT NULL,
  `metric` VARCHAR(50) NOT NULL,
  `value` VARCHAR(100) NOT NULL,
  `formatted_value` VARCHAR(100) DEFAULT NULL,
  `unit` VARCHAR(50) NOT NULL,
  `period` VARCHAR(50) NOT NULL,
  `period_type` VARCHAR(20) DEFAULT 'annual',
  `basis` VARCHAR(20) DEFAULT 'CFS',
  `kind` VARCHAR(20) NOT NULL DEFAULT 'actual',
  `source_id` VARCHAR(64) DEFAULT NULL,
  `source_as_of` VARCHAR(50) DEFAULT NULL,
  `fetched_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  INDEX `idx_facts_company` (`company_id`),
  INDEX `idx_facts_metric` (`metric`),
  INDEX `idx_facts_period` (`period`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 10. 뉴스 기사 테이블
CREATE TABLE IF NOT EXISTS `news_articles` (
  `id` VARCHAR(64) NOT NULL PRIMARY KEY,
  `title` VARCHAR(255) NOT NULL,
  `snippet` TEXT NOT NULL,
  `article_url` TEXT DEFAULT NULL,
  `source` VARCHAR(100) NOT NULL,
  `scope` VARCHAR(50) DEFAULT 'title_snippet',
  `impact_summary` TEXT DEFAULT NULL,
  `published_at` VARCHAR(50) DEFAULT NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 11. 뉴스 - 기업 연결 테이블
CREATE TABLE IF NOT EXISTS `company_news` (
  `id` VARCHAR(64) NOT NULL PRIMARY KEY,
  `company_id` VARCHAR(64) NOT NULL,
  `news_id` VARCHAR(64) NOT NULL,
  INDEX `idx_cn_comp` (`company_id`),
  INDEX `idx_cn_news` (`news_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
