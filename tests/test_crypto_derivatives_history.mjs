import assert from "node:assert/strict";
import {
  appendCryptoDerivativesHistory,
  cryptoDerivativesHistoryKey,
  normalizeCryptoHistoryDays
} from "../cloudflare/mofid-cross-asset-watch/crypto-derivatives-history.mjs";

const provider="Gate.io API v4 public USDT perpetual futures";
const start=Date.parse("2026-12-11T00:00:00.000Z");
function snapshot(at,value=0.0001){
  return {
    provider,status:"READY",captured_at_ms:at,ready_symbol_count:1,partial_symbol_count:0,
    markets:[{symbol:"BTCUSDT",status:"READY",mark_price:101,index_price:100.9,open_interest_value_usd:102000,
      taker_long_size:125,taker_short_size:100,
      next_funding_time_ms:at+8*60*60_000,funding_rate:value,
      mark_index_basis_bps:2,open_interest_contracts:1000,
      open_interest_value_1h_change_pct:1.5,taker_buy_sell_ratio:1.2,
      checks:{ticker:true,openInterestHistory:true,takerTrades:true},errors:[]}],
    research_only:true,affects_trade_direction:false,order_authorized:false,live_trading_enabled:false
  };
}

assert.equal(cryptoDerivativesHistoryKey(start),"crypto-derivatives/history/2026-12-11");
assert.equal(normalizeCryptoHistoryDays("0"),1);
assert.equal(normalizeCryptoHistoryDays("99"),30);
assert.equal(normalizeCryptoHistoryDays("x"),7);

{
  const first=appendCryptoDerivativesHistory(null,snapshot(start+15*60_000));
  assert.equal(first.record_count,1);
  assert.equal(first.payload.records[0].markets[0].symbol,"BTCUSDT");
  assert.equal(first.payload.records[0].markets[0].mark_price,101);
  assert.equal(first.payload.records[0].markets[0].index_price,100.9);
  assert.equal(first.payload.records[0].markets[0].open_interest_value_usd,102000);
  assert.equal(first.payload.records[0].markets[0].taker_long_size,125);
  assert.equal(first.payload.records[0].markets[0].taker_short_size,100);
  assert.equal(first.payload.research_only,true);
  assert.equal(first.payload.order_authorized,false);
  const second=appendCryptoDerivativesHistory(JSON.stringify(first.payload),snapshot(start+30*60_000));
  assert.equal(second.record_count,2);
  assert.equal(second.payload.records[1].captured_at_ms,start+30*60_000);
}

{
  const first=appendCryptoDerivativesHistory(null,snapshot(start+15*60_000,0.0001));
  const updated=appendCryptoDerivativesHistory(JSON.stringify(first.payload),snapshot(start+15*60_000,0.0002));
  assert.equal(updated.record_count,1);
  assert.equal(updated.payload.records[0].markets[0].funding_rate,0.0002);
}

{
  const first=appendCryptoDerivativesHistory("{broken-json",snapshot(start+15*60_000));
  assert.equal(first.record_count,1);
  assert.equal(first.payload.records.length,1);
}

{
  assert.throws(()=>appendCryptoDerivativesHistory(null,{...snapshot(start),"provider":"Unknown"}),
    /CRYPTO_HISTORY_PROVIDER_INVALID/);
  assert.throws(()=>appendCryptoDerivativesHistory(null,snapshot("not-a-time")),
    /CRYPTO_HISTORY_TIMESTAMP_INVALID/);
}

{
  let state=null;
  for(let i=0;i<120;i++){
    const result=appendCryptoDerivativesHistory(state,snapshot(start+i*60_000));
    state=JSON.stringify(result.payload);
  }
  const parsed=JSON.parse(state);
  assert.equal(parsed.records.length,110);
  assert.equal(parsed.records[0].captured_at_ms,start+10*60_000);
  assert.equal(parsed.records.at(-1).captured_at_ms,start+119*60_000);
}

console.log("crypto derivatives history tests: 5 groups passed");
