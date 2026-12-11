/**
 * Read-only Bybit V5 public linear derivatives benchmark.
 *
 * Uses only public market-data endpoints: tickers, open-interest history,
 * and recent public trades. No API key, account route, or order function.
 * EEA endpoint is preferred, followed by Bybit's documented global hosts.
 */

export const BYBIT_BENCHMARK_SYMBOLS = Object.freeze([
  "BTCUSDT", "ETHUSDT", "SOLUSDT", "ADAUSDT"
]);
export const BYBIT_PUBLIC_HOSTS = Object.freeze([
  "https://api.bybit.eu",
  "https://api.bybit.com",
  "https://api.bytick.com"
]);
const MAX_CURRENT_AGE_MS = 15 * 60_000;
const MAX_TRADE_AGE_MS = 15 * 60_000;
const MAX_HOURLY_AGE_MS = 75 * 60_000;
const MAX_FUTURE_SKEW_MS = 5 * 60_000;

function finiteNumber(value) {
  if (value === null || value === undefined || value === "" || typeof value === "boolean") return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}
function rounded(value, places=8) {
  return value === null || value === undefined ? null : Number(Number(value).toFixed(places));
}
function validTimestamp(value) {
  const number = finiteNumber(value);
  return Number.isSafeInteger(number) && number > 0 ? number : null;
}
function fresh(value, nowMs, maxAge) {
  const timestamp = validTimestamp(value);
  return timestamp !== null && timestamp <= nowMs + MAX_FUTURE_SKEW_MS &&
    Math.max(0, nowMs - timestamp) <= maxAge;
}
function safeError(error, host) {
  const message = String(error?.message || "FETCH_FAILED")
    .replace(/[^A-Z0-9_.-]/gi, "").slice(0, 40) || "FETCH_FAILED";
  return host + ":" + message;
}
async function requestJson(path, {fetchImpl, timeoutMs, hosts}) {
  const failures = [];
  for (const host of hosts) {
    const controller = typeof AbortController === "function" ? new AbortController() : null;
    const timeout = controller ? setTimeout(() => controller.abort(), timeoutMs) : null;
    try {
      const response = await fetchImpl(host + path, {
        method: "GET",
        headers: {
          "accept": "application/json",
          "user-agent": "MofidCrossAssetWatch/1.0 (read-only public market data)"
        },
        ...(controller ? {signal: controller.signal} : {})
      });
      if (!response?.ok) throw new Error("HTTP_" + String(response?.status || "UNKNOWN"));
      const payload = await response.json();
      if (!payload || typeof payload !== "object" || Array.isArray(payload)) throw new Error("INVALID_JSON_SHAPE");
      if (finiteNumber(payload.retCode) !== 0) {
        throw new Error("BYBIT_RET_" + String(payload.retCode ?? "MISSING"));
      }
      return {payload, host: new URL(host).hostname, baseUrl: host};
    } catch (error) {
      failures.push(safeError(error, new URL(host).hostname));
    } finally {
      if (timeout !== null) clearTimeout(timeout);
    }
  }
  throw new Error(failures.join("|") || "ALL_HOSTS_FAILED");
}
function normalizeMarket(symbol, results, nowMs) {
  const ticker = results.ticker?.value?.result?.list?.[0] || null;
  const tickerTime = validTimestamp(results.ticker?.value?.time);
  const oiList = Array.isArray(results.openInterest?.value?.result?.list)
    ? results.openInterest.value.result.list : [];
  const trades = Array.isArray(results.trades?.value?.result?.list)
    ? results.trades.value.result.list : [];

  const oiRows = oiList.map(row => ({
    time: validTimestamp(row?.timestamp),
    value: finiteNumber(row?.openInterest)
  })).filter(row => row.time !== null && row.value !== null && row.value > 0)
    .sort((a,b) => a.time-b.time);
  const oiLatest = oiRows.at(-1);
  const oiPrevious = oiRows.length >= 2 ? oiRows.at(-2) : null;
  const oiGap = oiLatest && oiPrevious ? oiLatest.time-oiPrevious.time : null;
  const oiComparable = Boolean(oiPrevious && oiGap >= 45*60_000 && oiGap <= 90*60_000);
  const oiFresh = Boolean(oiLatest && fresh(oiLatest.time,nowMs,MAX_HOURLY_AGE_MS));
  const oiChange = oiLatest && oiPrevious && oiPrevious.value > 0 && oiFresh && oiComparable
    ? rounded((oiLatest.value/oiPrevious.value-1)*100,6) : null;

  const normalizedTrades = trades.map(row => ({
    time: validTimestamp(row?.time),
    side: String(row?.side || ""),
    price: finiteNumber(row?.price),
    size: finiteNumber(row?.size)
  })).filter(row => row.time !== null && (row.side==="Buy"||row.side==="Sell") &&
    row.price !== null && row.price > 0 && row.size !== null && row.size > 0);
  const freshTrades = normalizedTrades.filter(row =>
    row.time <= nowMs + MAX_FUTURE_SKEW_MS && nowMs-row.time <= MAX_TRADE_AGE_MS);
  let buyNotional = 0, sellNotional = 0;
  for (const trade of freshTrades) {
    const notional = trade.price * trade.size;
    if (trade.side === "Buy") buyNotional += notional;
    else sellNotional += notional;
  }
  const takerRatio = buyNotional > 0 && sellNotional > 0
    ? rounded(buyNotional/sellNotional,6) : null;
  const latestTradeTime = freshTrades.reduce((max,row)=>Math.max(max,row.time),0) || null;

  const fundingRate = finiteNumber(ticker?.fundingRate);
  const markPrice = finiteNumber(ticker?.markPrice);
  const indexPrice = finiteNumber(ticker?.indexPrice);
  const openInterest = finiteNumber(ticker?.openInterest);
  const nextFunding = validTimestamp(ticker?.nextFundingTime);
  const tickerValid = tickerTime !== null && fresh(tickerTime,nowMs,MAX_CURRENT_AGE_MS) &&
    fundingRate !== null && markPrice !== null && markPrice > 0 &&
    indexPrice !== null && indexPrice > 0 && openInterest !== null && openInterest > 0;
  const checks = {
    ticker: tickerValid,
    openInterestHistory: oiChange !== null,
    takerTrades: takerRatio !== null && fresh(latestTradeTime,nowMs,MAX_TRADE_AGE_MS) &&
      freshTrades.length >= 10
  };
  const ready = checks.ticker && checks.openInterestHistory && checks.takerTrades;
  const errors = Object.entries(results)
    .filter(([,result])=>result?.error)
    .map(([key,result])=>key+":"+result.error);
  return {
    symbol,status:ready?"READY":"PARTIAL",
    captured_at_ms:nowMs,
    observed_at_ms:{
      ticker:tickerTime,
      open_interest_history:oiLatest?.time||null,
      latest_trade:latestTradeTime
    },
    mark_price:checks.ticker?markPrice:null,
    index_price:checks.ticker?indexPrice:null,
    funding_rate:checks.ticker?fundingRate:null,
    next_funding_time_ms:checks.ticker?nextFunding:null,
    mark_index_basis_bps:checks.ticker?rounded((markPrice/indexPrice-1)*10_000,6):null,
    open_interest_contracts:checks.ticker?openInterest:null,
    open_interest_value_1h_change_pct:checks.openInterestHistory?oiChange:null,
    taker_buy_sell_ratio:checks.takerTrades?takerRatio:null,
    taker_buy_notional:checks.takerTrades?rounded(buyNotional,4):null,
    taker_sell_notional:checks.takerTrades?rounded(sellNotional,4):null,
    recent_trade_count:freshTrades.length,
    checks,errors
  };
}

