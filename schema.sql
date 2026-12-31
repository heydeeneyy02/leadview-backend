-- Lead Finder MySQL Schema (6 Tables)
CREATE DATABASE IF NOT EXISTS lead_finder
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

USE lead_finder;

-- 1. Application Settings (singleton row id = 1)
CREATE TABLE IF NOT EXISTS app_settings (
  id INT NOT NULL PRIMARY KEY AUTO_INCREMENT,
  scoring_mode ENUM('web_designer', 'agency_seo') NOT NULL DEFAULT 'web_designer',
  monthly_credits INT NOT NULL DEFAULT 500,
  credits_left INT NOT NULL DEFAULT 500,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 2. Search Runs History
CREATE TABLE IF NOT EXISTS search_runs (
  id INT NOT NULL PRIMARY KEY AUTO_INCREMENT,
  business_type VARCHAR(80) NOT NULL DEFAULT 'All',
  cities_json JSON NOT NULL,
  min_reviews INT NOT NULL DEFAULT 0,
  max_reviews INT NOT NULL DEFAULT 300,
  min_rating FLOAT NOT NULL DEFAULT 0.0,
  website_filter ENUM('all', 'no_website', 'has_website') NOT NULL DEFAULT 'all',
  checked_count INT NOT NULL DEFAULT 0,
  matched_count INT NOT NULL DEFAULT 0,
  new_count INT NOT NULL DEFAULT 0,
  emails_found_count INT NOT NULL DEFAULT 0,
  status VARCHAR(30) NOT NULL DEFAULT 'completed',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 3. Leads
CREATE TABLE IF NOT EXISTS leads (
  id INT NOT NULL PRIMARY KEY AUTO_INCREMENT,
  google_place_id VARCHAR(128) NOT NULL UNIQUE,
  company VARCHAR(200) NOT NULL,
  category VARCHAR(80) NOT NULL,
  city VARCHAR(80) NOT NULL,
  area VARCHAR(120) NOT NULL DEFAULT '',
  owner VARCHAR(120) NULL,
  phone VARCHAR(40) NULL,
  email VARCHAR(160) NULL,
  email_source ENUM('website', 'enrichment_api', 'manual', 'not_found') NOT NULL DEFAULT 'not_found',
  reviews INT NOT NULL DEFAULT 0,
  rating FLOAT NOT NULL DEFAULT 0.0,
  is_24x7 BOOLEAN NOT NULL DEFAULT FALSE,
  website VARCHAR(255) NULL,
  status ENUM('New Lead', 'Contacted', 'Follow Up') NOT NULL DEFAULT 'New Lead',
  notes TEXT NULL,
  score INT NOT NULL DEFAULT 0,
  last_search_run_id INT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  CONSTRAINT fk_leads_last_search_run
    FOREIGN KEY (last_search_run_id) REFERENCES search_runs(id)
    ON DELETE SET NULL,
  INDEX idx_leads_category (category),
  INDEX idx_leads_city (city),
  INDEX idx_leads_status (status),
  INDEX idx_leads_score (score)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 4. Saved Lists
CREATE TABLE IF NOT EXISTS saved_lists (
  id INT NOT NULL PRIMARY KEY AUTO_INCREMENT,
  name VARCHAR(120) NOT NULL,
  description VARCHAR(255) NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 5. Saved List Items (Many-to-Many Join Table)
CREATE TABLE IF NOT EXISTS saved_list_items (
  list_id INT NOT NULL,
  lead_id INT NOT NULL,
  PRIMARY KEY (list_id, lead_id),
  CONSTRAINT fk_list_items_list
    FOREIGN KEY (list_id) REFERENCES saved_lists(id)
    ON DELETE CASCADE,
  CONSTRAINT fk_list_items_lead
    FOREIGN KEY (lead_id) REFERENCES leads(id)
    ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 6. CSV Exports Log
CREATE TABLE IF NOT EXISTS csv_exports (
  id INT NOT NULL PRIMARY KEY AUTO_INCREMENT,
  filename VARCHAR(200) NOT NULL,
  scope_label VARCHAR(160) NOT NULL,
  row_count INT NOT NULL DEFAULT 0,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Default Settings Seed Row
INSERT INTO app_settings (id, scoring_mode, monthly_credits, credits_left)
VALUES (1, 'web_designer', 500, 500)
ON DUPLICATE KEY UPDATE id = id;
