import { MAX_DATA_AGE_SECONDS, classifyTsetmcEvent, normalizeMarketWatchRow, tehranTradeDateFromHttpDateHeader } from "./market-watch-freshness.mjs";
import { normalizeClosingPriceDailyRows } from "./daily-history-proxy.mjs";
import { normalizeBourseViewDailyHistory } from "./daily-history-proxy.mjs";

const API_URLS = [
  "https://cdn.tsetmc.com/api/ClosingPrice/GetMarketWatch",
  "https://cdn10.tsetmc.com/api/ClosingPrice/GetMarketWatch"
];
const USER_AGENT = "mofid-equity-shadow/1.0";
const MAX_SYMBOLS = 50;
const RETENTION_DAYS = 30;
const REQUEST_TIMEOUT_MS = 12000;
const INSERT_SQL = "INSERT INTO market_snapshots (snapshot_slot_ms,captured_at_ms,trade_date,event_time,ins_code,symbol,instrument_name,flow,close_price,last_price,open_price,high_price,low_price,previous_close,change_pct,traded_volume,traded_value,trade_count,is_closed) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(snapshot_slot_ms,ins_code) DO UPDATE SET captured_at_ms=excluded.captured_at_ms,trade_date=excluded.trade_date,event_time=excluded.event_time,symbol=excluded.symbol,instrument_name=excluded.instrument_name,flow=excluded.flow,close_price=excluded.close_price,last_price=excluded.last_price,open_price=excluded.open_price,high_price=excluded.high_price,low_price=excluded.low_price,previous_close=excluded.previous_close,change_pct=excluded.change_pct,traded_volume=excluded.traded_volume,traded_value=excluded.traded_value,trade_count=excluded.trade_count,is_closed=excluded.is_closed";

function response(payload, status) {
  return new Response(JSON.stringify(payload), {
    status: status || 200,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": "no-store",
      "access-control-allow-origin": "*",
      "access-control-allow-methods": "GET,POST,OPTIONS",
      "access-control-allow-headers": "content-type"
    }
  });
}

function tehranClock(date) {
  const values = {};
  const parts = new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Tehran",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    weekday: "short",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23"
  }).formatToParts(date);
  for (const part of parts) {
    if (part.type !== "literal") values[part.type] = part.value;
  }
  const time = values.hour + ":" + values.minute + ":" + values.second;
  const tradeDate = Number(values.year + values.month + values.day);
  const seconds = Number(values.hour) * 3600 + Number(values.minute) * 60 + Number(values.second);
  const minutes = Number(values.hour) * 60 + Number(values.minute);
  const weekday = values.weekday;
  const dayAllowed = ["Sat", "Sun", "Mon", "Tue", "Wed"].includes(weekday);
  const sessionAllowed = minutes >= 8 * 60 + 45 && minutes <= 12 * 60 + 35;
  return { date: values.year + "-" + values.month + "-" + values.day, tradeDate, time, seconds, weekday, dayAllowed, sessionAllowed };
}

