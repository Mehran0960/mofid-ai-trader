-- Safe-only schema proposal for private D1 storage.
-- This migration creates research/simulation records only. It does NOT create
-- an order-submission queue, broker endpoint, or worker binding.
-- Apply only after manual review of the target database.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS offline_order_intents (
    intent_id TEXT PRIMARY KEY,
    idempotency_key TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    symbol TEXT NOT NULL,
    symbol_isin TEXT NOT NULL,
    side TEXT NOT NULL CHECK (side IN ('BUY', 'SELL')),
    limit_price INTEGER NOT NULL CHECK (limit_price > 0),
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    quote_observed_at TEXT NOT NULL,
    rationale_code TEXT NOT NULL,
    status TEXT NOT NULL CHECK (
        status IN ('CREATED', 'VALIDATED', 'REJECTED', 'EXPIRED', 'SIMULATED')
    ),
    decision_code TEXT,
    simulated_notional INTEGER,
    CHECK (expires_at > created_at)
);

CREATE INDEX IF NOT EXISTS idx_offline_intents_status_expiry
    ON offline_order_intents(status, expires_at);

CREATE TABLE IF NOT EXISTS offline_intent_audit (
    event_id TEXT PRIMARY KEY,
    intent_id TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    event_type TEXT NOT NULL CHECK (
        event_type IN (
            'INTENT_CREATED',
            'RISK_VALIDATED',
            'RISK_REJECTED',
            'SIMULATION_COMPLETED',
            'INTENT_EXPIRED'
        )
    ),
    decision_code TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    FOREIGN KEY (intent_id) REFERENCES offline_order_intents(intent_id)
);

CREATE INDEX IF NOT EXISTS idx_offline_intent_audit_intent_time
    ON offline_intent_audit(intent_id, occurred_at);
