import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import {collectBybitPublicDerivativesBenchmark} from "../cloudflare/mofid-cross-asset-watch/bybit-public-derivatives.mjs";

const now=Date.parse("2026-12-11T14:00:00.000Z");
const hosts=["https://api.bybit.eu","https://api.bybit.com"];
function response(payload,status=200){return {ok:status>=200&&status<300,status,json:async()=>payload};}
function fixture({staleTicker=false,staleTrades=false,failHost=null,failOi=false}={}){
 return async url=>{
  const parsed=new URL(url);
  if(failHost===parsed.host)return response({retCode:10000,retMsg:"blocked"},403);
  const symbol=parsed.searchParams.get("symbol");
  const time=staleTicker?now-60*60_000:now-30_000;
  if(parsed.pathname==="/v5/market/tickers"){
   const list=["BTCUSDT","ETHUSDT","SOLUSDT","ADAUSDT"].map(tickerSymbol=>({
    symbol:tickerSymbol,lastPrice:"100.1",indexPrice:"100",markPrice:"100.2",
    openInterest:"1000",openInterestValue:"100000",
    fundingRate:"0.0001",nextFundingTime:String(now+8*60*60_000)
   }));
   return response({retCode:0,retMsg:"OK",time,result:{category:"linear",list}});
  }
  if(parsed.pathname==="/v5/market/open-interest"){
   if(failOi)return response({retCode:10001,retMsg:"bad symbol"},200);
   return response({retCode:0,retMsg:"OK",time:now-10_000,result:{list:[
    {symbol,openInterest:"1000",timestamp:String(now-2*60*60_000)},
    {symbol,openInterest:"1020",timestamp:String(now-60*60_000)}
   ]}});
  }
  if(parsed.pathname==="/v5/market/recent-trade"){
   const time=staleTrades?now-60*60_000:now-10_000;
   const list=Array.from({length:12},(_,i)=>({
    symbol,side:i<6?"Buy":"Sell",price:"100",
    size:"1",time:String(time+i),execId:String(i),isBlockTrade:false
   }));
   return response({retCode:0,retMsg:"OK",time:now,result:{category:"linear",list}});
  }
  throw new Error("UNEXPECTED_URL");
 };
}

{
 const calls=[];
 const fixtureFetch=fixture();
 const result=await collectBybitPublicDerivativesBenchmark({
  nowMs:now,
  fetchImpl:async url=>{calls.push(String(url));return fixtureFetch(url);},
  symbols:["BTCUSDT","ETHUSDT","SOLUSDT","ADAUSDT"],hosts
 });
 assert.equal(result.provider,"Bybit V5 public linear market data");
 assert.equal(result.status,"READY");
 assert.equal(result.ready_symbol_count,4);
 assert.equal(result.markets.length,4);
 for(const row of result.markets){
  assert.equal(row.status,"READY");
  assert.equal(row.funding_rate,0.0001);
  assert.equal(row.mark_index_basis_bps,20);
  assert.equal(row.open_interest_value_1h_change_pct,2);
  assert.equal(row.taker_buy_sell_ratio,1);
  assert.equal(row.recent_trade_count,12);
 }
 assert.equal(calls.length,9);
 assert.equal(calls.filter(url=>new URL(url).pathname==="/v5/market/tickers").length,1);
 assert.equal(result.affects_trade_direction,false);
 assert.equal(result.order_authorized,false);
 assert.equal(result.live_trading_enabled,false);
}
{
 const result=await collectBybitPublicDerivativesBenchmark({
  nowMs:now,fetchImpl:fixture({failHost:"api.bybit.eu"}),symbols:["BTCUSDT"],hosts
 });
 assert.equal(result.status,"READY");
}
{
 const result=await collectBybitPublicDerivativesBenchmark({
  nowMs:now,fetchImpl:fixture({staleTicker:true}),symbols:["BTCUSDT"],hosts
 });
 assert.equal(result.status,"UNAVAILABLE");
 assert.equal(result.markets[0].checks.ticker,false);
 assert.equal(result.markets[0].funding_rate,null);
}
{
 const result=await collectBybitPublicDerivativesBenchmark({
  nowMs:now,fetchImpl:fixture({staleTrades:true}),symbols:["BTCUSDT"],hosts
 });
 assert.equal(result.status,"UNAVAILABLE");
 assert.equal(result.markets[0].checks.takerTrades,false);
 assert.equal(result.markets[0].taker_buy_sell_ratio,null);
}
{
 const result=await collectBybitPublicDerivativesBenchmark({
  nowMs:now,fetchImpl:fixture({failOi:true}),symbols:["BTCUSDT"],hosts
 });
 assert.equal(result.status,"UNAVAILABLE");
 assert.equal(result.markets[0].checks.openInterestHistory,false);
}
await assert.rejects(collectBybitPublicDerivativesBenchmark({
 nowMs:now,fetchImpl:fixture(),symbols:["BTC/USDT"],hosts
}),/BYBIT_BENCHMARK_SYMBOL_INVALID/);


{
  const worker=await readFile(new URL("../cloudflare/mofid-cross-asset-watch/index.js",import.meta.url),"utf8");
  assert.ok(worker.includes('import {collectBybitPublicDerivativesBenchmark} from "./bybit-public-derivatives.mjs";'));
  assert.ok(worker.includes("collectBybitPublicDerivativesBenchmark({nowMs:ts})"));
  assert.equal(worker.includes("collectBinancePublicDerivativesBenchmark"),false);
}

console.log("Bybit public derivatives tests: 7 groups passed, batch ticker budget verified");
