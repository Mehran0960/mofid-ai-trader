import assert from "node:assert/strict";
import worker from "../cloudflare/mofid-market-monitor/index.js";

const calls = [];
const pending = [];
const env = {
  SHARED_MACRO: {
    async fetch(request) {
      calls.push(request);
      return new Response(JSON.stringify({accepted:true,mode:"FAST_NEWS"}), {status:200});
    }
  }
};
const scheduledAt = Date.UTC(2026, 11, 30, 18, 0, 0); // 21:30 Tehran: outside Iran equity hours
await worker.scheduled(
  {scheduledTime:scheduledAt,cron:"*/5 * * * *"},
  env,
  {waitUntil(promise) { pending.push(promise); }}
);
await Promise.all(pending);

assert.equal(calls.length, 1);
assert.equal(calls[0].method, "POST");
assert.equal(calls[0].url, "https://shared-internal/internal-schedule");
assert.equal(calls[0].headers.get("x-scheduled-time"), String(scheduledAt));
console.log("MOFID_MARKET_MONITOR_SHARED_MACRO_DISPATCH_TESTS_OK");
