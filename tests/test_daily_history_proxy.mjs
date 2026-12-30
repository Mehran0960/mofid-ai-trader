import assert from "node:assert/strict";
import {normalizeClosingPriceDailyRows, normalizeLegacyTradeHistoryText, normalizeBourseViewDailyHistory} from "../cloudflare/mofid-market-monitor/daily-history-proxy.mjs";

const good = {
  closingPriceDaily: [
    {dEven:20261219,priceFirst:1000,priceMax:1050,priceMin:990,pClosing:1040,priceYesterday:995,qTotTran5J:100,qTotCap:104000},
    {dEven:20261220,priceFirst:1040,priceMax:1080,priceMin:1030,pClosing:1070,priceYesterday:1040,qTotTran5J:120,qTotCap:128400},
    {dEven:20261220,priceFirst:1040,priceMax:1080,priceMin:1030,pClosing:1072,priceYesterday:1040,qTotTran5J:125,qTotCap:134000},
    {dEven:20261221,priceFirst:0,priceMax:0,priceMin:0,pClosing:1080,priceYesterday:1072,qTotTran5J:130,qTotCap:140400},
    {dEven:20261340,priceFirst:1000,priceMax:1100,priceMin:900,pClosing:1000,qTotTran5J:10,qTotCap:10000},
    {dEven:20261222,priceFirst:1000,priceMax:900,priceMin:950,pClosing:1000,qTotTran5J:10,qTotCap:10000},
    {dEven:20261223,priceFirst:1000,priceMax:1100,priceMin:900,pClosing:1000,qTotTran5J:0,qTotCap:0}
  ]
};
const parsed = normalizeClosingPriceDailyRows(good);
assert.equal(parsed.rows.length,3);
assert.equal(parsed.rows[0].dEven,20261219);
assert.equal(parsed.rows[1].pClosing,1072); // last record wins for duplicate date
assert.equal(parsed.rows[2].priceFirst,1080); // safe OHLC fallback to close
assert.equal(parsed.rows[2].priceMax,1080);
assert.equal(parsed.rows[2].priceMin,1080);
assert.equal(parsed.rows[2].qTotCap,140400);
assert.equal(normalizeClosingPriceDailyRows({}).reason,"CLOSING_PRICE_DAILY_ARRAY_MISSING");
assert.equal(normalizeClosingPriceDailyRows({closingPriceDaily:[]}).reason,"NO_VALID_DAILY_OHLCV_ROWS");
console.log("DAILY_HISTORY_PROXY_NORMALISATION_OK");


const legacyText = [
  "20261219@1050@990@1040@1045@1000@995@104000@100@10",
  "20261220@1080@1030@1072@1075@1040@1040@134000@125@12",
  "20261220@1080@1030@1072@1075@1040@1040@134000@125@12",
  "20261340@100@90@95@96@92@90@9000@100@2"
].join(";");
const legacy = normalizeLegacyTradeHistoryText(legacyText);
assert.equal(legacy.rows.length,2);
assert.equal(legacy.rows[0].dEven,20261219);
assert.equal(legacy.rows[1].pClosing,1072);
assert.equal(legacy.rows[1].qTotTran5J,125);
assert.equal(normalizeLegacyTradeHistoryText("bad;row").reason,"LEGACY_HISTORY_SCHEMA_INVALID");
console.log("LEGACY_TSETMC_HISTORY_NORMALISATION_OK");


const bourseHistory = normalizeBourseViewDailyHistory({
  s: "ok",
  t: [
    Math.floor(Date.UTC(2026, 11, 29, 10, 0, 0) / 1000),
    Math.floor(Date.UTC(2026, 11, 30, 10, 0, 0) / 1000),
    Math.floor(Date.UTC(2026, 11, 30, 10, 0, 0) / 1000)
  ],
  o: [100, 110, 111],
  h: [105, 115, 116],
  l: [98, 108, 109],
  c: [104, 113, 114],
  v: [1000, 1200, 1300],
  val: [104000, 135600, 148200]
});
assert.equal(bourseHistory.rows.length, 2);
assert.equal(bourseHistory.rows[0].dEven, 20261229);
assert.equal(bourseHistory.rows[1].pClosing, 114); // last record wins for duplicate date
assert.equal(bourseHistory.rows[1].priceYesterday, 0); // already adjusted by the source
assert.equal(bourseHistory.rows[1].qTotTran5J, 1300);
assert.equal(bourseHistory.rows[1].qTotCap, 148200);
assert.equal(
  normalizeBourseViewDailyHistory({s: "no_data", t: [], o: [], h: [], l: [], c: [], v: []}).reason,
  "BOURSE_VIEW_HISTORY_NOT_OK"
);
console.log("BOURSE_VIEW_ADJUSTED_DAILY_HISTORY_NORMALISATION_OK");
