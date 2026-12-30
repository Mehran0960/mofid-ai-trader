import assert from "node:assert/strict";
import worker from "../cloudflare/mofid-cross-asset-watch/index.js";

const values = new Map();
const env = {
  SHARED_MACRO_STATE: {
    async get(key) { return values.get(key) ?? null; },
    async put(key, value) { values.set(key, value); }
  }
};

const originalFetch = globalThis.fetch;
globalThis.fetch = async () => new Response("upstream unavailable", {status:503});

try {
  const base = Math.floor(Date.now() / 300000) * 300000;
  const scheduledAt = new Date(base).getUTCMinutes() % 15 === 0
    ? base + 300000
    : base;
  const response = await worker.fetch(new Request(
    "https://internal-only/internal-schedule",
    {
      method: "POST",
      headers: {"x-scheduled-time": String(scheduledAt)}
    }
  ), env);
  const result = await response.json();

  assert.equal(response.status, 200);
  assert.equal(result.accepted, true);
  assert.equal(result.mode, "FAST_NEWS");
  assert.equal(result.live_orders_enabled, false);

  const raw = values.get("macro-intelligence/fast-news");
  assert.ok(raw);
  const stored = JSON.parse(raw);
  assert.equal(stored.captured_at_ms, scheduledAt);
  assert.equal(stored.attempted_source_count > 0, true);

  const publicMethodRejected = await worker.fetch(
    new Request("https://internal-only/internal-schedule", {method:"GET"}),
    env
  );
  assert.equal(publicMethodRejected.status, 404);

  console.log("MOFID_SHARED_MACRO_INTERNAL_SCHEDULE_TESTS_OK");
} finally {
  globalThis.fetch = originalFetch;
}
