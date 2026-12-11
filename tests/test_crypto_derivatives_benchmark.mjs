import assert from "node:assert/strict";
import {collectBinancePublicDerivativesBenchmark} from "../cloudflare/mofid-cross-asset-watch/crypto-derivatives-benchmark.mjs";

const now = Date.parse("2026-12-11T14:00:00.000Z");

function response(payload,status=200){
  return {ok:status>=200&&status<300,status,json:async()=>payload};
}
function fetchFixture({stalePremium=false,failTaker=false,futureOi=false}={}){
  return async url=>{
    const parsed=new URL(url);
    const symbol=parsed.searchParams.get("symbol");
    if(parsed.pathname==="/fapi/v1/premiumIndex"){
      return response({symbol,markPrice:"100.2",indexPrice:"100",lastFundingRate:"0.0001",
        nextFundingTime:now+8*60*60_000,time:stalePremium?now-60*60_000:now-30_000});
    }
    if(parsed.pathname==="/fapi/v1/openInterest"){
      return response({symbol,openInterest:"1000",time:futureOi?now+60*60_000:now-20_000});
    }
    if(parsed.pathname==="/futures/data/takerlongshortRatio"){
      if(failTaker)return response({code:-1000,msg:"temporarily unavailable"},503);
      return response([{symbol,buySellRatio:"1.25",buyVol:"500",sellVol:"400",timestamp:now-20*60_000}]);
    }
    if(parsed.pathname==="/futures/data/openInterestHist"){
      return response([
        {symbol,sumOpenInterestValue:"100000",timestamp:now-2*60*60_000},
        {symbol,sumOpenInterestValue:"102000",timestamp:now-60*60_000}
      ]);
    }
    throw new Error("UNEXPECTED_URL");
  };
}

{
  const result=await collectBinancePublicDerivativesBenchmark({
    nowMs:now,fetchImpl:fetchFixture(),symbols:["BTCUSDT"]
  });
  assert.equal(result.status,"READY");
  assert.equal(result.ready_symbol_count,1);
  assert.equal(result.markets[0].status,"READY");
  assert.equal(result.markets[0].funding_rate,0.0001);
  assert.equal(result.markets[0].mark_index_basis_bps,20);
  assert.equal(result.markets[0].open_interest_value_1h_change_pct,2);
  assert.equal(result.markets[0].taker_buy_sell_ratio,1.25);
  assert.equal(result.affects_trade_direction,false);
  assert.equal(result.order_authorized,false);
  assert.equal(result.live_trading_enabled,false);
}

{
  const result=await collectBinancePublicDerivativesBenchmark({
    nowMs:now,fetchImpl:fetchFixture({stalePremium:true}),symbols:["BTCUSDT"]
  });
  assert.equal(result.status,"UNAVAILABLE");
  assert.equal(result.markets[0].checks.premium,false);
  assert.equal(result.markets[0].funding_rate,null);
}

{
  const result=await collectBinancePublicDerivativesBenchmark({
    nowMs:now,fetchImpl:fetchFixture({failTaker:true}),symbols:["BTCUSDT"]
  });
  assert.equal(result.status,"UNAVAILABLE");
  assert.equal(result.markets[0].checks.taker,false);
  assert.ok(result.markets[0].errors.some(value=>value.startsWith("taker:")));
}

{
  const result=await collectBinancePublicDerivativesBenchmark({
    nowMs:now,fetchImpl:fetchFixture({futureOi:true}),symbols:["BTCUSDT"]
  });
  assert.equal(result.status,"UNAVAILABLE");
  assert.equal(result.markets[0].checks.openInterest,false);
}

await assert.rejects(
  collectBinancePublicDerivativesBenchmark({nowMs:now,fetchImpl:fetchFixture(),symbols:["BTC/USDT"]}),
  /BINANCE_BENCHMARK_SYMBOL_INVALID/
);

console.log("crypto derivatives benchmark tests: 5 groups passed");
