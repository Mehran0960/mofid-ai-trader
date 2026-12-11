const PROVIDER = "Gate.io API v4 public USDT perpetual futures";
const PREFIX = "crypto-derivatives/history/";
const MAX_DAILY_RECORDS = 110;
const DAY_MS = 86_400_000;

function validTimestamp(value) {
  const number = Number(value);
  return Number.isSafeInteger(number) && number > 0 ? number : null;
}

function safeNumber(value) {
  if (value === null || value === undefined || value === "" || typeof value === "boolean") return null;
  const number = Number(value);
  return Number.isFinite(number) ? Number(number.toFixed(8)) : null;
}

function cleanMarket(row) {
  if (!row || typeof row !== "object" || Array.isArray(row)) return null;
  const symbol = String(row.symbol || "").toUpperCase();
  if (!["BTCUSDT", "ETHUSDT", "SOLUSDT", "ADAUSDT"].includes(symbol)) return null;
  const checks = row.checks && typeof row.checks === "object" ? row.checks : {};
  return {
    symbol,
    status: row.status === "READY" ? "READY" : "PARTIAL",
    mark_price: safeNumber(row.mark_price),
    index_price: safeNumber(row.index_price),
    funding_rate: safeNumber(row.funding_rate),
    open_interest_value_usd: safeNumber(row.open_interest_value_usd),
    next_funding_time_ms: validTimestamp(row.next_funding_time_ms),
    next_funding_time_ms: validTimestamp(row.next_funding_time_ms),
    mark_index_basis_bps: safeNumber(row.mark_index_basis_bps),
    open_interest_contracts: safeNumber(row.open_interest_contracts),
    open_interest_value_1h_change_pct: safeNumber(row.open_interest_value_1h_change_pct),
    taker_buy_sell_ratio: safeNumber(row.taker_buy_sell_ratio),
    taker_long_size: safeNumber(row.taker_long_size),
    taker_short_size: safeNumber(row.taker_short_size),
    checks: {
      premium: checks.ticker === true,
      open_interest: checks.openInterestHistory === true,
      taker: checks.takerTrades === true,
      oi_history: checks.openInterestHistory === true
    },
    errors: Array.isArray(row.errors) ? row.errors.map(x => String(x).slice(0, 80)).slice(0, 4) : []
  };
}

export function cryptoDerivativesHistoryKey(timestampMs) {
  const timestamp = validTimestamp(timestampMs);
  if (timestamp === null) throw new Error("CRYPTO_HISTORY_TIMESTAMP_INVALID");
  const day = new Date(timestamp).toISOString().slice(0, 10);
  return PREFIX + day;
}

export function appendCryptoDerivativesHistory(existingRaw, snapshot) {
  if (!snapshot || typeof snapshot !== "object" || Array.isArray(snapshot) ||
      snapshot.provider !== PROVIDER) {
    throw new Error("CRYPTO_HISTORY_PROVIDER_INVALID");
  }
  const timestamp = validTimestamp(snapshot.captured_at_ms);
  if (timestamp === null) throw new Error("CRYPTO_HISTORY_TIMESTAMP_INVALID");
  const dateUtc = new Date(timestamp).toISOString().slice(0, 10);
  const key = cryptoDerivativesHistoryKey(timestamp);
  const record = {
    captured_at_ms: timestamp,
    status: ["READY", "PARTIAL", "UNAVAILABLE"].includes(snapshot.status)
      ? snapshot.status : "UNAVAILABLE",
    ready_symbol_count: Math.max(0, Number(snapshot.ready_symbol_count) || 0),
    partial_symbol_count: Math.max(0, Number(snapshot.partial_symbol_count) || 0),
    markets: (Array.isArray(snapshot.markets) ? snapshot.markets : [])
      .map(cleanMarket).filter(Boolean)
  };

  let previous = null;
  if (typeof existingRaw === "string" && existingRaw.length <= 8_000_000) {
    try { previous = JSON.parse(existingRaw); } catch { previous = null; }
  }
  let records = previous && previous.schema_version === 1 &&
    previous.provider === PROVIDER && previous.date_utc === dateUtc &&
    Array.isArray(previous.records) ? previous.records : [];

  records = records.filter(row => row && validTimestamp(row.captured_at_ms) &&
    new Date(Number(row.captured_at_ms)).toISOString().slice(0, 10) === dateUtc);
  const index = records.findIndex(row => Number(row.captured_at_ms) === timestamp);
  if (index >= 0) records[index] = record;
  else records.push(record);
  records.sort((a, b) => Number(a.captured_at_ms) - Number(b.captured_at_ms));
  if (records.length > MAX_DAILY_RECORDS) records = records.slice(-MAX_DAILY_RECORDS);

  const payload = {
    schema_version: 1,
    provider: PROVIDER,
    date_utc: dateUtc,
    updated_at_ms: timestamp,
    records,
    research_only: true,
    affects_trade_direction: false,
    order_authorized: false,
    live_trading_enabled: false
  };
  return {key, payload, record_count: records.length};
}

export function normalizeCryptoHistoryDays(value) {
  if (value === null || value === undefined || value === "") return 7;
  const days = Number(value);
  return Number.isFinite(days) ? Math.min(30, Math.max(1, Math.trunc(days))) : 7;
}

export const CRYPTO_DERIVATIVES_HISTORY_RETENTION_SECONDS = 90 * 86_400;
