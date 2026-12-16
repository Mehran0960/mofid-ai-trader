import assert from "node:assert/strict";
import {
  MAX_DATA_AGE_SECONDS,
  classifyTsetmcEvent,
  normalizeMarketWatchRow,
  hEvenToSeconds,
  tehranTradeDateFromHttpDateHeader
} from "../cloudflare/mofid-market-monitor/market-watch-freshness.mjs";

const tradeDate = 20261216;
const clock = {
  tradeDate,
  seconds: 10 * 3600 + 5 * 60,
  dayAllowed: true,
  sessionAllowed: true
};

assert.equal(MAX_DATA_AGE_SECONDS, 300);

const compactQuote = normalizeMarketWatchRow({
  lva: "فولاد",
  lvc: "فولاد مبارکه",
  pdv: 182400,
  pDrCotVal: 0,
  pcl: 182400,
  pClosing: 0,
  pf: 180000,
  pmx: 182400,
  pmn: 178000,
  py: 177100,
  pcpc: 5300,
  qtj: 1289915,
  qTotTran5J: 0,
  qtc: 235280496000,
  qTotCap: 0,
  ztt: 351,
  zTotTran: 0,
  flow: 1
});
assert.deepEqual(compactQuote, {
  symbol: "فولاد",
  name: "فولاد مبارکه",
  last: 182400,
  close: 182400,
  open: 180000,
  high: 182400,
  low: 178000,
  previousClose: 177100,
  changePct: (182400 / 177100 - 1) * 100,
  volume: 1289915,
  value: 235280496000,
  trades: 351,
  flow: 1
});

const legacyQuote = normalizeMarketWatchRow({
  lVal18AFC: "فملی",
  lVal30: "ملی صنایع مس ایران",
  pDrCotVal: 12345,
  pClosing: 12300,
  pFirst: 12200,
  pMax: 12400,
  pMin: 12100,
  py: 12000,
  pcpc: 345,
  qTotTran5J: 1000,
  qTotCap: 12345000,
  zTotTran: 12,
  flow: 1
});
assert.equal(legacyQuote.symbol, "فملی");
assert.equal(legacyQuote.name, "ملی صنایع مس ایران");
assert.equal(legacyQuote.last, 12345);
assert.equal(legacyQuote.close, 12300);
assert.equal(legacyQuote.volume, 1000);
assert.equal(legacyQuote.value, 12345000);
assert.equal(legacyQuote.trades, 12);
assert.equal(hEvenToSeconds(100400), 10 * 3600 + 4 * 60);
assert.equal(hEvenToSeconds(126099), null);
assert.equal(tehranTradeDateFromHttpDateHeader("Wed, 16 Dec 2026 06:35:00 GMT"), tradeDate);
assert.equal(tehranTradeDateFromHttpDateHeader("not a date"), null);

const inferred = classifyTsetmcEvent(
  { dEven: 0, hEven: 100400 },
  clock,
  { sourceTradeDate: tradeDate, sourceAgeSeconds: 2 }
);
assert.equal(inferred.eligible, true);
assert.equal(inferred.eventDate, tradeDate);
assert.equal(inferred.dateMode, "INFERRED_FROM_CURRENT_HTTP_DATE");

const stringSentinel = classifyTsetmcEvent(
  { dEven: "0", hEven: 100450 },
  clock,
  { sourceTradeDate: tradeDate, sourceAgeSeconds: 2 }
);
assert.equal(stringSentinel.eligible, true);

assert.equal(
  classifyTsetmcEvent({ dEven: 0, hEven: 100400 }, clock, {}).reason,
  "HTTP_DATE_NOT_CURRENT_FOR_D_EVEN_ZERO"
);
assert.equal(
  classifyTsetmcEvent(
    { dEven: 0, hEven: 100400 },
    clock,
    { sourceTradeDate: tradeDate - 1, sourceAgeSeconds: 2 }
  ).eligible,
  false
);
assert.equal(
  classifyTsetmcEvent(
    { dEven: 0, hEven: 100400 },
    clock,
    { sourceTradeDate: tradeDate, sourceAgeSeconds: 181 }
  ).reason,
  "HTTP_DATE_MISSING_OR_STALE_FOR_D_EVEN_ZERO"
);

const explicit = classifyTsetmcEvent({ dEven: tradeDate, hEven: 100400 }, clock);
assert.equal(explicit.eligible, true);
assert.equal(explicit.dateMode, "EXPLICIT");
assert.equal(
  classifyTsetmcEvent({ dEven: tradeDate - 1, hEven: 100400 }, clock).reason,
  "WRONG_OR_PRIOR_TRADE_DATE"
);
assert.equal(
  classifyTsetmcEvent(
    { dEven: 0, hEven: 95500 },
    clock,
    { sourceTradeDate: tradeDate, sourceAgeSeconds: 1 }
  ).reason,
  "STALE_EVENT_OVER_AGE_LIMIT"
);
assert.equal(
  classifyTsetmcEvent(
    { dEven: 0, hEven: 100600 },
    clock,
    { sourceTradeDate: tradeDate, sourceAgeSeconds: 1 }
  ).reason,
  "FUTURE_EVENT_TIME"
);
assert.equal(
  classifyTsetmcEvent(
    { dEven: 0, hEven: 123600 },
    clock,
    { sourceTradeDate: tradeDate, sourceAgeSeconds: 1 }
  ).reason,
  "EVENT_TIME_OUTSIDE_TEHRAN_EQUITY_SESSION"
);
assert.equal(
  classifyTsetmcEvent(
    { dEven: 0, hEven: 100400 },
    { ...clock, dayAllowed: false },
    { sourceTradeDate: tradeDate, sourceAgeSeconds: 1 }
  ).reason,
  "OUTSIDE_TEHRAN_EQUITY_SESSION"
);

console.log("MOFID_TSETMC_D_EVEN_ZERO_FRESHNESS_TESTS_OK");
