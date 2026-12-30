import assert from "node:assert/strict";
import worker from "../cloudflare/mofid-market-monitor/index.js";

const payload = {
  schema_version: 1,
  service: "mofid-cross-asset-watch",
  purpose: "SHARED_CROSS_ASSET_RESEARCH_CONTEXT_ONLY",
  as_of: "2026-12-30T08:00:00+03:30",
  as_of_ms: 1798605000000,
  decision_authority: {
    buy_sell_instruction: null,
    probability: null,
    order_authorized: false,
    live_orders_enabled: false
  }
};

let upstreamRequest = null;
const env = {
  SHARED_MACRO: {
    async fetch(request) {
      upstreamRequest = request;
      return new Response(JSON.stringify(payload), {
        status: 200,
        headers: {"content-type": "application/json"}
      });
    }
  }
};

const response = await worker.fetch(
  new Request("https://monitor.test/shared-trading-context", {method: "GET"}),
  env
);
assert.equal(response.status, 200);
assert.equal(upstreamRequest.method, "GET");
assert.equal(upstreamRequest.url, "https://shared-internal/trading-context");
assert.deepEqual(await response.json(), payload);

const methodRejected = await worker.fetch(
  new Request("https://monitor.test/shared-trading-context", {method: "POST"}),
  env
);
assert.equal(methodRejected.status, 405);

const missingBinding = await worker.fetch(
  new Request("https://monitor.test/shared-trading-context"),
  {}
);
assert.equal(missingBinding.status, 503);

const invalidPayload = await worker.fetch(
  new Request("https://monitor.test/shared-trading-context"),
  {
    SHARED_MACRO: {
      async fetch() {
        return new Response(JSON.stringify({
          ...payload,
          decision_authority: {...payload.decision_authority, live_orders_enabled: true}
        }), {status: 200});
      }
    }
  }
);
assert.equal(invalidPayload.status, 502);

console.log("MOFID_SHARED_MACRO_READONLY_PROXY_TESTS_OK");
