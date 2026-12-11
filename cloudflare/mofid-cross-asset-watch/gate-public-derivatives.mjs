/**
 * Read-only Gate.io API v4 public USDT perpetual derivatives benchmark.
 *
 * One public contracts-list request supplies current mark/index/funding.
 * One contract_stats request per asset supplies OI history, taker long/short
 * ratio and source timestamps. No authentication or order endpoints.
 */

export const GATE_BENCHMARK_SYMBOLS=Object.freeze(["BTCUSDT","ETHUSDT","SOLUSDT","ADAUSDT"]);
export const GATE_PUBLIC_HOSTS=Object.freeze(["https://api.gateio.ws","https://fx-api.gateio.ws"]);
const MAX_TICKER_AGE_MS=15*60_000;
const MAX_STATS_AGE_MS=90*60_000;
const MAX_FUTURE_SKEW_MS=5*60_000;
const CONTRACT_BY_SYMBOL=Object.freeze({
  BTCUSDT:"BTC_USDT",ETHUSDT:"ETH_USDT",SOLUSDT:"SOL_USDT",ADAUSDT:"ADA_USDT"
});

function finiteNumber(value){
  if(value===null||value===undefined||value===""||typeof value==="boolean")return null;
  const n=Number(value);return Number.isFinite(n)?n:null;
}
function rounded(value,places=8){
  return value===null||value===undefined?null:Number(Number(value).toFixed(places));
}
function validTimestamp(value){
  const n=finiteNumber(value);return Number.isSafeInteger(n)&&n>0?n:null;
}
function fresh(timestamp,nowMs,maxAge){
  const t=validTimestamp(timestamp);
  return t!==null&&t<=nowMs+MAX_FUTURE_SKEW_MS&&Math.max(0,nowMs-t)<=maxAge;
}
function safeError(error,host){
  const message=String(error?.message||"FETCH_FAILED").replace(/[^A-Z0-9_.-]/gi,"").slice(0,45)||"FETCH_FAILED";
  return host+":"+message;
}
async function requestJson(path,{fetchImpl,timeoutMs,hosts}){
  const failures=[];
  for(const host of hosts){
    const controller=typeof AbortController==="function"?new AbortController():null;
    const timeout=controller?setTimeout(()=>controller.abort(),timeoutMs):null;
    try{
      const response=await fetchImpl(host+"/api/v4"+path,{
        method:"GET",
        headers:{accept:"application/json","user-agent":"MofidCrossAssetWatch/1.0 (read-only public market data)"},
        ...(controller?{signal:controller.signal}:{})
      });
      if(!response?.ok)throw new Error("HTTP_"+String(response?.status||"UNKNOWN"));
      const payload=await response.json();
      if(!payload||typeof payload!=="object")throw new Error("INVALID_JSON_SHAPE");
      if(!Array.isArray(payload)&&payload.label&&payload.message)throw new Error("GATE_"+payload.label);
      return {payload,host:new URL(host).hostname,baseUrl:host};
    }catch(error){failures.push(safeError(error,new URL(host).hostname));}
    finally{if(timeout!==null)clearTimeout(timeout);}
  }
  throw new Error(failures.join("|")||"ALL_GATE_HOSTS_FAILED");
}
function normalizeMarket(symbol,contract,statsResult,nowMs){
  const tickerTime=nowMs;
  const rows=Array.isArray(statsResult?.value)?statsResult.value:[];
  const stats=rows.map(row=>({
    time:validTimestamp(finiteNumber(row?.time)*1000),
    oiContracts:finiteNumber(row?.open_interest),
    oiUsd:finiteNumber(row?.open_interest_usd),
    takerRatio:finiteNumber(row?.lsr_taker),
    longTaker:finiteNumber(row?.long_taker_size),
    shortTaker:finiteNumber(row?.short_taker_size),
    markPrice:finiteNumber(row?.mark_price)
  })).filter(row=>row.time!==null).sort((a,b)=>a.time-b.time);
  const latest=stats.at(-1)||null;
  const previous=stats.length>=2?stats.at(-2):null;
  const gap=latest&&previous?latest.time-previous.time:null;
  const comparable=Boolean(previous&&gap>=45*60_000&&gap<=90*60_000);
  const statsFresh=Boolean(latest&&fresh(latest.time,nowMs,MAX_STATS_AGE_MS));
  const oiValueLatest=latest?.oiUsd??latest?.oiContracts??null;
  const oiValuePrevious=previous?(previous.oiUsd??previous.oiContracts):null;
  const oiChange=statsFresh&&comparable&&oiValueLatest!==null&&oiValuePrevious>0
    ?rounded((oiValueLatest/oiValuePrevious-1)*100,6):null;

  let takerRatio=latest?.takerRatio??null;
  if((takerRatio===null||takerRatio<=0)&&latest?.longTaker>0&&latest?.shortTaker>0){
    takerRatio=latest.longTaker/latest.shortTaker;
  }
  takerRatio=statsFresh&&takerRatio>0?rounded(takerRatio,6):null;

  const markPrice=finiteNumber(contract?.mark_price);
  const indexPrice=finiteNumber(contract?.index_price);
  const fundingRate=finiteNumber(contract?.funding_rate);
  const fundingNextSeconds=finiteNumber(contract?.funding_next_apply);
  const fundingNextMs=fundingNextSeconds!==null&&fundingNextSeconds>0
    ?Math.round(fundingNextSeconds*1000):null;
  const active=String(contract?.status||"").toLowerCase()==="trading";
  const tickerValid=active&&markPrice!==null&&markPrice>0&&indexPrice!==null&&indexPrice>0&&
    fundingRate!==null&&fresh(tickerTime,nowMs,MAX_TICKER_AGE_MS);
  const checks={
    ticker:tickerValid,
    openInterestHistory:oiChange!==null,
    takerTrades:takerRatio!==null
  };
  const ready=checks.ticker&&checks.openInterestHistory&&checks.takerTrades;
  const errors=Array.isArray(statsResult?.error)?statsResult.error:
    (typeof statsResult?.error==="string"&&statsResult.error?[statsResult.error]:[]);
  return {
    symbol,status:ready?"READY":"PARTIAL",captured_at_ms:nowMs,
    observed_at_ms:{ticker:tickerTime,open_interest_history:latest?.time||null,latest_trade:latest?.time||null},
    mark_price:tickerValid?markPrice:null,
    index_price:tickerValid?indexPrice:null,
    funding_rate:tickerValid?fundingRate:null,
    next_funding_time_ms:tickerValid?fundingNextMs:null,
    mark_index_basis_bps:tickerValid?rounded((markPrice/indexPrice-1)*10_000,6):null,
    open_interest_contracts:statsFresh?latest?.oiContracts??null:null,
    open_interest_value_usd:statsFresh?latest?.oiUsd??null:null,
    open_interest_value_1h_change_pct:checks.openInterestHistory?oiChange:null,
    taker_buy_sell_ratio:checks.takerTrades?takerRatio:null,
    taker_long_size:statsFresh?latest?.longTaker??null:null,
    taker_short_size:statsFresh?latest?.shortTaker??null:null,
    checks,errors
  };
}

