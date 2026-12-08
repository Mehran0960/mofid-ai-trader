-- Read-only Fundai market monitoring for listed Iranian funds.
-- No broker credentials, account state, or order submission are handled here.

CREATE TABLE IF NOT EXISTS fundai_api_control (
  id INTEGER PRIMARY KEY CHECK(id=1),
  last_started_at_ms INTEGER NOT NULL DEFAULT 0,
  last_me_at_ms INTEGER NOT NULL DEFAULT 0,
  credits_remaining REAL,
  sandbox INTEGER NOT NULL DEFAULT 0,
  bootstrap_date TEXT,
  bootstrap_status TEXT,
  last_cleanup_at_ms INTEGER NOT NULL DEFAULT 0,
  updated_at_ms INTEGER NOT NULL DEFAULT 0
);

INSERT OR IGNORE INTO fundai_api_control
  (id,last_started_at_ms,last_me_at_ms,sandbox,last_cleanup_at_ms,updated_at_ms)
VALUES (1,0,0,0,0,0);

CREATE TABLE IF NOT EXISTS fundai_candidates (
  slug TEXT PRIMARY KEY,
  symbol TEXT NOT NULL,
  name TEXT NOT NULL,
  board TEXT,
  asset_class TEXT NOT NULL,
  raw_json TEXT NOT NULL,
  captured_at_ms INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_fundai_candidates_symbol
  ON fundai_candidates(symbol);

CREATE TABLE IF NOT EXISTS fundai_watchlist (
  slug TEXT PRIMARY KEY,
  symbol TEXT NOT NULL,
  name TEXT NOT NULL,
  asset_class TEXT NOT NULL,
  value_rial REAL,
  selection_rank INTEGER NOT NULL,
  selected_at_ms INTEGER NOT NULL,
  active INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_fundai_watchlist_active
  ON fundai_watchlist(active,selection_rank);

CREATE TABLE IF NOT EXISTS fundai_prices_history (
  slug TEXT NOT NULL,
  bar_key TEXT NOT NULL,
  captured_at_ms INTEGER NOT NULL,
  raw_json TEXT NOT NULL,
  PRIMARY KEY(slug,bar_key)
);
CREATE INDEX IF NOT EXISTS idx_fundai_prices_history_capture
  ON fundai_prices_history(captured_at_ms);

CREATE TABLE IF NOT EXISTS fundai_live_events (
  event_id TEXT PRIMARY KEY,
  event_type TEXT NOT NULL,
  slug TEXT NOT NULL,
  symbol TEXT,
  source_at_ms INTEGER NOT NULL,
  captured_at_ms INTEGER NOT NULL,
  is_stale INTEGER NOT NULL DEFAULT 0,
  last_price_rial REAL,
  close_price_rial REAL,
  last_change_pct REAL,
  close_change_pct REAL,
  value_rial REAL,
  volume REAL,
  trades INTEGER,
  individual_net_flow_rial REAL,
  raw_json TEXT NOT NULL,
  UNIQUE(event_type,slug,source_at_ms)
);
CREATE INDEX IF NOT EXISTS idx_fundai_live_type_time
  ON fundai_live_events(event_type,source_at_ms DESC);
CREATE INDEX IF NOT EXISTS idx_fundai_live_symbol_time
  ON fundai_live_events(slug,source_at_ms DESC);

CREATE TABLE IF NOT EXISTS fundai_monitor_runs (
  run_id TEXT PRIMARY KEY,
  started_at_ms INTEGER NOT NULL,
  completed_at_ms INTEGER,
  tehran_date TEXT NOT NULL,
  tehran_time TEXT NOT NULL,
  status TEXT NOT NULL,
  result_code TEXT NOT NULL,
  credits_remaining REAL,
  candidates_count INTEGER NOT NULL DEFAULT 0,
  watchlist_count INTEGER NOT NULL DEFAULT 0,
  quote_events INTEGER NOT NULL DEFAULT 0,
  depth_events INTEGER NOT NULL DEFAULT 0,
  flow_events INTEGER NOT NULL DEFAULT 0,
  duration_ms INTEGER
);
CREATE INDEX IF NOT EXISTS idx_fundai_runs_start
  ON fundai_monitor_runs(started_at_ms DESC);
