CREATE TABLE IF NOT EXISTS global_macro_calendar (
  event_id TEXT PRIMARY KEY,
  source_id TEXT NOT NULL,
  source_url TEXT NOT NULL,
  event_name TEXT NOT NULL,
  event_category TEXT NOT NULL,
  country_code TEXT NOT NULL,
  scheduled_date TEXT NOT NULL,
  scheduled_at_ms INTEGER,
  time_zone TEXT NOT NULL,
  time_precision TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'SCHEDULED',
  captured_at_ms INTEGER NOT NULL,
  raw_text TEXT
);
CREATE INDEX IF NOT EXISTS idx_global_macro_calendar_date
  ON global_macro_calendar(scheduled_date, scheduled_at_ms);
CREATE TABLE IF NOT EXISTS global_calendar_sync_state (
  id INTEGER PRIMARY KEY CHECK(id=1),
  last_attempt_ms INTEGER NOT NULL DEFAULT 0,
  last_success_ms INTEGER,
  last_event_count INTEGER NOT NULL DEFAULT 0,
  error_code TEXT
);
INSERT OR IGNORE INTO global_calendar_sync_state(id) VALUES(1);
