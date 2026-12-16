export const MAX_DATA_AGE_SECONDS = 300;
export const MAX_HTTP_DATE_AGE_SECONDS = 180;
const SESSION_START_SECONDS = 8 * 3600 + 45 * 60;
const SESSION_END_SECONDS = 12 * 3600 + 35 * 60;
const MAX_FUTURE_SKEW_SECONDS = 30;

export function hEvenToSeconds(value) {
  const time = Math.trunc(Number(value));
  if (!Number.isFinite(time) || time < 0) return null;
  const hours = Math.floor(time / 10000);
  const minutes = Math.floor((time % 10000) / 100);
  const seconds = time % 100;
  if (hours > 23 || minutes > 59 || seconds > 59) return null;
  return hours * 3600 + minutes * 60 + seconds;
}

export function tehranTradeDateFromHttpDateHeader(value) {
  if (typeof value !== "string" || !value.trim()) return null;
  const timestamp = Date.parse(value);
  if (!Number.isFinite(timestamp)) return null;
  const parts = new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Tehran",
    year: "numeric",
    month: "2-digit",
    day: "2-digit"
  }).formatToParts(new Date(timestamp));
  const values = {};
  for (const part of parts) {
    if (part.type !== "literal") values[part.type] = part.value;
  }
  if (!values.year || !values.month || !values.day) return null;
  return Number(values.year + values.month + values.day);
}

export function classifyTsetmcEvent(row, clock, source = {}) {
  const rawDate = row && row.dEven;
  const parsedDate = Number(rawDate);
  const explicitDate = Number.isInteger(parsedDate) && parsedDate >= 20100101;
  const zeroDateSentinel = rawDate === 0 || rawDate === "0";

  if (!explicitDate && !zeroDateSentinel) {
    return { eligible: false, reason: "INVALID_OR_MISSING_EVENT_DATE" };
  }
  if (!clock || !clock.dayAllowed || !clock.sessionAllowed) {
    return { eligible: false, reason: "OUTSIDE_TEHRAN_EQUITY_SESSION" };
  }

  let eventDate = parsedDate;
  let dateMode = "EXPLICIT";
  if (explicitDate) {
    if (parsedDate !== clock.tradeDate) {
      return { eligible: false, reason: "WRONG_OR_PRIOR_TRADE_DATE" };
    }
  } else {
    // TSETMC's live MarketWatch response can use dEven=0 as a sentinel.
    // Infer today's date only when the upstream HTTP Date header independently
    // confirms the current Tehran date and is itself recent.
    if (source.sourceTradeDate !== clock.tradeDate) {
      return { eligible: false, reason: "HTTP_DATE_NOT_CURRENT_FOR_D_EVEN_ZERO" };
    }
    const sourceAge = Number(source.sourceAgeSeconds);
    if (!Number.isFinite(sourceAge) || sourceAge < 0 || sourceAge > MAX_HTTP_DATE_AGE_SECONDS) {
      return { eligible: false, reason: "HTTP_DATE_MISSING_OR_STALE_FOR_D_EVEN_ZERO" };
    }
    eventDate = clock.tradeDate;
    dateMode = "INFERRED_FROM_CURRENT_HTTP_DATE";
  }

  const eventSeconds = hEvenToSeconds(row && row.hEven);
  if (eventSeconds === null) {
    return { eligible: false, reason: "MISSING_OR_INVALID_EVENT_TIME", eventDate, dateMode };
  }
  if (eventSeconds < SESSION_START_SECONDS || eventSeconds > SESSION_END_SECONDS) {
    return { eligible: false, reason: "EVENT_TIME_OUTSIDE_TEHRAN_EQUITY_SESSION", eventDate, dateMode, eventSeconds };
  }

  const ageSeconds = clock.seconds - eventSeconds;
  if (ageSeconds < -MAX_FUTURE_SKEW_SECONDS) {
    return { eligible: false, reason: "FUTURE_EVENT_TIME", eventDate, dateMode, eventSeconds, ageSeconds };
  }
  if (ageSeconds > MAX_DATA_AGE_SECONDS) {
    return { eligible: false, reason: "STALE_EVENT_OVER_AGE_LIMIT", eventDate, dateMode, eventSeconds, ageSeconds };
  }

  return {
    eligible: true,
    eventDate,
    eventTime: Math.trunc(Number(row.hEven)),
    eventSeconds,
    ageSeconds,
    dateMode
  };
}
