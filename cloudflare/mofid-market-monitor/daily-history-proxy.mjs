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




// Normalise Mofid Bourse View's adjusted daily candles into the shared
// daily-history row shape. These rows remain explicitly source-labelled;
// they are not TSETMC live quotes or raw TSETMC observations.
export function normalizeBourseViewDailyHistory(payload, limit = 500) {
  if (!payload || typeof payload !== "object" || payload.s !== "ok") {
    return {rows: [], reason: "BOURSE_VIEW_HISTORY_NOT_OK"};
  }
  const names = ["t", "o", "h", "l", "c", "v"];
  if (!names.every(name => Array.isArray(payload[name]))) {
    return {rows: [], reason: "BOURSE_VIEW_HISTORY_SCHEMA_INVALID"};
  }
  const length = Math.min(...names.map(name => payload[name].length));
  const values = Array.isArray(payload.val) ? payload.val : [];
  const byDate = new Map();
  const dateFormatter = new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Tehran",
    year: "numeric",
    month: "2-digit",
    day: "2-digit"
  });

  for (let index = 0; index < length; index++) {
    const timestamp = Number(payload.t[index]);
    const opening = toNumber(payload.o[index]);
    const high = toNumber(payload.h[index]);
    const low = toNumber(payload.l[index]);
    const close = toNumber(payload.c[index]);
    const volume = toNumber(payload.v[index]);
    if (!Number.isSafeInteger(timestamp) || timestamp <= 0 ||
        opening === null || high === null || low === null || close === null ||
        volume === null || opening <= 0 || high <= 0 || low <= 0 ||
        close <= 0 || volume <= 0) continue;
    if (low > Math.min(opening, close) || high < Math.max(opening, close) || high < low) continue;

    const parts = Object.fromEntries(
      dateFormatter.formatToParts(new Date(timestamp * 1000))
        .filter(part => part.type !== "literal")
        .map(part => [part.type, part.value])
    );
    const date = Number(parts.year + parts.month + parts.day);
    if (!isValidDate(date)) continue;

    const reportedValue = toNumber(values[index]);
    byDate.set(date, {
      dEven: date,
      priceFirst: opening,
      priceMax: high,
      priceMin: low,
      pClosing: close,
      // Bourse View adjusted candles are already adjusted. Zero deliberately
      // prevents the TSETMC-specific previous-close adjustment being applied.
      priceYesterday: 0,
      qTotTran5J: volume,
      qTotCap: reportedValue !== null && reportedValue > 0 ? reportedValue : close * volume
    });
  }

  const normalised = [...byDate.values()].sort((a, b) => a.dEven - b.dEven);
  const maxRows = Math.max(120, Math.min(500, Number(limit) || 500));
  const selected = normalised.slice(-maxRows);
  return {
    rows: selected,
    reason: selected.length ? null : "NO_VALID_BOURSE_VIEW_DAILY_CANDLES",
    source_row_count: length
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
