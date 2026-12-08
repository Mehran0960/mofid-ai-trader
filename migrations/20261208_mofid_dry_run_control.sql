-- Mofid dry-run control schema
-- Applied to Cloudflare D1 database mofid-dry-run-control (EU jurisdiction).
-- This schema is deliberately incapable of authorizing a live broker order.
-- No credentials, account identifiers, raw broker responses, or session data belong here.

CREATE TABLE IF NOT EXISTS dry_run_intents (
  intent_id TEXT PRIMARY KEY,
  idempotency_key TEXT NOT NULL UNIQUE,
  instrument_code TEXT NOT NULL,
  isin TEXT NOT NULL,
  side TEXT NOT NULL CHECK (side IN ('BUY', 'SELL')),
  limit_price INTEGER NOT NULL CHECK (limit_price > 0),
  quantity INTEGER NOT NULL CHECK (quantity > 0),
  source_at_ms INTEGER NOT NULL,
  created_at_ms INTEGER NOT NULL,
  expires_at_ms INTEGER NOT NULL,
  decision TEXT NOT NULL CHECK (decision IN ('SIMULATED', 'BLOCKED')),
  reason_code TEXT NOT NULL,
  mode TEXT NOT NULL DEFAULT 'DRY_RUN' CHECK (mode = 'DRY_RUN'),
  live_execution_allowed INTEGER NOT NULL DEFAULT 0 CHECK (live_execution_allowed = 0)
);

CREATE INDEX IF NOT EXISTS idx_dry_run_intents_created
  ON dry_run_intents(created_at_ms DESC);

CREATE INDEX IF NOT EXISTS idx_dry_run_intents_decision
  ON dry_run_intents(decision, created_at_ms DESC);

CREATE TABLE IF NOT EXISTS dry_run_events (
  event_id TEXT PRIMARY KEY,
  intent_id TEXT NOT NULL,
  event_type TEXT NOT NULL
    CHECK (event_type IN ('CREATED', 'VALIDATED', 'SIMULATED', 'BLOCKED', 'EXPIRED', 'ERROR')),
  event_at_ms INTEGER NOT NULL,
  details_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(details_json)),
  FOREIGN KEY (intent_id) REFERENCES dry_run_intents(intent_id)
);

CREATE INDEX IF NOT EXISTS idx_dry_run_events_intent_time
  ON dry_run_events(intent_id, event_at_ms);

-- Non-sensitive audit only. No account data, cookies, credentials, or orders.
CREATE TABLE IF NOT EXISTS readonly_session_runs (
  run_key TEXT PRIMARY KEY,
  attempted_at_ms INTEGER NOT NULL,
  completed_at_ms INTEGER,
  status TEXT NOT NULL CHECK (status IN ('RUNNING', 'COMPLETED', 'FAILED')),
  result_code TEXT NOT NULL,
  login_title TEXT,
  final_host TEXT,
  browser_duration_ms INTEGER,
  challenge_detected INTEGER NOT NULL DEFAULT 0 CHECK (challenge_detected IN (0,1)),
  account_data_read INTEGER NOT NULL DEFAULT 0 CHECK (account_data_read = 0)
);
