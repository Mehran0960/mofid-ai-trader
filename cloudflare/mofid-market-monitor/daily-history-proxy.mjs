// Safe normalisation for the public TSETMC daily closing-price archive.
function toNumber(value) {
  if (value === null || value === undefined || value === "") return null;
  const number = Number(String(value).replace(/,/g, "").trim());
  return Number.isFinite(number) ? number : null;
}

function isValidDate(value) {
  const text = String(value ?? "");
  if (!/^\d{8}$/.test(text)) return false;
  const year = Number(text.slice(0, 4));
  const month = Number(text.slice(4, 6));
  const day = Number(text.slice(6, 8));
  if (year < 2010 || month < 1 || month > 12 || day < 1 || day > 31) return false;
  const date = new Date(Date.UTC(year, month - 1, day));
  return date.getUTCFullYear() === year &&
    date.getUTCMonth() === month - 1 &&
    date.getUTCDate() === day;
}

export function normalizeClosingPriceDailyRows(payload, limit = 500) {
  const rows = payload && typeof payload === "object"
    ? payload.closingPriceDaily
    : null;
  if (!Array.isArray(rows)) {
    return {rows: [], reason: "CLOSING_PRICE_DAILY_ARRAY_MISSING"};
  }

  const byDate = new Map();
  for (const row of rows) {
    if (!row || typeof row !== "object") continue;
    const date = Number(row.dEven);
    if (!Number.isInteger(date) || !isValidDate(date)) continue;

    const close = toNumber(row.pClosing);
    const volume = toNumber(row.qTotTran5J);
    if (close === null || close <= 0 || volume === null || volume <= 0) continue;

    const openingRaw = toNumber(row.priceFirst);
    const highRaw = toNumber(row.priceMax);
    const lowRaw = toNumber(row.priceMin);
    const opening = openingRaw !== null && openingRaw > 0 ? openingRaw : close;
    const high = highRaw !== null && highRaw > 0 ? highRaw : Math.max(opening, close);
    const low = lowRaw !== null && lowRaw > 0 ? lowRaw : Math.min(opening, close);
    if (low > Math.min(opening, close) || high < Math.max(opening, close) || high < low) continue;

    const valueRaw = toNumber(row.qTotCap);
    const previousRaw = toNumber(row.priceYesterday);
    byDate.set(date, {
      dEven: date,
      priceFirst: opening,
      priceMax: high,
      priceMin: low,
      pClosing: close,
      priceYesterday: previousRaw !== null && previousRaw > 0 ? previousRaw : 0,
      qTotTran5J: volume,
      qTotCap: valueRaw !== null && valueRaw > 0 ? valueRaw : close * volume
    });
  }

  const normalised = [...byDate.values()].sort((a, b) => a.dEven - b.dEven);
  const maxRows = Math.max(120, Math.min(500, Number(limit) || 500));
  const selected = normalised.slice(-maxRows);
  return {
    rows: selected,
    reason: selected.length ? null : "NO_VALID_DAILY_OHLCV_ROWS",
    source_row_count: rows.length
  };
}


export function normalizeLegacyTradeHistoryText(text, limit = 500) {
  if (typeof text !== "string" || !text.trim()) {
    return {rows: [], reason: "LEGACY_HISTORY_TEXT_EMPTY"};
  }
  const closingPriceDaily = [];
  for (const rawRow of text.split(";")) {
    const row = rawRow.trim();
    if (!row) continue;
    const columns = row.split("@");
    if (columns.length < 10) continue;
    const [date, high, low, close, last, opening, yesterday, value, volume, trades] = columns;
    closingPriceDaily.push({
      dEven: date,
      priceMax: high,
      priceMin: low,
      pClosing: close,
      pDrCotVal: last,
      priceFirst: opening,
      priceYesterday: yesterday,
      qTotCap: value,
      qTotTran5J: volume,
      zTotTran: trades
    });
  }
  if (!closingPriceDaily.length) {
    return {rows: [], reason: "LEGACY_HISTORY_SCHEMA_INVALID"};
  }
  const result = normalizeClosingPriceDailyRows({closingPriceDaily}, limit);
  return {...result, source_row_count: closingPriceDaily.length};
}
