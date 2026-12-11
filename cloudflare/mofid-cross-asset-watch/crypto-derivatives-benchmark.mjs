/**
 * Read-only Binance USD-M public derivatives benchmark.
 *
 * The values are exchange-observed market structure, not external analyst
 * recommendations. This adapter does not authenticate, place orders, or
 * produce directional trade instructions.
 */

export const BINANCE_BENCHMARK_SYMBOLS = Object.freeze([
  "BTCUSDT", "ETHUSDT", "SOLUSDT", "ADAUSDT"
]);

const BASE_URL = "https://fapi.binance.com";
const MAX_CURRENT_AGE_MS = 15 * 60_000;
const MAX_HOURLY_AGE_MS = 75 * 60_000;
const MAX_FUTURE_SKEW_MS = 5 * 60_000;

function finiteNumber(value) {
  if (value === null || value === undefined || value === "" || typeof value === "boolean") return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

function rounded(value, places = 6) {
  return value === null || value === undefined ? null : Number(Number(value).toFixed(places));
}

function validTimestamp(value) {
  const number = finiteNumber(value);
  return Number.isSafeInteger(number) && number > 0 ? number : null;
}

function timestampState(value, nowMs, maxAgeMs) {
  const time = validTimestamp(value);
  if (time === null || time > nowMs + MAX_FUTURE_SKEW_MS) return "INVALID";
  return Math.max(0, nowMs - time) <= maxAgeMs ? "FRESH" : "STALE";
}

function safeError(error) {
  const text = String(error?.message || "FETCH_FAILED");
  return text.replace(/[^A-Z0-9_.-]/gi, "").slice(0, 60) || "FETCH_FAILED";
}

async function requestJson(url, {fetchImpl, timeoutMs}) {
  const controller = typeof AbortController === "function" ? new AbortController() : null;
  const timeout = controller ? setTimeout(() => controller.abort(), timeoutMs) : null;
  try {
    const response = await fetchImpl(url, {
      method: "GET",
      headers: {
        "accept": "application/json",
        "user-agent": "MofidCrossAssetWatch/1.0 (read-only public market data)"
      },
      ...(controller ? {signal: controller.signal} : {})
    });
    if (!response?.ok) throw new Error("HTTP_" + String(response?.status || "UNKNOWN"));
    const payload = await response.json();
    if (payload === null || (typeof payload !== "object")) throw new Error("INVALID_JSON_SHAPE");
    return payload;
  } finally {
    if (timeout !== null) clearTimeout(timeout);
  }
}

function normalizeMarket(symbol, results, nowMs) {
  const premium = results.premium?.value;
  const openInterest = results.openInterest?.value;
  const rawTaker = results.taker?.value;
  const taker = Array.isArray(rawTaker) ? rawTaker.at(-1) : rawTaker;
  const oiHistory = Array.isArray(results.oiHistory?.value) ? results.oiHistory.value : [];

  const premiumTime = validTimestamp(premium?.time);
  const openInterestTime = validTimestamp(openInterest?.time);
  const takerTime = validTimestamp(taker?.timestamp);
  const sortedOi = oiHistory
    .filter(row => row && typeof row === "object")
    .map(row => ({
      time: validTimestamp(row.timestamp),
      value: finiteNumber(row.sumOpenInterestValue)
    }))
    .filter(row => row.time !== null && row.value !== null && row.value > 0)
    .sort((a,b) => a.time - b.time);

  const fundingRate = finiteNumber(premium?.lastFundingRate);
  const markPrice = finiteNumber(premium?.markPrice);
  const indexPrice = finiteNumber(premium?.indexPrice);
  const currentOpenInterest = finiteNumber(openInterest?.openInterest);
  const takerBuySellRatio = finiteNumber(taker?.buySellRatio);
  const oiLatest = sortedOi.at(-1);
  const oiPrevious = sortedOi.length >= 2 ? sortedOi.at(-2) : null;
  const oiGap = oiLatest && oiPrevious ? oiLatest.time - oiPrevious.time : null;
  const oiHistoryFresh = oiLatest && timestampState(oiLatest.time, nowMs, MAX_HOURLY_AGE_MS) === "FRESH";
  const oiHistoryComparable = Boolean(oiPrevious && oiGap >= 45 * 60_000 && oiGap <= 90 * 60_000);
  const oiChange1hPct = oiLatest && oiPrevious && oiPrevious.value > 0 && oiHistoryFresh && oiHistoryComparable
    ? rounded(((oiLatest.value / oiPrevious.value) - 1) * 100) : null;

  const checks = {
    premium: premiumTime !== null && timestampState(premiumTime, nowMs, MAX_CURRENT_AGE_MS) === "FRESH" &&
      fundingRate !== null && markPrice !== null && indexPrice !== null && markPrice > 0 && indexPrice > 0,
    openInterest: openInterestTime !== null &&
      timestampState(openInterestTime, nowMs, MAX_CURRENT_AGE_MS) === "FRESH" &&
      currentOpenInterest !== null && currentOpenInterest > 0,
    taker: takerTime !== null && timestampState(takerTime, nowMs, MAX_HOURLY_AGE_MS) === "FRESH" &&
      takerBuySellRatio !== null && takerBuySellRatio > 0,
    oiHistory: oiChange1hPct !== null
  };
  const ready = checks.premium && checks.openInterest && checks.taker;
  const failures = Object.entries(results)
    .filter(([,result]) => result?.error)
    .map(([key,result]) => key + ":" + result.error);

  return {
    symbol,
    status: ready ? "READY" : "PARTIAL",
    captured_at_ms: nowMs,
    observed_at_ms: {
      premium: premiumTime,
      open_interest: openInterestTime,
      taker_ratio: takerTime,
      open_interest_history: oiLatest?.time || null
    },
    funding_rate: checks.premium ? fundingRate : null,
    mark_price: checks.premium ? markPrice : null,
    index_price: checks.premium ? indexPrice : null,
    mark_index_basis_bps: checks.premium
      ? rounded(((markPrice / indexPrice) - 1) * 10_000) : null,
    next_funding_time_ms: validTimestamp(premium?.nextFundingTime),
    open_interest_contracts: checks.openInterest ? currentOpenInterest : null,
    open_interest_value_1h_change_pct: checks.oiHistory ? oiChange1hPct : null,
    taker_buy_sell_ratio: checks.taker ? takerBuySellRatio : null,
    taker_buy_volume: checks.taker ? finiteNumber(taker?.buyVol) : null,
    taker_sell_volume: checks.taker ? finiteNumber(taker?.sellVol) : null,
    checks,
    errors: failures
  };
}

export async function collectBinancePublicDerivativesBenchmark({
  nowMs = Date.now(),
  fetchImpl = globalThis.fetch,
  timeoutMs = 8_000,
  symbols = BINANCE_BENCHMARK_SYMBOLS
} = {}) {
  if (!Number.isSafeInteger(nowMs) || nowMs <= 0 ||
      typeof fetchImpl !== "function" || !Number.isSafeInteger(timeoutMs) ||
      timeoutMs < 500 || timeoutMs > 20_000 ||
      !Array.isArray(symbols) || symbols.length < 1 || symbols.length > 8) {
    throw new Error("BINANCE_BENCHMARK_INPUT_INVALID");
  }

  const uniqueSymbols = [...new Set(symbols.map(x => String(x).toUpperCase()))];
  if (uniqueSymbols.some(symbol => !/^[A-Z0-9]{2,20}USDT$/.test(symbol))) {
    throw new Error("BINANCE_BENCHMARK_SYMBOL_INVALID");
  }

  const markets = await Promise.all(uniqueSymbols.map(async symbol => {
    const encoded = encodeURIComponent(symbol);
    const urls = {
      premium: BASE_URL + "/fapi/v1/premiumIndex?symbol=" + encoded,
      openInterest: BASE_URL + "/fapi/v1/openInterest?symbol=" + encoded,
      taker: BASE_URL + "/futures/data/takerlongshortRatio?symbol=" + encoded + "&period=1h&limit=1",
      oiHistory: BASE_URL + "/futures/data/openInterestHist?symbol=" + encoded + "&period=1h&limit=2"
    };
    const entries = await Promise.all(Object.entries(urls).map(async ([key,url]) => {
      try {
        return [key,{value:await requestJson(url,{fetchImpl,timeoutMs}),error:null}];
      } catch (error) {
        return [key,{value:null,error:safeError(error)}];
      }
    }));
    return normalizeMarket(symbol,Object.fromEntries(entries),nowMs);
  }));

  const readyCount = markets.filter(row => row.status === "READY").length;
  const partialCount = markets.length - readyCount;
  const status = readyCount === markets.length ? "READY"
    : readyCount > 0 ? "PARTIAL" : "UNAVAILABLE";

  return {
    schema_version: 1,
    provider: "Binance USD-M public REST market data",
    status,
    captured_at_ms: nowMs,
    symbol_count: markets.length,
    ready_symbol_count: readyCount,
    partial_symbol_count: partialCount,
    markets,
    evidence_role: "PUBLIC_DERIVATIVES_MARKET_STRUCTURE_ONLY",
    research_only: true,
    affects_trade_direction: false,
    order_authorized: false,
    live_trading_enabled: false
  };
}
