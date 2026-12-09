import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
const source=await readFile(new URL("../cloudflare/mofid-broker-market-feed/index.js",import.meta.url),"utf8");
const worker=await import("data:text/javascript;base64,"+Buffer.from(source).toString("base64"));
const sampleRows=[{isin:"ISIN1",captured_at_ms:1000},{isin:"ISIN1",captured_at_ms:2000},{isin:"ISIN2",captured_at_ms:3000}];
function mockEnv(){const calls=[];return {calls,DB:{prepare(sql){return {bind(...args){calls.push({sql,args});return {all:async()=>({results:sampleRows})}}}}}}}
{
 const env=mockEnv();
 const r=await worker.default.fetch(new Request("https://worker.test/opportunity-history?hours=6&symbols=200&samples=40"),env);
 const b=await r.json();
 assert.equal(r.status,200);assert.equal(b.purpose,"PUBLIC_PRICE_HISTORY_FOR_OPPORTUNITY_WATCH_ONLY");
 assert.equal(b.execution_authorized,false);assert.equal(b.live_orders_enabled,false);
 assert.equal(b.row_count,3);assert.equal(b.symbol_count,2);assert.equal(b.hours,6);
 assert.equal(b.symbol_limit,200);assert.equal(b.samples_per_symbol,40);assert.equal(env.calls.length,1);
 assert.match(env.calls[0].sql,/ROW_NUMBER\(\) OVER/);
 assert.deepEqual(env.calls[0].args.slice(1),[200,env.calls[0].args[0],40]);
 assert.ok(Date.now()-env.calls[0].args[0]<=6*60*60*1000+1000);
}
{
 const env=mockEnv();
 const r=await worker.default.fetch(new Request("https://worker.test/opportunity-history?hours=99&symbols=9999&samples=1"),env);
 const b=await r.json();
 assert.equal(b.hours,6);assert.equal(b.symbol_limit,300);assert.equal(b.samples_per_symbol,6);
 assert.deepEqual(env.calls[0].args.slice(1),[300,env.calls[0].args[0],6]);
}
{
 const env=mockEnv();
 const r=await worker.default.fetch(new Request("https://worker.test/opportunity-history",{method:"POST"}),env);
 assert.equal(r.status,405);assert.equal(env.calls.length,0);
}
console.log("BROKER_MARKET_FEED_WORKER_TESTS_OK");

const supervisorWorkflow = "Mehran0960/mofid-ai-trader/.github/workflows/mofid-session-supervisor.yml@refs/heads/main";
assert.ok(source.includes(supervisorWorkflow), "session supervisor workflow must be explicitly OIDC-allowlisted");