function numeric(value) {
  if (value === null || value === undefined || value === "") return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

function safeCode(value) {
  const text = String(value ?? "").trim();
  return /^\d{5,24}$/.test(text) ? text : null;
}

async function logRun(env, values) {
  await env.DB.prepare(
    "INSERT OR REPLACE INTO monitor_runs (run_id,started_at_ms,tehran_date,tehran_time,status,http_status,source_rows,selected_rows,max_event_time,max_event_date,freshness_seconds,note_code) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)"
  ).bind(
    values.runId,
    values.startedAt,
    values.tehranDate,
    values.tehranTime,
    values.status,
    values.httpStatus ?? null,
    values.sourceRows ?? 0,
    values.selectedRows ?? 0,
    values.maxEventTime ?? null,
    values.maxEventDate ?? null,
    values.freshnessSeconds ?? null,
    values.noteCode ?? null
  ).run();
}

async function saveSnapshots(env, rows, nowMs) {
  const slot = Math.floor(nowMs / 60000) * 60000;
  const statements = rows.map((row) => env.DB.prepare(INSERT_SQL).bind(
    slot,
    nowMs,
    row.eventDate,
    row.eventTime,
    row.insCode,
    row.symbol,
    row.name,
    row.flow,
    row.close,
    row.last,
    row.open,
    row.high,
    row.low,
    row.previousClose,
    row.changePct,
    row.volume,
    row.value,
    row.trades,
    row.isClosed
  ));
  const batchSize = 40;
  for (let offset = 0; offset < statements.length; offset += batchSize) {
    await env.DB.batch(statements.slice(offset, offset + batchSize));
  }
  return { slot, count: statements.length };
}


async function fetchMarketOverview(clock) {
  try {
    const upstream = await fetch("https://cdn.tsetmc.com/api/MarketData/GetMarketOverview/0", {
      method: "GET",
      headers: {
        "user-agent": USER_AGENT,
        "accept": "application/json,text/plain,*/*",
        "referer": "https://www.tsetmc.com/"
      },
      redirect: "manual",
      signal: AbortSignal.timeout(8000)
    });
    if (!upstream.ok) return null;
    const payload = await upstream.json();
    const overview = payload && payload.marketOverview;
    if (!overview || typeof overview !== "object") return null;
    const eventDate = Number(overview.marketActivityDEven ?? overview.lastDataDEven ?? 0);
    const eventTime = Number(overview.marketActivityHEven ?? overview.lastDataHEven);
    const dateHeader = upstream.headers.get("date");
    const headerMs = dateHeader ? Date.parse(dateHeader) : NaN;
    const freshness = classifyTsetmcEvent(
      { dEven: eventDate, hEven: eventTime },
      clock,
      {
        sourceTradeDate: tehranTradeDateFromHttpDateHeader(dateHeader),
        sourceAgeSeconds: Number.isFinite(headerMs) ? Math.abs(Date.now() - headerMs) / 1000 : null
      }
    );
    if (!freshness.eligible) return null;
    return {
      indexValue: numeric(overview.indexLastValue),
      indexChange: numeric(overview.indexChange),
      equalWeightedIndexValue: numeric(overview.indexEqualWeightedLastValue),
      equalWeightedIndexChange: numeric(overview.indexEqualWeightedChange),
      marketState: String(overview.marketState ?? "").slice(0, 40),
      marketStateTitle: String(overview.marketStateTitle ?? "").slice(0, 120),
      eventDate: freshness.eventDate,
      eventTime: freshness.eventTime,
      fresh: 1
    };
  } catch {
    // Market overview is supplemental; the breadth context below does not depend on it.
    return null;
  }
}

async function saveMarketContext(env, values) {
  const slot = Math.floor(values.capturedAtMs / 60000) * 60000;
  await env.DB.prepare(
    "INSERT INTO market_context (snapshot_slot_ms,captured_at_ms,trade_date,event_time,source_rows,valid_rows,advancers,decliners,unchanged,advance_ratio,total_traded_value,index_value,index_change,equal_weighted_index_value,equal_weighted_index_change,market_state,market_state_title,overview_event_date,overview_event_time,market_overview_fresh) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(snapshot_slot_ms) DO UPDATE SET captured_at_ms=excluded.captured_at_ms,trade_date=excluded.trade_date,event_time=excluded.event_time,source_rows=excluded.source_rows,valid_rows=excluded.valid_rows,advancers=excluded.advancers,decliners=excluded.decliners,unchanged=excluded.unchanged,advance_ratio=excluded.advance_ratio,total_traded_value=excluded.total_traded_value,index_value=excluded.index_value,index_change=excluded.index_change,equal_weighted_index_value=excluded.equal_weighted_index_value,equal_weighted_index_change=excluded.equal_weighted_index_change,market_state=excluded.market_state,market_state_title=excluded.market_state_title,overview_event_date=excluded.overview_event_date,overview_event_time=excluded.overview_event_time,market_overview_fresh=excluded.market_overview_fresh"
  ).bind(
    slot,
    values.capturedAtMs,
    values.tradeDate,
    values.eventTime,
    values.sourceRows,
    values.validRows,
    values.advancers,
    values.decliners,
    values.unchanged,
    values.advanceRatio,
    values.totalTradedValue,
    values.overview?.indexValue ?? null,
    values.overview?.indexChange ?? null,
    values.overview?.equalWeightedIndexValue ?? null,
    values.overview?.equalWeightedIndexChange ?? null,
    values.overview?.marketState ?? null,
    values.overview?.marketStateTitle ?? null,
    values.overview?.eventDate ?? null,
    values.overview?.eventTime ?? null,
    values.overview?.fresh ?? 0
  ).run();
}

async function collectMarketWatch(env, startedAt) {
  const clock = tehranClock(new Date(startedAt));
  const runId = String(startedAt);
  if (!clock.dayAllowed || !clock.sessionAllowed) {
    await logRun(env, {
      runId, startedAt, tehranDate: clock.date, tehranTime: clock.time,
      status: "SKIPPED", noteCode: "OUTSIDE_TEHRAN_EQUITY_SESSION"
    });
    return;
  }

  const params = new URLSearchParams();
  params.set("market", "0");
  params.set("industrialGroup", "");
  for (let index = 0; index < 9; index++) params.set("paperTypes[" + index + "]", String(index + 1));
  params.set("showTraded", "false");
  params.set("withBestLimits", "false");
  params.set("hEven", "0");
  params.set("RefID", "0");

  let raw = null;
  let httpStatus = null;
  let selectedSourceHost = null;
  let latestObservedDate = 0;
  let observedCurrentDayRows = 0;
  let lastFailureCode = "NO_UPSTREAM_RESPONSE";
  const sourceCandidates = [];

  // The primary CDN can be unreachable from some Worker egress regions.
  // Try the documented mirror too, then select the response with the strongest
  // same-session timestamp/row coverage. Do not accept yesterday's quotes.
  for (const apiUrl of API_URLS) {
    try {
      const upstream = await fetch(apiUrl + "?" + params.toString(), {
        method: "GET",
        headers: {
          "user-agent": USER_AGENT,
          "accept": "application/json,text/plain,*/*",
          "referer": "https://www.tsetmc.com/",
          "cache-control": "no-cache",
          "pragma": "no-cache"
        },
        redirect: "manual",
        signal: AbortSignal.timeout(Math.min(REQUEST_TIMEOUT_MS, 8000))
      });
      httpStatus = upstream.status;
      if (!upstream.ok) {
        lastFailureCode = "HTTP_" + String(upstream.status);
        continue;
      }

      const payload = await upstream.json();
      const candidateRows = payload && Array.isArray(payload.marketwatch)
        ? payload.marketwatch
        : null;
      if (!candidateRows) {
        lastFailureCode = "MARKETWATCH_SCHEMA_MISSING";
        continue;
      }

      const dateHeader = upstream.headers.get("date");
      const headerMs = dateHeader ? Date.parse(dateHeader) : NaN;
      const sourceTradeDate = tehranTradeDateFromHttpDateHeader(dateHeader);
      const sourceAgeSeconds = Number.isFinite(headerMs)
        ? Math.abs(startedAt - headerMs) / 1000
        : null;
      let currentRows = 0;
      let inferredDateRows = 0;
      let maxCurrentEventSeconds = -1;
      let candidateLatestDate = 0;
      for (const row of candidateRows) {
        const eventDate = Number(row?.dEven);
        if (Number.isInteger(eventDate) && eventDate >= 20100101) {
          candidateLatestDate = Math.max(candidateLatestDate, eventDate);
        }
        const freshness = classifyTsetmcEvent(row, clock, { sourceTradeDate, sourceAgeSeconds });
        if (freshness.eligible) {
          currentRows++;
          if (freshness.dateMode === "INFERRED_FROM_CURRENT_HTTP_DATE") inferredDateRows++;
          if (freshness.eventSeconds > maxCurrentEventSeconds) {
            maxCurrentEventSeconds = freshness.eventSeconds;
          }
        }
      }

      sourceCandidates.push({
        rows: candidateRows,
        host: new URL(apiUrl).hostname,
        httpStatus: upstream.status,
        currentRows,
        inferredDateRows,
        sourceTradeDate,
        sourceAgeSeconds,
        maxCurrentEventSeconds,
        latestObservedDate: candidateLatestDate
      });
      if (currentRows >= 25) break;
      lastFailureCode = "NO_CURRENT_SESSION_ROWS_" + String(candidateLatestDate || "NONE");
    } catch (error) {
      const errorName = String(error?.name || "ERROR")
        .replace(/[^A-Z0-9_]/gi, "")
        .slice(0, 24) || "ERROR";
      lastFailureCode = "FETCH_" + errorName;
    }
  }

  sourceCandidates.sort((a, b) =>
    (b.currentRows >= 25 ? 1 : 0) - (a.currentRows >= 25 ? 1 : 0) ||
    b.currentRows - a.currentRows ||
    b.maxCurrentEventSeconds - a.maxCurrentEventSeconds ||
    b.rows.length - a.rows.length
  );
  const chosenSource = sourceCandidates[0];
  if (chosenSource) {
    raw = chosenSource.rows;
    httpStatus = chosenSource.httpStatus;
    selectedSourceHost = chosenSource.host;
    latestObservedDate = chosenSource.latestObservedDate;
    observedCurrentDayRows = chosenSource.currentRows;
    if (chosenSource.currentRows < 25) {
      let webgwDiagnostic = "WEBGW_NOT_TESTED";
      let webgwHttpStatus = null;
      let webgwRows = 0;
      try {
        const webgwResponse = await fetch("https://webgw.tse.ir/InstrumentProvider/api/v1/MarketWatch/MarketWatchCash/fa", {
          method: "GET",
          headers: {
            "user-agent": USER_AGENT,
            "accept": "application/json,text/plain,*/*",
            "referer": "https://www.tse.ir/"
          },
          redirect: "manual",
          signal: AbortSignal.timeout(6000)
        });
        webgwHttpStatus = webgwResponse.status;
        if (!webgwResponse.ok) {
          webgwDiagnostic = "WEBGW_HTTP_" + String(webgwResponse.status);
        } else {
          const webgwPayload = await webgwResponse.json();
          let items = [];
          if (webgwPayload && Array.isArray(webgwPayload.Items)) {
            items = webgwPayload.Items;
          } else if (webgwPayload && Array.isArray(webgwPayload.items)) {
            items = webgwPayload.items;
          }
          webgwRows = items.length;
          const sample = items[0] && typeof items[0] === "object" ? items[0] : {};
          const hintKeys = Object.keys(sample).filter(function(key) {
            const lower = key.toLowerCase();
            return lower.indexOf("price") >= 0 || lower.indexOf("volume") >= 0 ||
              lower.indexOf("trade") >= 0 || lower.indexOf("state") >= 0 ||
              lower.indexOf("instrument") >= 0 || lower.indexOf("date") >= 0 ||
              lower.indexOf("time") >= 0 || lower.indexOf("isin") >= 0;
          }).slice(0, 7);
          webgwDiagnostic = "WEBGW_OK_" + String(webgwRows) +
            "_FIELDS_" + (hintKeys.join(",") || "NO_QUOTE_FIELDS");
        }
      } catch (error) {
        const errorName = String(error && error.name ? error.name : "ERROR").slice(0, 20);
        webgwDiagnostic = "WEBGW_FETCH_" + errorName;
      }
      await logRun(env, {
        runId, startedAt, tehranDate: clock.date, tehranTime: clock.time,
        status: "STALE_DATA",
        httpStatus: webgwHttpStatus === null ? httpStatus : webgwHttpStatus,
        sourceRows: webgwRows,
        noteCode: ("TSETMC_NO_CURRENT_DAY_WEBGW_" + webgwDiagnostic).slice(0, 96)
      });
      console.warn(JSON.stringify({
        event: "official_tse_gateway_probe",
        tehranDate: clock.date,
        tehranTime: clock.time,
        result: webgwDiagnostic
      }));
      return;
    }
  } else {
    let webgwDiagnostic = "WEBGW_NOT_TESTED";
    let webgwHttpStatus = null;
    let webgwRows = 0;
    try {
      const webgwResponse = await fetch("https://webgw.tse.ir/InstrumentProvider/api/v1/MarketWatch/MarketWatchCash/fa", {
        method: "GET",
        headers: {
          "user-agent": USER_AGENT,
          "accept": "application/json,text/plain,*/*",
          "referer": "https://www.tse.ir/"
        },
        redirect: "manual",
        signal: AbortSignal.timeout(6000)
      });
      webgwHttpStatus = webgwResponse.status;
      if (!webgwResponse.ok) {
        webgwDiagnostic = "WEBGW_HTTP_" + String(webgwResponse.status);
      } else {
        const webgwPayload = await webgwResponse.json();
        let items = [];
        if (webgwPayload && Array.isArray(webgwPayload.Items)) {
          items = webgwPayload.Items;
        } else if (webgwPayload && Array.isArray(webgwPayload.items)) {
          items = webgwPayload.items;
        }
        webgwRows = items.length;
        const sample = items[0] && typeof items[0] === "object" ? items[0] : {};
        const hintKeys = Object.keys(sample).filter(function(key) {
          const lower = key.toLowerCase();
          return lower.indexOf("price") >= 0 || lower.indexOf("volume") >= 0 ||
            lower.indexOf("trade") >= 0 || lower.indexOf("state") >= 0 ||
            lower.indexOf("instrument") >= 0 || lower.indexOf("date") >= 0 ||
            lower.indexOf("time") >= 0 || lower.indexOf("isin") >= 0;
        }).slice(0, 7);
        webgwDiagnostic = "WEBGW_OK_" + String(webgwRows) +
          "_FIELDS_" + (hintKeys.join(",") || "NO_QUOTE_FIELDS");
      }
    } catch (error) {
      const errorName = String(error && error.name ? error.name : "ERROR").slice(0, 20);
      webgwDiagnostic = "WEBGW_FETCH_" + errorName;
    }
    await logRun(env, {
      runId, startedAt, tehranDate: clock.date, tehranTime: clock.time,
      status: "SOURCE_ERROR",
      httpStatus: webgwHttpStatus === null ? httpStatus : webgwHttpStatus,
      sourceRows: webgwRows,
      noteCode: ("UPSTREAM_" + lastFailureCode + "_" + webgwDiagnostic).slice(0, 96)
    });
    console.warn(JSON.stringify({
      event: "market_sources_unavailable",
      tehranDate: clock.date,
      tehranTime: clock.time,
      cdnReason: lastFailureCode,
      webgwDiagnostic: webgwDiagnostic
    }));
    return;
  }

  if (!raw || raw.length < 50) {
    await logRun(env, {
      runId, startedAt, tehranDate: clock.date, tehranTime: clock.time,
      status: "SCHEMA_ERROR", httpStatus, sourceRows: raw?.length || 0,
      noteCode: "MARKETWATCH_ROWS_MISSING_OR_TOO_FEW"
    });
    return;
  }

  let maxEventSeconds = -1;
  let maxEventTime = null;
  let maxEventDate = null;
  let sameDayRows = 0;
  let inferredDateRows = 0;
  for (const row of raw) {
    const freshness = classifyTsetmcEvent(row, clock, chosenSource);
    if (freshness.eligible) {
      sameDayRows++;
      if (freshness.dateMode === "INFERRED_FROM_CURRENT_HTTP_DATE") inferredDateRows++;
      if (freshness.eventSeconds > maxEventSeconds) {
        maxEventSeconds = freshness.eventSeconds;
        maxEventTime = freshness.eventTime;
        maxEventDate = freshness.eventDate;
      }
    }
  }

  if (sameDayRows < 25 || maxEventSeconds < 0) {
    const sampleRow = raw[0] && typeof raw[0] === "object" ? raw[0] : {};
    const dateFieldDetails = Array.isArray(sampleRow)
      ? ("ARRAY_ROW_LENGTH_" + String(sampleRow.length))
      : Object.keys(sampleRow)
          .filter((key) => /(date|even|time)/i.test(key))
          .slice(0, 8)
          .map((key) => key + ":" + String(sampleRow[key] ?? "").slice(0, 14))
          .join(",");
    const schemaHint = dateFieldDetails ||
      Object.keys(sampleRow).slice(0, 10).join(",");
    await logRun(env, {
      runId, startedAt, tehranDate: clock.date, tehranTime: clock.time,
      status: "STALE_DATA", httpStatus, sourceRows: raw.length,
      noteCode: ("NO_CURRENT_ROWS_HTTP_DATE_" +
        String(chosenSource?.sourceTradeDate || "MISSING") + "_AGE_" +
        String(chosenSource?.sourceAgeSeconds === null ? "UNKNOWN" : Math.round(chosenSource.sourceAgeSeconds)) +
        "_ROWS_" + String(observedCurrentDayRows) + "_FIELDS_" + schemaHint).slice(0, 96)
    });
    console.warn(JSON.stringify({
      event: "market_source_date_schema_mismatch",
      sourceHost: selectedSourceHost,
      sourceRows: raw.length,
      dateFieldHint: schemaHint.slice(0, 160)
    }));
    return;
  }

  const ageSeconds = clock.seconds - maxEventSeconds;
  if (ageSeconds < -30 || ageSeconds > MAX_DATA_AGE_SECONDS) {
    await logRun(env, {
      runId, startedAt, tehranDate: clock.date, tehranTime: clock.time,
      status: "STALE_DATA", httpStatus, sourceRows: raw.length,
      maxEventTime, maxEventDate, freshnessSeconds: ageSeconds,
      noteCode: "EVENT_TIME_OUTSIDE_FRESHNESS_WINDOW"
    });
    return;
  }

  const normalised = [];
  for (const row of raw) {
    const insCode = safeCode(row.insCode);
    const quote = normalizeMarketWatchRow(row);
    const symbol = quote.symbol;
    const last = quote.last;
    const close = quote.close;
    const value = quote.value;
    const volume = quote.volume;
    const trades = quote.trades;
    const freshness = classifyTsetmcEvent(row, clock, chosenSource);
    const eventDate = freshness.eventDate ?? null;
    const eventTime = freshness.eventTime ?? Number(row.hEven);
    const rowAgeSeconds = freshness.ageSeconds ?? null;
    const isClosed = row.iClose === true || Number(row.iClose) === 1;
    // A fresh market-wide timestamp does not make every instrument fresh.
    // dEven=0 is inferred only when the HTTP Date header independently confirms
    // today's Tehran date; each instrument still needs a fresh in-session hEven.
    if (!insCode || !symbol || last === null || last <= 0 ||
        close === null || close <= 0 || !freshness.eligible ||
        eventDate !== clock.tradeDate || rowAgeSeconds === null ||
        isClosed || (value ?? 0) <= 0 || (trades ?? 0) <= 0) continue;

    normalised.push({
      insCode,
      symbol,
      name: quote.name,
      flow: quote.flow,
      close,
      last,
      open: quote.open,
      high: quote.high,
      low: quote.low,
      previousClose: quote.previousClose,
      changePct: quote.changePct,
      volume,
      value,
      trades,
      eventDate,
      eventTime,
      freshnessSeconds: rowAgeSeconds,
      isClosed: 0
    });
  }

  if (normalised.length < 25) {
    await logRun(env, {
      runId, startedAt, tehranDate: clock.date, tehranTime: clock.time,
      status: "INSUFFICIENT_VALID_ROWS", httpStatus, sourceRows: raw.length,
      selectedRows: normalised.length, maxEventTime, maxEventDate,
      freshnessSeconds: ageSeconds, noteCode: "FEWER_THAN_25_FRESH_OPEN_TRADEABLE_ROWS"
    });
    return;
  }

  let advancers = 0;
  let decliners = 0;
  let unchanged = 0;
  let totalTradedValue = 0;
  for (const row of normalised) {
    totalTradedValue += row.value || 0;
    const previous = row.previousClose;
    if (previous === null || previous <= 0) continue;
    if (row.last > previous) advancers++;
    else if (row.last < previous) decliners++;
    else unchanged++;
  }
  const breadthCount = advancers + decliners + unchanged;
  const overview = await fetchMarketOverview(clock);
  await saveMarketContext(env, {
    capturedAtMs: startedAt,
    tradeDate: clock.tradeDate,
    eventTime: maxEventTime,
    sourceRows: raw.length,
    validRows: normalised.length,
    advancers,
    decliners,
    unchanged,
    advanceRatio: breadthCount > 0 ? advancers / breadthCount : 0,
    totalTradedValue,
    overview
  });

  normalised.sort((a, b) => (b.value || 0) - (a.value || 0));
  const selected = normalised.slice(0, MAX_SYMBOLS);
  const saved = await saveSnapshots(env, selected, startedAt);

  // Retain a rolling 14-calendar-day history; run cleanup once per hour.
  if (clock.time.slice(3, 5) === "00") {
    await cleanup(env);
  }

  await logRun(env, {
    runId, startedAt, tehranDate: clock.date, tehranTime: clock.time,
    status: "OK", httpStatus, sourceRows: raw.length,
    selectedRows: saved.count, maxEventTime, maxEventDate,
    freshnessSeconds: ageSeconds,
    noteCode: ("CURRENT_SESSION_DATA_STORED_" + (selectedSourceHost || "UNKNOWN") + "_" + (inferredDateRows ? "HTTP_DATE_INFERRED" : "EXPLICIT_DATE")).slice(0, 96)
  });

  console.info(JSON.stringify({
    event: "market_snapshot_saved",
    tehranDate: clock.date,
    tehranTime: clock.time,
    sourceRows: raw.length,
    validRows: normalised.length,
    storedRows: saved.count,
    freshnessSeconds: ageSeconds
  }));
}

async function cleanup(env) {
  const cutoff = Date.now() - RETENTION_DAYS * 86400000;
  await env.DB.batch([
    env.DB.prepare("DELETE FROM market_snapshots WHERE captured_at_ms < ?").bind(cutoff),
    env.DB.prepare("DELETE FROM market_context WHERE captured_at_ms < ?").bind(cutoff),
    env.DB.prepare("DELETE FROM monitor_runs WHERE started_at_ms < ?").bind(cutoff),
    env.DB.prepare("DELETE FROM risk_events WHERE event_at_ms < ?").bind(cutoff)
  ]);
}

export default {
  async scheduled(controller, env, ctx) {
    const startedAt = Number(controller?.scheduledTime) || Date.now();
    const clock = tehranClock(new Date(startedAt));
    const hour = Number(clock.time.slice(0, 2));
    const minute = Number(clock.time.slice(3, 5));

    // Reuse this existing five-minute trigger to drive the private cross-asset
    // worker. It performs full context collection every 15 minutes and only
    // lightweight headline refreshes on the intervening five-minute ticks.
    if (env.SHARED_MACRO && typeof env.SHARED_MACRO.fetch === "function") {
      ctx.waitUntil((async () => {
        try {
          const upstream = await env.SHARED_MACRO.fetch(new Request(
            "https://shared-internal/internal-schedule",
            {
              method: "POST",
              headers: {"x-scheduled-time": String(startedAt)}
            }
          ));
          if (!upstream.ok) {
            console.warn("SHARED_MACRO_DISPATCH_UNAVAILABLE", upstream.status);
          }
        } catch (error) {
          console.warn("SHARED_MACRO_DISPATCH_FAILED",
            String(error?.name || "NETWORK_ERROR").replace(/[^A-Z0-9_]/gi, "").slice(0, 24));
        }
      })());
    }

    // One small read-only Mofid session attempt per Tehran trading day.
    // The target Worker enforces a unique daily idempotency key.
    if (env.READONLY_BROKER && clock.dayAllowed && hour === 12 && minute >= 5 && minute < 21) {
      ctx.waitUntil((async () => {
        try {
          await env.READONLY_BROKER.fetch(new Request("https://internal/scheduled-readonly", {method:"POST"}));
        } catch { /* fail closed; market-data collection must continue */ }
      })());
    }

    // The five-minute cron now runs all day for global context, but Iran-market
    // polling remains restricted to its own Tehran session and trading days.
    if (clock.dayAllowed && clock.sessionAllowed) {
      ctx.waitUntil(collectMarketWatch(env, startedAt));
    }
  },

  async fetch(request, env) {
    if (request.method === "OPTIONS") return response({}, 204);

    const url = new URL(request.url);
    const path = url.pathname;

    if (path === "/refresh") {
      if (request.method !== "POST") return response({error: "METHOD_NOT_ALLOWED"}, 405);
      const startedAt = Date.now();
      const clock = tehranClock(new Date(startedAt));
      if (!clock.dayAllowed || !clock.sessionAllowed) {
        return response({accepted: false, code: "OUTSIDE_TEHRAN_EQUITY_SESSION", live_orders_enabled: false}, 409);
      }
      const lock = await env.DB.prepare(
        "UPDATE refresh_state SET last_started_ms=? WHERE id=1 AND last_started_ms<=?"
      ).bind(startedAt, startedAt - 55000).run();
      if (Number(lock?.meta?.changes || 0) !== 1) {
        return response({accepted: false, code: "RATE_LIMITED", live_orders_enabled: false}, 429);
      }
      await collectMarketWatch(env, startedAt);
      const run = await env.DB.prepare(
        "SELECT status,source_rows,selected_rows,max_event_time,max_event_date,freshness_seconds,note_code FROM monitor_runs WHERE run_id=?"
      ).bind(String(startedAt)).first();
      return response({accepted: true, run: run || null, live_orders_enabled: false});
    }

    if (request.method !== "GET") return response({error: "METHOD_NOT_ALLOWED"}, 405);

    // Keep the cross-asset Worker private (workers.dev disabled). Only this
    // validated, read-only context is exposed through the market monitor.
    if (path === "/shared-trading-context") {
      if (!env.SHARED_MACRO || typeof env.SHARED_MACRO.fetch !== "function") {
        return response({error: "SHARED_CONTEXT_BINDING_UNAVAILABLE", live_orders_enabled: false}, 503);
      }
      try {
        const upstream = await env.SHARED_MACRO.fetch(new Request(
          "https://shared-internal/trading-context",
          {method: "GET", headers: {accept: "application/json"}}
        ));
        if (!upstream.ok) {
          return response({
            error: "SHARED_CONTEXT_UPSTREAM_UNAVAILABLE",
            upstream_status: upstream.status,
            live_orders_enabled: false
          }, 503);
        }
        const payload = await upstream.json();
        if (
          !payload ||
          payload.schema_version !== 1 ||
          payload.service !== "mofid-cross-asset-watch" ||
          payload.purpose !== "SHARED_CROSS_ASSET_RESEARCH_CONTEXT_ONLY" ||
          !payload.decision_authority ||
          payload.decision_authority.buy_sell_instruction !== null ||
          payload.decision_authority.probability !== null ||
          payload.decision_authority.order_authorized !== false ||
          payload.decision_authority.live_orders_enabled !== false
        ) {
          return response({error: "SHARED_CONTEXT_SCHEMA_REJECTED", live_orders_enabled: false}, 502);
        }
        return response(payload, 200);
      } catch {
        return response({error: "SHARED_CONTEXT_PROXY_FAILED", live_orders_enabled: false}, 502);
      }
    }

    if (path === "/health") {
      const [run, snapshot, count] = await Promise.all([
        env.DB.prepare("SELECT started_at_ms,tehran_date,tehran_time,status,source_rows,selected_rows,max_event_time,max_event_date,freshness_seconds,note_code FROM monitor_runs ORDER BY started_at_ms DESC LIMIT 1").first(),
        env.DB.prepare("SELECT MAX(captured_at_ms) AS captured_at_ms FROM market_snapshots").first(),
        // Count only the most recent minute, not the entire rolling history.
        // This keeps the 60-second health poll well within D1 Free read quotas.
        env.DB.prepare("SELECT COUNT(*) AS rows FROM market_snapshots WHERE snapshot_slot_ms=(SELECT MAX(snapshot_slot_ms) FROM market_snapshots)").first()
      ]);
      return response({
        service: "mofid-equity-shadow",
        mode: "market-data-and-paper-research-only",
        live_orders_enabled: false,
        last_run: run || null,
        latest_snapshot_ms: snapshot?.captured_at_ms ?? null,
        latest_snapshot_rows: count?.rows ?? 0
      });
    }

    if (path === "/latest") {
      const requested = Math.max(1, Math.min(500, Number(url.searchParams.get("limit")) || 100));
      const rows = await env.DB.prepare(
        "SELECT snapshot_slot_ms,captured_at_ms,trade_date,event_time,ins_code,symbol,instrument_name,flow,close_price,last_price,open_price,high_price,low_price,previous_close,change_pct,traded_volume,traded_value,trade_count,is_closed FROM market_snapshots WHERE snapshot_slot_ms=(SELECT MAX(snapshot_slot_ms) FROM market_snapshots) ORDER BY traded_value DESC LIMIT ?"
      ).bind(requested).all();
      return response({rows: rows.results || []});
    }

    if (path === "/context") {
      const row = await env.DB.prepare(
        "SELECT snapshot_slot_ms,captured_at_ms,trade_date,event_time,source_rows,valid_rows,advancers,decliners,unchanged,advance_ratio,total_traded_value,index_value,index_change,equal_weighted_index_value,equal_weighted_index_change,market_state,market_state_title,overview_event_date,overview_event_time,market_overview_fresh FROM market_context ORDER BY snapshot_slot_ms DESC LIMIT 1"
      ).first();
      return response({context: row || null});
    }

    if (path === "/context-history") {
      const requested = Math.max(1, Math.min(5000, Number(url.searchParams.get("limit")) || 500));
      const rows = await env.DB.prepare(
        "SELECT snapshot_slot_ms,captured_at_ms,trade_date,event_time,source_rows,valid_rows,advancers,decliners,unchanged,advance_ratio,total_traded_value,index_value,index_change,equal_weighted_index_value,equal_weighted_index_change,market_state,overview_event_date,overview_event_time,market_overview_fresh FROM market_context ORDER BY snapshot_slot_ms DESC LIMIT ?"
      ).bind(requested).all();
      return response({rows: rows.results || []});
    }

    if (path === "/history") {
      const code = url.searchParams.get("ins_code") || "";
      if (!/^\d{5,24}$/.test(code)) return response({error: "INVALID_INSTRUMENT_CODE"}, 400);
      const requested = Math.max(1, Math.min(5000, Number(url.searchParams.get("limit")) || 500));
      const rows = await env.DB.prepare(
        "SELECT snapshot_slot_ms,captured_at_ms,trade_date,event_time,ins_code,symbol,close_price,last_price,open_price,high_price,low_price,previous_close,change_pct,traded_volume,traded_value,trade_count FROM market_snapshots WHERE ins_code=? ORDER BY snapshot_slot_ms DESC LIMIT ?"
      ).bind(code, requested).all();
      return response({rows: rows.results || []});
    }

    if (path === "/daily-history") {
      if (request.method !== "GET") return response({error: "METHOD_NOT_ALLOWED"}, 405);
      const code = (url.searchParams.get("ins_code") || url.searchParams.get("isin") || "").trim();
      const isTsetmcCode = /^\d{5,24}$/.test(code);
      const isIsin = /^[A-Z]{2}[A-Z0-9]{10}$/.test(code);
      if (!isTsetmcCode && !isIsin) return response({error: "INVALID_INSTRUMENT_ID"}, 400);

      // A caller may only request history for an instrument present in the
      // latest current-session quote universe stored by this Worker or by the
      // authenticated Mofid market-feed ingest Worker.
      const latestDateRow = await env.DB.prepare(
        "SELECT MAX(trade_date) AS trade_date FROM (SELECT trade_date FROM market_snapshots UNION ALL SELECT trade_date FROM broker_market_snapshots)"
      ).first();
      const marketDate = Number(latestDateRow?.trade_date || 0);
      if (!Number.isInteger(marketDate) || marketDate < 20100101) {
        return response({error: "NO_CURRENT_MARKET_UNIVERSE"}, 503);
      }
      const allowed = isIsin
        ? await env.DB.prepare(
            "SELECT EXISTS(SELECT 1 FROM broker_market_snapshots WHERE isin=? AND trade_date=?) AS allowed"
          ).bind(code, marketDate).first()
        : await env.DB.prepare(
            "SELECT (EXISTS(SELECT 1 FROM market_snapshots WHERE ins_code=? AND trade_date=?) OR EXISTS(SELECT 1 FROM broker_market_snapshots WHERE tsetmc_ins_code=? AND trade_date=?)) AS allowed"
          ).bind(code, marketDate, code, marketDate).first();
      if (Number(allowed?.allowed || 0) !== 1) {
        return response({error: "INSTRUMENT_NOT_IN_LATEST_SESSION_UNIVERSE", market_date: marketDate}, 404);
      }

      const now = Date.now();
      const cacheAgeMs = 6 * 60 * 60 * 1000;
      const cached = await env.DB.prepare(
        "SELECT rows_json,row_count,fetched_at_ms,source FROM daily_history_cache WHERE ins_code=? AND market_date=? AND fetched_at_ms>=?"
      ).bind(code, marketDate, now - cacheAgeMs).first();
      if (cached?.rows_json && Number(cached.row_count || 0) > 0) {
        try {
          const rows = JSON.parse(cached.rows_json);
          if (Array.isArray(rows) && rows.length === Number(cached.row_count)) {
            return response({
              status: "DAILY_HISTORY_READY",
              source: cached.source,
              quality: cached.source === "mofid-bourseview-adjusted-history"
                ? "MOFID_BOURSEVIEW_ADJUSTED_DAILY_OHLC"
                : "NATIVE_TSETMC_ADJUSTED_DAILY_OHLC",
              market_date: marketDate,
              cached: true,
              fetched_at_ms: cached.fetched_at_ms,
              row_count: rows.length,
              rows
            });
          }
        } catch {
          // Corrupt cache is ignored and refreshed from the upstream source.
        }
      }

      let upstreamFailure = "UPSTREAM_UNAVAILABLE";
      const upstreams = isIsin ? [] : [
        {
          url: "https://cdn.tsetmc.com/api/ClosingPrice/GetClosingPriceDailyList/" + code + "/0",
          format: "json",
          source: "cdn.tsetmc.com"
        },
        {
          url: "https://cdn10.tsetmc.com/api/ClosingPrice/GetClosingPriceDailyList/" + code + "/0",
          format: "json",
          source: "cdn10.tsetmc.com"
        },
        {
          url: "https://old.tsetmc.com/tsev2/data/InstTradeHistory.aspx?i=" +
            code + "&Top=500&A=0",
          format: "legacy",
          source: "old.tsetmc.com"
        },
        {
          url: "https://members.tsetmc.com/tsev2/data/InstTradeHistory.aspx?i=" +
            code + "&Top=500&A=0",
          format: "legacy",
          source: "members.tsetmc.com"
        }
      ];

      for (const candidate of upstreams) {
        try {
          const upstream = await fetch(candidate.url, {
            method: "GET",
            headers: {
              "user-agent": USER_AGENT,
              "accept": candidate.format === "json"
                ? "application/json,text/plain,*/*"
                : "text/plain,text/html,*/*",
              "referer": "https://www.tsetmc.com/",
              "cache-control": "no-cache"
            },
            redirect: "follow",
            signal: AbortSignal.timeout(12000)
          });
          if (!upstream.ok) {
            upstreamFailure = "UPSTREAM_HTTP_" + String(upstream.status) +
              "_" + candidate.source.replace(/[^a-z0-9]/gi, "").toUpperCase();
            continue;
          }
          let normalised;
          if (candidate.format === "json") {
            normalised = normalizeClosingPriceDailyRows(await upstream.json(), 500);
          } else {
            normalised = normalizeLegacyTradeHistoryText(await upstream.text(), 500);
          }
          if (!normalised.rows.length) {
            upstreamFailure = (normalised.reason || "UPSTREAM_HISTORY_EMPTY") +
              "_" + candidate.source.replace(/[^a-z0-9]/gi, "").toUpperCase();
            continue;
          }

          const rowsJson = JSON.stringify(normalised.rows);
          await env.DB.prepare(
            "INSERT INTO daily_history_cache (ins_code,market_date,fetched_at_ms,row_count,source,rows_json) VALUES (?,?,?,?,?,?) ON CONFLICT(ins_code,market_date) DO UPDATE SET fetched_at_ms=excluded.fetched_at_ms,row_count=excluded.row_count,source=excluded.source,rows_json=excluded.rows_json"
          ).bind(code, marketDate, now, normalised.rows.length, candidate.source, rowsJson).run();

          if (Math.random() < 0.02) {
            await env.DB.prepare(
              "DELETE FROM daily_history_cache WHERE fetched_at_ms < ?"
            ).bind(now - 30 * 24 * 60 * 60 * 1000).run();
          }
          return response({
            status: "DAILY_HISTORY_READY",
            source: candidate.source,
            market_date: marketDate,
            cached: false,
            fetched_at_ms: now,
            row_count: normalised.rows.length,
            rows: normalised.rows
          });
        } catch (error) {
          const name = String(error?.name || "FETCH_ERROR")
            .replace(/[^A-Z0-9_]/gi, "").slice(0, 24) || "ERROR";
          upstreamFailure = "UPSTREAM_FETCH_" + name + "_" +
            candidate.source.replace(/[^a-z0-9]/gi, "").toUpperCase();
        }
      }
      if (isIsin) {
        const epochMs = Date.now();
        const epochSeconds = Math.floor(epochMs / 1000);
        const historyUrl = new URL("https://bv.emofid.com/gateway/quotes/history");
        historyUrl.searchParams.set("symbol", code);
        historyUrl.searchParams.set("resolution", "1D");
        historyUrl.searchParams.set("from_time", String(Math.max(0, epochSeconds - 730 * 86400)));
        historyUrl.searchParams.set("to_time", String(epochSeconds));
        historyUrl.searchParams.set("adjusted", "true");
        const acceptInfo = (BigInt(epochMs) * 4564567n).toString() + ".3094776426";
        try {
          const upstream = await fetch(historyUrl.toString(), {
            method: "GET",
            headers: {
              "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
              "accept": "application/json, text/plain, */*",
              "accept-language": "fa-IR,fa;q=0.9,en;q=0.8",
              "referer": "https://bv.emofid.com/market",
              "origin": "https://bv.emofid.com",
              "cache-control": "no-cache",
              "accept-info": acceptInfo
            },
            redirect: "follow",
            cache: "no-store",
            signal: AbortSignal.timeout(15000)
          });
          if (!upstream.ok) {
            upstreamFailure = "BOURSE_VIEW_HTTP_" + String(upstream.status);
          } else {
            const normalised = normalizeBourseViewDailyHistory(await upstream.json(), 500);
            if (normalised.rows.length) {
              const rowsJson = JSON.stringify(normalised.rows);
              const source = "mofid-bourseview-adjusted-history";
              await env.DB.prepare(
                "INSERT INTO daily_history_cache (ins_code,market_date,fetched_at_ms,row_count,source,rows_json) VALUES (?,?,?,?,?,?) ON CONFLICT(ins_code,market_date) DO UPDATE SET fetched_at_ms=excluded.fetched_at_ms,row_count=excluded.row_count,source=excluded.source,rows_json=excluded.rows_json"
              ).bind(code, marketDate, now, normalised.rows.length, source, rowsJson).run();
              return response({
                status: "DAILY_HISTORY_READY",
                source,
                quality: "MOFID_BOURSEVIEW_ADJUSTED_DAILY_OHLC",
                market_date: marketDate,
                cached: false,
                fetched_at_ms: now,
                row_count: normalised.rows.length,
                rows: normalised.rows
              });
            }
            upstreamFailure = normalised.reason || "BOURSE_VIEW_HISTORY_EMPTY";
          }
        } catch (error) {
          const name = String(error?.name || "FETCH_ERROR")
            .replace(/[^A-Z0-9_]/gi, "").slice(0, 24) || "ERROR";
          upstreamFailure = "BOURSE_VIEW_FETCH_" + name;
        }
      }

      return response({
        error: "DAILY_HISTORY_SOURCE_UNAVAILABLE",
        detail: upstreamFailure,
        market_date: marketDate,
        live_orders_enabled: false
      }, 502);
    }

    return response({error: "NOT_FOUND"}, 404);
  }
};