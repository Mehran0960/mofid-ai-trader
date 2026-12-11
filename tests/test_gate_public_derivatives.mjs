import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import {collectGatePublicDerivativesBenchmark} from "../cloudflare/mofid-cross-asset-watch/gate-public-derivatives.mjs";

const now=Date.parse("2026-12-11T15:00:00.000Z");
const hosts=["https://api.gateio.ws","https://fx-api.gateio.ws"];
const symbols=["BTCUSDT","ETHUSDT","SOLUSDT","ADAUSDT"];
const contracts=symbols.map((symbol,i)=>({
  name:symbol.replace("USDT","_USDT"),
  status:"trading",
  mark_price:String(100+i),
  index_price:String(99.9+i),
  funding_rate:"0.0001",
  funding_next_apply:String(Math.floor((now+8*60*60_000)/1000)),
  position_size:"10000"
}));
function response(payload,status=200){
  return {ok:status>=200&&status<300,status,json:async()=>payload};
}
function fixture({failPrimary=false,failStats=false,staleStats=false,missingContract=false}={}){
  return async url=>{
    const parsed=new URL(url);
    if(failPrimary&&parsed.host==="api.gateio.ws"){
      return response({label:"SERVICE_UNAVAILABLE",message:"blocked"},503);
    }
    if(parsed.pathname==="/api/v4/futures/usdt/contracts"){
      return response(missingContract?contracts.slice(1):contracts);
    }
    if(parsed.pathname==="/api/v4/futures/usdt/contract_stats"){
      const contract=parsed.searchParams.get("contract");
      if(failStats&&contract==="ETH_USDT"){
        return response({label:"SERVICE_UNAVAILABLE",message:"stats blocked"},503);
      }
      const offset=staleStats?4*60*60_000:0;
      const latest=Math.floor((now-60*60_000-offset)/1000);
      const previous=latest-3600;
      return response([
        {time:previous,open_interest:"1000",open_interest_usd:100000,
          lsr_taker:1.1,long_taker_size:"110",short_taker_size:"100",mark_price:100},
        {time:latest,open_interest:"1020",open_interest_usd:102000,
          lsr_taker:1.25,long_taker_size:"125",short_taker_size:"100",mark_price:101}
      ]);
    }
    throw new Error("UNEXPECTED_URL");
  };
}

{
  const calls=[];
  const inner=fixture();
  const result=await collectGatePublicDerivativesBenchmark({
    nowMs:now,fetchImpl:async url=>{calls.push(String(url));return inner(url);},symbols,hosts
  });
  assert.equal(result.provider,"Gate.io API v4 public USDT perpetual futures");
  assert.equal(result.status,"READY");
  assert.equal(result.ready_symbol_count,4);
  assert.equal(result.markets.length,4);
  assert.equal(result.source_host,"api.gateio.ws");
  assert.equal(calls.length,5);
  assert.equal(calls.filter(url=>new URL(url).pathname.endsWith("/contracts")).length,1);
  for(const row of result.markets){
    assert.equal(row.status,"READY");
    assert.equal(row.funding_rate,0.0001);
    assert.ok(row.mark_price>0);
    assert.ok(row.index_price>0);
    assert.ok(row.next_funding_time_ms>now);
    assert.ok(row.mark_index_basis_bps>0);
    assert.equal(row.open_interest_value_1h_change_pct,2);
    assert.equal(row.taker_buy_sell_ratio,1.25);
    assert.equal(row.checks.ticker,true);
    assert.equal(row.checks.openInterestHistory,true);
    assert.equal(row.checks.takerTrades,true);
  }
  assert.equal(result.affects_trade_direction,false);
  assert.equal(result.order_authorized,false);
  assert.equal(result.live_trading_enabled,false);
}

{
  const result=await collectGatePublicDerivativesBenchmark({
    nowMs:now,fetchImpl:fixture({failPrimary:true}),symbols:["BTCUSDT"],hosts
  });
  assert.equal(result.status,"READY");
  assert.equal(result.source_host,"fx-api.gateio.ws");
}

{
  const result=await collectGatePublicDerivativesBenchmark({
    nowMs:now,fetchImpl:fixture({failStats:true}),symbols:["BTCUSDT","ETHUSDT"],hosts
  });
  assert.equal(result.status,"PARTIAL");
  assert.equal(result.ready_symbol_count,1);
  assert.equal(result.markets[1].checks.ticker,true);
  assert.equal(result.markets[1].checks.openInterestHistory,false);
  assert.equal(result.markets[1].checks.takerTrades,false);
  assert.equal(result.markets[1].funding_rate,0.0001);
}

{
  const result=await collectGatePublicDerivativesBenchmark({
    nowMs:now,fetchImpl:fixture({staleStats:true}),symbols:["BTCUSDT"],hosts
  });
  assert.equal(result.status,"UNAVAILABLE");
  assert.equal(result.markets[0].status,"PARTIAL");
  assert.equal(result.markets[0].checks.ticker,true);
  assert.equal(result.markets[0].checks.openInterestHistory,false);
  assert.equal(result.markets[0].checks.takerTrades,false);
  assert.equal(result.markets[0].open_interest_value_1h_change_pct,null);
}

{
  const result=await collectGatePublicDerivativesBenchmark({
    nowMs:now,fetchImpl:fixture({missingContract:true}),symbols:["BTCUSDT"],hosts
  });
  assert.equal(result.status,"UNAVAILABLE");
  assert.equal(result.markets[0].errors[0],"CONTRACT_MISSING");
}

await assert.rejects(collectGatePublicDerivativesBenchmark({
  nowMs:now,fetchImpl:fixture(),symbols:["BTC/USDT"],hosts
}),/GATE_BENCHMARK_SYMBOL_INVALID/);

{
  const worker=await readFile(new URL("../cloudflare/mofid-cross-asset-watch/index.js",import.meta.url),"utf8");
  assert.ok(worker.includes('import {collectGatePublicDerivativesBenchmark} from "./gate-public-derivatives.mjs";'));
  assert.ok(worker.includes("collectGatePublicDerivativesBenchmark({nowMs:ts})"));
  assert.equal(worker.includes("collectBybitPublicDerivativesBenchmark"),false);
}

console.log("Gate public derivatives tests: 7 groups passed; request budget, fallback, freshness and safety verified");
