-- Add durable feed provenance and per-source freshness to the shared macro intelligence hub.
ALTER TABLE global_macro_news ADD COLUMN source_tier TEXT NOT NULL DEFAULT 'AGGREGATED';
ALTER TABLE global_macro_news ADD COLUMN category TEXT NOT NULL DEFAULT 'OTHER';

UPDATE global_macro_news
SET source_tier='PRIMARY'
WHERE feed_id IN (
  'fed_monetary','bls_economic_data','eia_press','eia_today',
  'ecb_press','ecb_stats','bis_press','bis_data_releases','boj_news'
);

UPDATE global_macro_news SET category='MONETARY_POLICY'
WHERE feed_id IN ('fed_monetary','ecb_press','boj_news');
UPDATE global_macro_news SET category='INFLATION'
WHERE feed_id IN ('ecb_stats');
UPDATE global_macro_news SET category='GROWTH'
WHERE feed_id IN ('bls_economic_data');
UPDATE global_macro_news SET category='ENERGY'
WHERE feed_id IN ('eia_press','eia_today');
UPDATE global_macro_news SET category='FINANCIAL_STABILITY'
WHERE feed_id IN ('bis_press','bis_data_releases','financial_stability');
UPDATE global_macro_news SET category='COMMODITIES'
WHERE feed_id IN ('commodities');
UPDATE global_macro_news SET category='GEOPOLITICS'
WHERE feed_id IN ('geopolitics');
UPDATE global_macro_news SET category='CRYPTO'
WHERE feed_id IN ('crypto_markets');

CREATE INDEX IF NOT EXISTS idx_global_macro_news_primary_time
ON global_macro_news(source_tier, published_at_ms DESC, captured_at_ms DESC);

CREATE TABLE IF NOT EXISTS global_macro_source_status (
  source_id TEXT PRIMARY KEY,
  source_url TEXT NOT NULL,
  source_name TEXT NOT NULL,
  tier TEXT NOT NULL CHECK (tier IN ('PRIMARY','AGGREGATED')),
  category TEXT NOT NULL DEFAULT 'OTHER',
  last_attempt_ms INTEGER NOT NULL,
  last_success_ms INTEGER,
  last_item_count INTEGER NOT NULL DEFAULT 0,
  last_accepted_count INTEGER NOT NULL DEFAULT 0,
  error_code TEXT,
  updated_at_ms INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_global_macro_source_status_freshness
ON global_macro_source_status(tier, last_success_ms DESC);
