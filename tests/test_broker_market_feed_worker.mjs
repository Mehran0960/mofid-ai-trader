import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
const source=await readFile(new URL("../cloudflare/mofid-broker-market-feed/index.js",import.meta.url),"utf8");
const worker=await import("data:text/javascript;base64,"+Buffer.from(source).toString("base64"));

{
 const calls=[];
 const env={DB:{prepare(sql){calls.push(sql);return {
  first:async()=>({rows:500,latest_ms:1800000000000,instruments:500})
 }}}};
 const response=await worker.default.fetch(new Request("https://worker.test/health"),env);
 const body=await response.json();
 assert.equal(response.status,200);
 assert.equal(body.service,"mofid-broker-market-feed");
 assert.equal(body.mode,"public-market-data-only");
 assert.equal(body.live_orders_enabled,false);
 assert.equal(body.rows,500);
 assert.equal(body.instruments,500);
 assert.equal(body.latest_snapshot_ms,1800000000000);
 assert.equal(calls.length,1);
 assert.match(calls[0],/WHERE snapshot_slot_ms = \(SELECT MAX\(snapshot_slot_ms\) FROM broker_market_snapshots\)/);
}

const sampleRows=[
 {isin:"ISIN1",market_class:"equity",trade_date:20261230,captured_at_ms:1000},
 {isin:"ISIN1",market_class:"equity",trade_date:20261230,captured_at_ms:2000},
 {isin:"ISIN2",market_class:"gold_silver",trade_date:20261229,captured_at_ms:3000}
];
function mockEnv(){const calls=[];return {calls,DB:{prepare(sql){return {
 first:async()=>{calls.push({sql,args:[]});return {trade_date:20261230}},
 bind(...args){calls.push({sql,args});return {all:async()=>({results:sampleRows})}}
}}}}}
{
 const env=mockEnv();
 const r=await worker.default.fetch(new Request("https://worker.test/opportunity-history?session=latest&symbols=200&samples=40"),env);
 const b=await r.json();
 assert.equal(r.status,200);assert.equal(b.purpose,"PUBLIC_PRICE_HISTORY_FOR_OPPORTUNITY_WATCH_ONLY");
 assert.equal(b.execution_authorized,false);assert.equal(b.live_orders_enabled,false);
 assert.equal(b.row_count,3);assert.equal(b.symbol_count,2);assert.equal(b.trade_date,20261230);
 assert.equal(b.reference_mode,"LATEST_TRADE_SESSION_PER_INSTRUMENT_UNTIL_ITS_NEXT_SESSION");
 assert.equal(b.symbol_limit,200);assert.equal(b.samples_per_symbol,40);assert.equal(env.calls.length,2);
 assert.match(env.calls[0].sql,/MAX\(trade_date\)/);
 assert.match(env.calls[1].sql,/ROW_NUMBER\(\) OVER/);
 assert.match(env.calls[1].sql,/PARTITION BY isin\s+ORDER BY trade_date DESC/);
 assert.match(env.calls[1].sql,/t\.trade_date=b\.trade_date/);
 assert.equal(env.calls[1].args[1],200);
 assert.equal(env.calls[1].args[2],40);
 assert.ok(Number.isInteger(env.calls[1].args[0]));
 assert.match(env.calls[1].sql,/PARTITION BY market_class/);
 assert.match(env.calls[1].sql,/'gold_silver' THEN 60/);
 assert.equal(b.selection_policy,"CLASS_STRATIFIED_ROTATING_TURNOVER");
 assert.equal(b.selected_class_symbol_counts.equity,1);
 assert.equal(b.selected_class_symbol_counts.gold_silver,1);
 assert.equal(b.selected_class_session_date_counts.equity,1);
 assert.equal(b.selected_class_session_date_counts.gold_silver,1);
}
{
 const env=mockEnv();
 const r=await worker.default.fetch(new Request("https://worker.test/opportunity-history?hours=9999&symbols=9999&samples=1"),env);
 const b=await r.json();
 assert.equal(b.trade_date,20261230);assert.equal(b.symbol_limit,300);assert.equal(b.samples_per_symbol,6);
 assert.equal(env.calls[1].args[1],300);assert.equal(env.calls[1].args[2],6);
 assert.ok(Number.isInteger(env.calls[1].args[1]));
 assert.equal(b.reference_mode,"LATEST_TRADE_SESSION_PER_INSTRUMENT_UNTIL_ITS_NEXT_SESSION");
 assert.equal(b.selection_policy,"CLASS_STRATIFIED_ROTATING_TURNOVER");
}
{
 const env=mockEnv();
 const r=await worker.default.fetch(new Request("https://worker.test/opportunity-history",{method:"POST"}),env);
 assert.equal(r.status,405);assert.equal(env.calls.length,0);
}
assert.match(source,/trade_date < \(SELECT COALESCE\(MAX\(newer\.trade_date\),0\) FROM broker_market_snapshots newer WHERE newer\.isin = broker_market_snapshots\.isin\)/);