export async function collectGatePublicDerivativesBenchmark({
  nowMs=Date.now(),fetchImpl=globalThis.fetch,timeoutMs=12_000,
  symbols=GATE_BENCHMARK_SYMBOLS,hosts=GATE_PUBLIC_HOSTS
}={}){
  if(!Number.isSafeInteger(nowMs)||nowMs<=0||typeof fetchImpl!=="function"||
     !Number.isSafeInteger(timeoutMs)||timeoutMs<500||timeoutMs>20_000||
     !Array.isArray(symbols)||symbols.length<1||symbols.length>8||
     !Array.isArray(hosts)||hosts.length<1||hosts.length>3||
     hosts.some(host=>typeof host!=="string"||!/^https:\/\/[a-z0-9.-]+$/.test(host))){
    throw new Error("GATE_BENCHMARK_INPUT_INVALID");
  }
  const unique=[...new Set(symbols.map(x=>String(x).toUpperCase()))];
  if(unique.some(symbol=>!Object.hasOwn(CONTRACT_BY_SYMBOL,symbol))){
    throw new Error("GATE_BENCHMARK_SYMBOL_INVALID");
  }
  let contracts=null,selectedHost=null,tickerError=null;
  try{
    const response=await requestJson("/futures/usdt/contracts",{fetchImpl,timeoutMs,hosts});
    contracts=response.payload;selectedHost=response.baseUrl;
  }catch(error){tickerError=String(error?.message||"GATE_CONTRACTS_FAILED").slice(0,220);}
  const contractRows=Array.isArray(contracts)?contracts:[];
  const byContract=new Map(contractRows.map(row=>[String(row?.name||"").toUpperCase(),row]));

  const markets=await Promise.all(unique.map(async symbol=>{
    const contractName=CONTRACT_BY_SYMBOL[symbol];
    const contract=byContract.get(contractName)||null;
    if(!selectedHost||!contract){
      return normalizeMarket(symbol,contract,{value:null,error:tickerError||"CONTRACT_MISSING"},nowMs);
    }
    const query=new URLSearchParams({contract:contractName,interval:"1h",limit:"2"});
    try{
      const response=await requestJson("/futures/usdt/contract_stats?"+query.toString(),{
        fetchImpl,timeoutMs,hosts:[selectedHost]
      });
      return normalizeMarket(symbol,contract,{value:response.payload,error:null},nowMs);
    }catch(error){
      return normalizeMarket(symbol,contract,{value:null,error:String(error?.message||"CONTRACT_STATS_FAILED").slice(0,220)},nowMs);
    }
  }));
  const ready=markets.filter(row=>row.status==="READY").length;
  return {
    schema_version:1,provider:"Gate.io API v4 public USDT perpetual futures",
    status:ready===markets.length?"READY":ready>0?"PARTIAL":"UNAVAILABLE",
    captured_at_ms:nowMs,symbol_count:markets.length,ready_symbol_count:ready,
    partial_symbol_count:markets.length-ready,
    source_host:selectedHost?new URL(selectedHost).hostname:null,
    markets,evidence_role:"PUBLIC_DERIVATIVES_MARKET_STRUCTURE_ONLY",
    research_only:true,affects_trade_direction:false,order_authorized:false,live_trading_enabled:false
  };
}
