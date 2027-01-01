import test from "node:test";
import assert from "node:assert/strict";
import {
  ORDER_STATUSES,
  LIVE_EXECUTION_STATUSES,
  TERMINAL_STATUSES,
  transitionAllowed,
  canonicalJson,
  validateProfileDraft,
  validateOrderIntent,
} from "../mofid/order_ledger_rules.mjs";

test("status model distinguishes live execution and terminal states", () => {
  assert.ok(ORDER_STATUSES.includes("UNKNOWN"));
  assert.ok(LIVE_EXECUTION_STATUSES.has("UNKNOWN"));
  assert.ok(TERMINAL_STATUSES.has("FILLED"));
  assert.ok(TERMINAL_STATUSES.has("CANCELLED"));
  assert.equal(transitionAllowed("PREPARED_NOT_SUBMITTED", "EXPIRED"), true);
  assert.equal(transitionAllowed("PREPARED_NOT_SUBMITTED", "SUBMITTING"), true);
  assert.equal(transitionAllowed("FILLED", "OPEN"), false);
  assert.equal(transitionAllowed("CANCELLED", "SUBMITTING"), false);
});

test("canonical JSON is deterministic regardless of object key order", () => {
  assert.equal(canonicalJson({ b: 2, a: 1 }), canonicalJson({ a: 1, b: 2 }));
  assert.equal(canonicalJson({ a: [1, { z: true, x: "y" }] }), '{"a":[1,{"x":"y","z":true}]}');
});

test("filter profile draft requires a safe, versioned object", () => {
  const valid = { profile_id: "main_filters", name: "Primary filters", version: 1, config: { min_turnover: 1000 } };
  assert.equal(validateProfileDraft(valid), null);
  assert.equal(validateProfileDraft({ ...valid, config: { api_token: "do-not-store" } }), "PROFILE_MUST_NOT_CONTAIN_CREDENTIALS");
  assert.notEqual(validateProfileDraft({ ...valid, version: 0 }), null);
  assert.notEqual(validateProfileDraft({ ...valid, config: [] }), null);
});

test("intent validation requires pre-trade approval evidence and a live expiry", () => {
  const now = Date.parse("2027-01-01T10:00:00.000Z");
  const intent = {
    intent_id: "intent_0001",
    idempotency_key: "mofid:unique-intent-0001",
    profile_id: "main_filters",
    profile_version: 1,
    symbol: "AYAR",
    isin: "IRO1AYAR0001",
    side: "BUY",
    channel: "online",
    limit_price: 123450,
    quantity: 10,
    strategy: "intraday",
    evidence_sha256: "a".repeat(64),
    pretrade_status: "PREPARED_NOT_SUBMITTED",
    created_at: "2027-01-01T09:59:00.000Z",
    expires_at: "2027-01-01T10:05:00.000Z",
  };
  assert.equal(validateOrderIntent(intent, now), null);
  assert.equal(validateOrderIntent({ ...intent, pretrade_status: "BLOCKED" }, now), "PRETRADE_GATE_NOT_PASSED");
  assert.equal(validateOrderIntent({ ...intent, expires_at: "2027-01-01T09:00:00.000Z" }, now), "INTENT_EXPIRED_OR_INVALID");
  assert.equal(validateOrderIntent({ ...intent, evidence_sha256: "bad" }, now), "EVIDENCE_HASH_REQUIRED");
});