{
 const originalFetch = globalThis.fetch;
 const requestedPaths = [];
 globalThis.fetch = async (input, init={}) => {
  const url = new URL(typeof input === "string" ? input : input.url);
  requestedPaths.push(url.pathname);
  if (url.pathname === "/gateway/epoch") {
   return new Response(JSON.stringify(1_800_000_000_000), {status:200,headers:{"content-type":"application/json"}});
  }
  if (url.pathname === "/gateway/marketEtf") {
   return new Response(JSON.stringify([
    {isin:"IRO1FOLD0001",type:"fixedincome",close:100,nav:101}
   ]), {status:200,headers:{"content-type":"application/json"}});
  }
  if (url.pathname === "/gateway/quotes/history") {
   return new Response(JSON.stringify({
    s:"ok",t:[1_800_000_000-86400],o:[99],h:[101],l:[98],c:[100],v:[1000],val:[100000]
   }), {status:200,headers:{"content-type":"application/json"}});
  }
  return new Response("not found",{status:404});
 };
 try {
  const report = await worker.probeBourseView();
  assert.equal(report.status,"READ_ONLY_DATA_AVAILABLE_UNQUALIFIED");
  assert.equal(report.endpoint_status.epoch,"OK");
  assert.equal(report.endpoint_status.marketEtf,"OK");
  assert.equal(report.etf_count,1);
  assert.equal(report.history_endpoint_status,"OK");
  assert.equal(report.history_count,1);
  assert.equal(report.history_time_encoding,"UNIX_EPOCH_SECONDS");
  assert.equal(report.freshness_verified,false);
  assert.equal(report.account_data_read,false);
  assert.equal(report.orders_submitted,false);
  assert.equal(report.funds_moved,false);
  assert.equal(report.live_orders_enabled,false);
  assert.ok(!JSON.stringify(report).includes("IRO1FOLD0001"));
  assert.deepEqual(requestedPaths,[
   "/gateway/epoch",
   "/gateway/marketEtf",
   "/gateway/quotes/history"
  ]);
 } finally {
  globalThis.fetch = originalFetch;
 }
}
{
 const env=mockEnv();
 const r=await worker.default.fetch(new Request("https://worker.test/bourseview-probe",{method:"POST"}),env);
 assert.equal(r.status,401);
 assert.equal(env.calls.length,0);
}
{
 const env=mockEnv();
 const r=await worker.default.fetch(new Request("https://worker.test/bourseview-probe",{method:"GET"}),env);
 assert.equal(r.status,405);
 assert.equal(env.calls.length,0);
}

{
 const calls=[];
 const rows=[
  {trade_date:20261229,isin:"IRO1FOLD0001",symbol:"فولاد",tsetmc_ins_code:null,market_class:"equity",last_price:100,close_price:99,traded_value_rial:1000,traded_shares:10,captured_at_ms:1800000000000},
  {trade_date:20261229,isin:"IRO1TEST0002",symbol:"نمونه",tsetmc_ins_code:"123456",market_class:"fixed_income",last_price:200,close_price:199,traded_value_rial:900,traded_shares:8,captured_at_ms:1800000000000}
 ];
 const env={DB:{prepare(sql){return {bind(...args){calls.push({sql,args});return {
  first:async()=>({trade_date:20261229}),
  all:async()=>({results:rows})
 }}}}}};
 const response=await worker.default.fetch(
  new Request("https://worker.test/session-universe?limit=1000"),env
 );
 const body=await response.json();
 assert.equal(response.status,200);
 assert.equal(body.trade_date,20261229);
 assert.equal(body.purpose,"HISTORICAL_UNIVERSE_DISCOVERY_ONLY");
 assert.equal(body.rows.length,2);
 assert.equal(body.rows[0].tsetmc_ins_code,null);
 assert.equal(body.live_orders_enabled,false);
 assert.equal(calls.length,2);
 assert.match(calls[0].sql,/MAX\(trade_date\)/);
 assert.match(calls[1].sql,/GROUP BY isin/);
}

console.log("BROKER_MARKET_FEED_WORKER_TESTS_OK");

const supervisorWorkflow = "Mehran0960/mofid-ai-trader/.github/workflows/mofid-session-supervisor.yml@refs/heads/main";
assert.ok(source.includes(supervisorWorkflow), "session supervisor workflow must be explicitly OIDC-allowlisted");