export async function collectBybitPublicDerivativesBenchmark({
  nowMs=Date.now(),
  fetchImpl=globalThis.fetch,
  timeoutMs=8_000,
  symbols=BYBIT_BENCHMARK_SYMBOLS,
  hosts=BYBIT_PUBLIC_HOSTS
}={}) {
  if (!Number.isSafeInteger(nowMs)||nowMs<=0||typeof fetchImpl!=="function"||
      !Number.isSafeInteger(timeoutMs)||timeoutMs<500||timeoutMs>20_000||
      !Array.isArray(symbols)||symbols.length<1||symbols.length>8||
      !Array.isArray(hosts)||hosts.length<1||hosts.length>4||
      hosts.some(host=>typeof host!=="string"||!/^https:\/\/[a-z0-9.-]+$/.test(host))) {
    throw new Error("BYBIT_BENCHMARK_INPUT_INVALID");
  }
  const uniqueSymbols=[...new Set(symbols.map(x=>String(x).toUpperCase()))];
  if(uniqueSymbols.some(symbol=>!/^[A-Z0-9]{2,20}USDT$/.test(symbol))) {
    throw new Error("BYBIT_BENCHMARK_SYMBOL_INVALID");
  }

  // Fetch the complete linear ticker universe once, then reuse the selected
  // host for each symbol-specific OI/trade request. This caps host failover
  // attempts at the shared ticker request instead of repeating them per symbol.
  let tickerSnapshot=null;
  let selectedHost=null;
  let tickerError=null;
  try {
    const response=await requestJson(
      "/v5/market/tickers?category=linear",
      {fetchImpl,timeoutMs,hosts}
    );
    tickerSnapshot=response.payload;
    selectedHost=response.baseUrl;
  } catch(error) {
    tickerError=String(error?.message||"TICKER_FETCH_FAILED").slice(0,220);
  }
  const tickerRows=Array.isArray(tickerSnapshot?.result?.list)
    ? tickerSnapshot.result.list : [];
  const tickerBySymbol=new Map(tickerRows.map(row=>[String(row?.symbol||"").toUpperCase(),row]));

  const markets=await Promise.all(uniqueSymbols.map(async symbol=>{
    const ticker=tickerBySymbol.get(symbol)||null;
    const tickerResult=tickerSnapshot
      ? {value:{time:tickerSnapshot.time,result:{list:ticker?[ticker]:[]}},
         error:ticker?null:"TICKER_SYMBOL_MISSING",host:selectedHost}
      : {value:null,error:tickerError||"TICKER_UNAVAILABLE",host:null};
    if (!selectedHost || !ticker) {
      return normalizeMarket(symbol,{
        ticker:tickerResult,
        openInterest:{value:null,error:"SKIPPED_NO_VALID_TICKER_HOST"},
        trades:{value:null,error:"SKIPPED_NO_VALID_TICKER_HOST"}
      },nowMs);
    }
    const encoded=encodeURIComponent(symbol);
    const paths={
      openInterest:"/v5/market/open-interest?category=linear&symbol="+encoded+"&intervalTime=1h&limit=2",
      trades:"/v5/market/recent-trade?category=linear&symbol="+encoded+"&limit=100"
    };
    const entries=await Promise.all(Object.entries(paths).map(async([key,path])=>{
      try {
        const response=await requestJson(path,{fetchImpl,timeoutMs,hosts:[selectedHost]});
        return [key,{value:response.payload,error:null,host:response.host}];
      } catch(error) {
        return [key,{value:null,error:String(error?.message||"FETCH_FAILED").slice(0,220),host:selectedHost}];
      }
    }));
    return normalizeMarket(symbol,{ticker:tickerResult,...Object.fromEntries(entries)},nowMs);
  }));

  const ready=markets.filter(row=>row.status==="READY").length;
  return {
    schema_version:1,
    provider:"Bybit V5 public linear market data",
    status:ready===markets.length?"READY":ready>0?"PARTIAL":"UNAVAILABLE",
    captured_at_ms:nowMs,
    symbol_count:markets.length,
    ready_symbol_count:ready,
    partial_symbol_count:markets.length-ready,
    source_host:selectedHost?new URL(selectedHost).hostname:null,
    markets,
    evidence_role:"PUBLIC_DERIVATIVES_MARKET_STRUCTURE_ONLY",
    research_only:true,
    affects_trade_direction:false,
    order_authorized:false,
    live_trading_enabled:false
  };
}
