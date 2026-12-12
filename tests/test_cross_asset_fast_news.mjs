import assert from "node:assert/strict";
import worker from "../cloudflare/mofid-cross-asset-watch/index.js";
import { isFullMarketCollectionTick } from "../cloudflare/mofid-cross-asset-watch/schedule.mjs";

assert.equal(isFullMarketCollectionTick(Date.parse("2026-12-12T04:45:00Z")), true);
assert.equal(isFullMarketCollectionTick(Date.parse("2026-12-12T04:46:00Z")), false);
assert.equal(isFullMarketCollectionTick(Date.parse("2026-12-12T05:00:00Z")), true);

const scheduledAt = Date.parse("2026-12-12T04:41:00Z");
const originalFetch = globalThis.fetch;
const pubDate = new Date(scheduledAt - 30_000).toUTCString();
const rss = `<rss><channel><item><title>Federal Reserve signals a rate policy shift as inflation concerns return</title><link>https://www.federalreserve.gov/newsevents/test-fast-news.htm</link><pubDate>${pubDate}</pubDate><description>Macro policy update for markets.</description></item></channel></rss>`;

const store = new Map();
const requested = [];
const env = {
  SHARED_MACRO_STATE: {
    async get(key) { return store.get(key) ?? null; },
    async put(key, value, options) {
      store.set(key, value);
      assert.equal(options?.expirationTtl, 21600);
    }
  }
};

try {
  globalThis.fetch = async (url) => {
    requested.push(String(url));
    return new Response(rss, {
      status: 200,
      headers: { "content-type": "application/rss+xml; charset=utf-8" }
    });
  };

  const pending = [];
  await worker.scheduled(
    { cron: "* * * * *", scheduledTime: scheduledAt },
    env,
    { waitUntil(promise) { pending.push(promise); } }
  );
  assert.equal(pending.length, 1, "minute cron should enqueue exactly one fast-news task");
  await pending[0];

  assert.equal(requested.length, 11, "fast-news pass should use only the selected 11 RSS sources");
  assert.ok(requested.every(url => !url.includes("query1.finance.yahoo.com")));
  assert.ok(requested.every(url => !url.includes("gate.com")));

  const stored = JSON.parse(store.get("macro-intelligence/fast-news"));
  assert.equal(stored.status, "OK");
  assert.equal(stored.attempted_source_count, 11);
  assert.equal(stored.successful_source_count, 11);
  assert.ok(stored.items.some(row => row.url === "https://www.federalreserve.gov/newsevents/test-fast-news.htm"));

  const health = await worker.fetch(new Request("https://worker.example/health"), env);
  const healthJson = await health.json();
  assert.equal(healthJson.fastNewsStatus, "OK");
  assert.equal(healthJson.fastNewsSourceSuccesses, 11);

  const feed = await worker.fetch(new Request("https://worker.example/fast-news"), env);
  const feedJson = await feed.json();
  assert.equal(feedJson.status, "OK");
  assert.ok(feedJson.rows.some(row => row.title.includes("Federal Reserve")));
} finally {
  globalThis.fetch = originalFetch;
}
