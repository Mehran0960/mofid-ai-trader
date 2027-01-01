const ISSUER = "https://token.actions.githubusercontent.com";
const AUDIENCE = "mofid-broker-market-feed";
const REPOSITORY = "Mehran0960/mofid-ai-trader";
const WORKFLOWS = {
  "refs/heads/main": new Set([
    "Mehran0960/mofid-ai-trader/.github/workflows/tehran-market-session.yml@refs/heads/main",
    "Mehran0960/mofid-ai-trader/.github/workflows/bls-calendar-ingest.yml@refs/heads/main",
    "Mehran0960/mofid-ai-trader/.github/workflows/mofid-session-supervisor.yml@refs/heads/main"
  ]),
  "refs/heads/feat/real-order-readiness": new Set([
    "Mehran0960/mofid-ai-trader/.github/workflows/tehran-market-session.yml@refs/heads/feat/real-order-readiness"
  ])
};
const MAX_BODY_BYTES = 262144;
const MAX_TOKEN_AGE_SECONDS = 600;
const RETENTION_DAYS = 14;
const encoder = new TextEncoder();
let jwksCache = null;
let jwksFetchedAt = 0;

function json(data, status=200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": "no-store",
      "x-content-type-options": "nosniff",
      "access-control-allow-origin": "*",
      "access-control-allow-methods": "GET,POST,OPTIONS",
      "access-control-allow-headers": "authorization,content-type"
    }
  });
}

function decodeBase64Url(value) {
  const base64 = value.replace(/-/g,"+").replace(/_/g,"/") + "=".repeat((4-value.length%4)%4);
  const binary = atob(base64);
  const bytes = new Uint8Array(binary.length);
  for (let i=0;i<binary.length;i++) bytes[i]=binary.charCodeAt(i);
  return bytes;
}

async function getJwks() {
  const now = Date.now();
  if (jwksCache && now-jwksFetchedAt < 10*60*1000) return jwksCache;
  const response = await fetch(ISSUER + "/.well-known/jwks", {
    headers: {"accept":"application/json"},
    signal: AbortSignal.timeout(8000)
  });
  if (!response.ok) throw new Error("OIDC_JWKS_UNAVAILABLE");
  const payload = await response.json();
  if (!Array.isArray(payload.keys)) throw new Error("OIDC_JWKS_INVALID");
  jwksCache = payload;
  jwksFetchedAt = now;
  return jwksCache;
}

async function verifyOidc(token) {
  if (typeof token !== "string" || token.length > 12000) throw new Error("OIDC_TOKEN_INVALID");
  const parts = token.split(".");
  if (parts.length !== 3) throw new Error("OIDC_TOKEN_INVALID");
  const header = JSON.parse(new TextDecoder().decode(decodeBase64Url(parts[0])));
  const claims = JSON.parse(new TextDecoder().decode(decodeBase64Url(parts[1])));
  if (header.alg !== "RS256" || typeof header.kid !== "string") throw new Error("OIDC_ALGORITHM_REJECTED");
  const jwks = await getJwks();
  const jwk = jwks.keys.find(key => key.kid === header.kid && key.kty === "RSA" && key.use === "sig");
  if (!jwk) throw new Error("OIDC_SIGNING_KEY_NOT_FOUND");
  const publicKey = await crypto.subtle.importKey("jwk", jwk,
    {name:"RSASSA-PKCS1-v1_5",hash:"SHA-256"}, false, ["verify"]);
  const valid = await crypto.subtle.verify(
    {name:"RSASSA-PKCS1-v1_5"}, publicKey, decodeBase64Url(parts[2]),
    encoder.encode(parts[0]+"."+parts[1])
  );
  if (!valid) throw new Error("OIDC_SIGNATURE_INVALID");
  const now = Math.floor(Date.now()/1000);
  const audiences = Array.isArray(claims.aud) ? claims.aud : [claims.aud];
  const allowedWorkflows = WORKFLOWS[claims.ref];
  if (claims.iss !== ISSUER) throw new Error("OIDC_ISSUER_REJECTED");
  if (!audiences.includes(AUDIENCE)) throw new Error("OIDC_AUDIENCE_REJECTED");
  if (claims.repository !== REPOSITORY) throw new Error("OIDC_REPOSITORY_REJECTED");
  if (!allowedWorkflows || !allowedWorkflows.has(claims.workflow_ref)) throw new Error("OIDC_WORKFLOW_REJECTED");
  if (!["push","workflow_dispatch","schedule"].includes(claims.event_name)) throw new Error("OIDC_EVENT_REJECTED");
  if (!Number.isFinite(claims.exp) || claims.exp <= now) throw new Error("OIDC_EXPIRED");
  if (Number.isFinite(claims.nbf) && claims.nbf > now+30) throw new Error("OIDC_NOT_YET_VALID");
  if (!Number.isFinite(claims.iat) || claims.iat > now+30 || now-claims.iat > MAX_TOKEN_AGE_SECONDS) {
    throw new Error("OIDC_ISSUED_AT_REJECTED");
  }
  if (typeof claims.jti !== "string" || claims.jti.length < 8 || claims.jti.length > 256) {
    throw new Error("OIDC_JTI_INVALID");
  }
  return {jti:claims.jti, issuedAt:claims.iat};
}

function cleanString(value, max=100) {
  if (typeof value !== "string") return "";
  return value.trim().slice(0,max);
}
function finiteNonNegative(value) {
  const number = Number(value);
  return Number.isFinite(number) && number >= 0 ? number : null;
}

function sanitizeQuote(row, tradeDate) {
  if (!row || typeof row !== "object" || Array.isArray(row)) return null;
  const isin = cleanString(row.isin,40);
  const symbol = cleanString(row.symbol,80);
  const marketClass = cleanString(row.market_class,40) || "instrument_specific";
  const code = cleanString(row.tsetmc_ins_code,24);
  if (!isin || !symbol || (code && !/^\d{5,24}$/.test(code))) return null;
  const last = finiteNonNegative(row.last_price);
  const close = finiteNonNegative(row.close_price);
  const value = finiteNonNegative(row.traded_value_rial);
  const shares = finiteNonNegative(row.traded_shares);
  if (!(last > 0) || !(close > 0) || value === null || shares === null) return null;
  const bid = finiteNonNegative(row.best_buy_price);
  const ask = finiteNonNegative(row.best_sell_price);
  const spread = bid > 0 && ask > 0 && ask >= bid
    ? ((ask-bid) / ((ask+bid)/2))*100
    : null;
  const eventDate = row.tsetmc_event_date == null ? null : finiteNonNegative(row.tsetmc_event_date);
  const eventTime = row.tsetmc_event_time == null ? null : finiteNonNegative(row.tsetmc_event_time);
  const eventAge = row.market_watch_age_seconds == null ? null : Number(row.market_watch_age_seconds);
  if (code) {
    if (
      eventDate === null || eventTime === null || eventAge === null ||
      !Number.isInteger(eventDate) || !Number.isInteger(eventTime) ||
      eventDate !== tradeDate || eventTime < 1 || eventTime > 235959 ||
      !Number.isFinite(eventAge) || eventAge < -60 || eventAge > 240
    ) return null;
  } else if (eventDate !== null || eventTime !== null || eventAge !== null) {
    return null;
  }
  return {
    isin, symbol, market_class: marketClass, tsetmc_ins_code: code || null,
    tsetmc_event_date: eventDate === null ? null : Math.trunc(eventDate),
    tsetmc_event_time: eventTime === null ? null : Math.trunc(eventTime),
    market_watch_age_seconds: eventAge === null ? null : Math.round(eventAge),
    last_price:last, close_price:close, traded_value_rial:value,
    traded_shares:shares, best_bid:bid, best_ask:ask,
    spread_pct:Number.isFinite(spread) ? spread : null
  };
}


const BOURSE_VIEW_BASE = "https://bv.emofid.com/gateway";
const BOURSE_VIEW_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36";

function parseBourseViewEpoch(payload, rawText="") {
  const values = [payload, rawText.trim()];
  if (payload && typeof payload === "object" && !Array.isArray(payload)) {
    values.push(payload.epoch, payload.epoch_ms, payload.timestamp, payload.serverTime, payload.data, payload.result);
  }
  for (const value of values) {
    if (typeof value === "boolean" || value == null) continue;
    const token = String(value).trim().replace(/^"+|"+$/g, "");
    if (!/^\d{13}$/.test(token)) continue;
    const number = Number(token);
    if (Number.isSafeInteger(number) && number >= 1000000000000 && number <= 9999999999999) return number;
  }
  return null;
}

function extractBourseViewRows(payload) {
  if (Array.isArray(payload)) return payload.filter(row => row && typeof row === "object" && !Array.isArray(row));
  if (!payload || typeof payload !== "object") return [];
  for (const key of ["marketEtf", "etfs", "data", "result", "items", "rows"]) {
    if (Array.isArray(payload[key])) return payload[key].filter(row => row && typeof row === "object" && !Array.isArray(row));
  }
  const candidateLists = Object.values(payload).filter(value =>
    Array.isArray(value) && (!value.length || (value[0] && typeof value[0] === "object" && !Array.isArray(value[0])))
  );
  return candidateLists.length === 1 ? candidateLists[0] : [];
}

async function bourseViewGet(path, epochMs, params={}) {
  const url = new URL(BOURSE_VIEW_BASE + path);
  for (const [key,value] of Object.entries(params)) url.searchParams.set(key, String(value));
  const acceptInfo = (BigInt(Math.trunc(epochMs)) * 4564567n).toString() + ".3094776426";
  const headers = {
    "user-agent": BOURSE_VIEW_USER_AGENT,
    "accept": "application/json, text/plain, */*",
    "accept-language": "fa-IR,fa;q=0.9,en;q=0.8",
    "referer": "https://bv.emofid.com/market",
    "origin": "https://bv.emofid.com",
    "cache-control": "no-cache",
    "accept-info": acceptInfo
  };
  try {
    const response = await fetch(url.toString(), {
      method: "GET",
      headers,
      redirect: "follow",
      cache: "no-store",
      signal: AbortSignal.timeout(9000)
    });
    if (!response.ok) return {ok:false,status:"HTTP_" + response.status};
    const raw = await response.text();
    if (raw.length > 6000000) return {ok:false,status:"BODY_TOO_LARGE"};
    try {
      return {ok:true,status:"OK",payload:JSON.parse(raw),raw};
    } catch {
      return {ok:false,status:"NON_JSON_RESPONSE"};
    }
  } catch (error) {
    const name = String(error?.name || "NETWORK_ERROR");
    return {ok:false,status:name === "TimeoutError" ? "TIMEOUT" : "NETWORK_OR_TIMEOUT"};
  }
}

export async function probeBourseView() {
  const localEpochMs = Date.now();
  const report = {
    source: "mofid-bourseview-public",
    purpose: "READ_ONLY_RESEARCH_DIAGNOSTIC",
    status: "DEGRADED",
    endpoint_status: {},
    etf_count: 0,
    etf_type_counts: {},
    history_endpoint_status: "NOT_ATTEMPTED",
    history_attempts: 0,
    history_count: 0,
    history_latest_date: null,
    history_time_encoding: null,
    server_clock_skew_ms: null,
    freshness_verified: false,
    freshness_reason: "PUBLIC_SOURCE_TIMESTAMP_SEMANTICS_NOT_VALIDATED",
    account_data_read: false,
    orders_submitted: false,
    funds_moved: false,
    order_authorized: false,
    live_orders_enabled: false
  };

  const epochResponse = await bourseViewGet("/epoch", localEpochMs);
  if (!epochResponse.ok) {
    report.endpoint_status.epoch = epochResponse.status;
    return report;
  }
  const serverEpochMs = parseBourseViewEpoch(epochResponse.payload, epochResponse.raw);
  const requestEpochMs = serverEpochMs || localEpochMs;
  report.endpoint_status.epoch = serverEpochMs ? "OK" : "UNRECOGNIZED";
  if (serverEpochMs) report.server_clock_skew_ms = serverEpochMs - localEpochMs;

  const etfResponse = await bourseViewGet("/marketEtf", requestEpochMs);
  if (!etfResponse.ok) {
    report.endpoint_status.marketEtf = etfResponse.status;
    report.history_endpoint_status = "NOT_ATTEMPTED";
    return report;
  }
  const etfs = extractBourseViewRows(etfResponse.payload);
  report.endpoint_status.marketEtf = etfs.length ? "OK" : "EMPTY_OR_UNRECOGNIZED";
  report.etf_count = etfs.length;
  const typeCounts = {};
  for (const row of etfs) {
    const kind = String(row.type || row.marketType || "unknown").trim().toLowerCase().slice(0,40) || "unknown";
    typeCounts[kind] = (typeCounts[kind] || 0) + 1;
  }
  report.etf_type_counts = Object.fromEntries(Object.entries(typeCounts).sort((a,b)=>a[0].localeCompare(b[0])).slice(0,20));

  const sampleIsins = [];
  for (const row of etfs) {
    const isin = String(row.isin || row.i || "").trim().toUpperCase();
    if (/^[A-Z]{2}[A-Z0-9]{10}$/.test(isin) && !sampleIsins.includes(isin)) sampleIsins.push(isin);
    if (sampleIsins.length >= 3) break;
  }
  if (!sampleIsins.length) {
    report.history_endpoint_status = "NO_VALID_SAMPLE_ETF";
    return report;
  }

  const toTime = Math.floor(requestEpochMs / 1000);
  report.history_endpoint_status = "NO_VALID_CANDLES";
  for (const sampleIsin of sampleIsins) {
    report.history_attempts += 1;
    const historyResponse = await bourseViewGet("/quotes/history", requestEpochMs, {
      symbol: sampleIsin,
      resolution: "1D",
      from_time: Math.max(0,toTime - 45*86400),
      to_time: toTime,
      adjusted: "true"
    });
    if (!historyResponse.ok) {
      report.history_endpoint_status = historyResponse.status;
      continue;
    }
    const history = historyResponse.payload;
    const timestamps = history && Array.isArray(history.t) ? history.t : [];
    const closes = history && Array.isArray(history.c) ? history.c : [];
    const validTimes = [];
    for (let i=0;i<Math.min(timestamps.length,closes.length);i++) {
      const time = Number(timestamps[i]);
      const close = Number(closes[i]);
      if (Number.isSafeInteger(time) && time > 0 && Number.isFinite(close) && close > 0) validTimes.push(time);
    }
    if (!history || history.s !== "ok" || !validTimes.length) {
      report.history_endpoint_status = history?.s === "ok" ? "NO_VALID_CANDLES" : "NO_DATA";
      continue;
    }
    const latestTime = Math.max(...validTimes);
    const dateParts = new Intl.DateTimeFormat("en-CA",{
      timeZone:"Asia/Tehran",year:"numeric",month:"2-digit",day:"2-digit"
    }).formatToParts(new Date(latestTime*1000));
    const dateValues = Object.fromEntries(dateParts.filter(x=>x.type!=="literal").map(x=>[x.type,x.value]));
    report.history_endpoint_status = "OK";
    report.history_count = validTimes.length;
    report.history_latest_date = dateValues.year + "-" + dateValues.month + "-" + dateValues.day;
    report.history_time_encoding = "UNIX_EPOCH_SECONDS";
    report.status = "READ_ONLY_DATA_AVAILABLE_UNQUALIFIED";
    break;
  }
  return report;
}

async function bourseViewProbe(request, env) {
  const authorization = request.headers.get("authorization") || "";
  const match = authorization.match(/^Bearer ([A-Za-z0-9._-]+)$/);
  if (!match) return json({error:"UNAUTHORIZED"},401);
  let identity;
  try {
    identity = await verifyOidc(match[1]);
  } catch (error) {
    return json({error:"OIDC_REJECTED",code:String(error?.message || "verification_failed")},401);
  }
  const jtiResult = await env.DB.prepare(
    "INSERT OR IGNORE INTO broker_ingest_jti (jti,expires_at_ms) VALUES (?,?)"
  ).bind(identity.jti,(identity.issuedAt+MAX_TOKEN_AGE_SECONDS)*1000).run();
  if (Number(jtiResult?.meta?.changes || 0) !== 1) return json({error:"OIDC_TOKEN_REPLAYED"},409);
  return json(await probeBourseView());
}

const HOT_HISTORY_LIMIT = 48;

async function ensureHotMarketTable(env) {
  await env.DB.prepare(
    "CREATE TABLE IF NOT EXISTS broker_market_hot (" +
    "isin TEXT PRIMARY KEY NOT NULL," +
    "snapshot_slot_ms INTEGER NOT NULL," +
    "captured_at_ms INTEGER NOT NULL," +
    "trade_date INTEGER NOT NULL," +
    "symbol TEXT NOT NULL," +
    "tsetmc_ins_code TEXT," +
    "market_class TEXT NOT NULL," +
    "last_price REAL NOT NULL," +
    "close_price REAL NOT NULL," +
    "traded_value_rial REAL NOT NULL," +
    "traded_shares REAL NOT NULL," +
    "best_bid REAL," +
    "best_ask REAL," +
    "spread_pct REAL," +
    "tsetmc_event_date INTEGER," +
    "tsetmc_event_time INTEGER," +
    "market_watch_age_seconds INTEGER," +
    "history_json TEXT NOT NULL" +
    ")"
  ).run();
  await env.DB.prepare(
    "CREATE INDEX IF NOT EXISTS broker_market_hot_rank " +
    "ON broker_market_hot (market_class, traded_value_rial DESC, captured_at_ms DESC)"
  ).run();
}

function hotPointSql(prefix="excluded") {
  return "json_object(" +
    "'snapshot_slot_ms'," + prefix + ".snapshot_slot_ms," +
    "'captured_at_ms'," + prefix + ".captured_at_ms," +
    "'trade_date'," + prefix + ".trade_date," +
    "'isin'," + prefix + ".isin," +
    "'symbol'," + prefix + ".symbol," +
    "'market_class'," + prefix + ".market_class," +
    "'last_price'," + prefix + ".last_price," +
    "'close_price'," + prefix + ".close_price," +
    "'traded_value_rial'," + prefix + ".traded_value_rial," +
    "'traded_shares'," + prefix + ".traded_shares," +
    "'best_bid'," + prefix + ".best_bid," +
    "'best_ask'," + prefix + ".best_ask," +
    "'spread_pct'," + prefix + ".spread_pct," +
    "'tsetmc_event_date'," + prefix + ".tsetmc_event_date," +
    "'tsetmc_event_time'," + prefix + ".tsetmc_event_time," +
    "'market_watch_age_seconds'," + prefix + ".market_watch_age_seconds" +
  ")";
}

function hotHistoryUpdateSql(point) {
  const prior = "broker_market_hot.history_json";
  const append = "json_insert(" + prior + ",'$[#]'," + point + ")";
  const replaceLast = "json_set(" + prior + ",'$[#-1]'," + point + ")";
  const appendBounded =
    "CASE WHEN json_array_length(" + prior + ") >= " + HOT_HISTORY_LIMIT +
    " THEN json_remove(" + append + ",'$[0]') ELSE " + append + " END";
  return "CASE " +
    "WHEN excluded.trade_date > broker_market_hot.trade_date THEN json_array(" + point + ") " +
    "WHEN json_extract(" + prior + ",'$[#-1].snapshot_slot_ms') = excluded.snapshot_slot_ms " +
      "THEN " + replaceLast + " " +
    "ELSE " + appendBounded + " END";
}

async function updateHotMarketTable(env, quotes, slot, capturedAt, tradeDate) {
  const updatePoint = hotPointSql("excluded");
  const insertPoint =
    "json_object('snapshot_slot_ms',?,'captured_at_ms',?,'trade_date',?,'isin',?,'symbol',?," +
    "'market_class',?,'last_price',?,'close_price',?,'traded_value_rial',?,'traded_shares',?," +
    "'best_bid',?,'best_ask',?,'spread_pct',?,'tsetmc_event_date',?,'tsetmc_event_time',?," +
    "'market_watch_age_seconds',?)";
  const historyUpdate = hotHistoryUpdateSql(updatePoint);
  const statement =
    "INSERT INTO broker_market_hot (" +
    "isin,snapshot_slot_ms,captured_at_ms,trade_date,symbol,tsetmc_ins_code,market_class," +
    "last_price,close_price,traded_value_rial,traded_shares,best_bid,best_ask,spread_pct," +
    "tsetmc_event_date,tsetmc_event_time,market_watch_age_seconds,history_json" +
    ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,json_array(" + insertPoint + ")) " +
    "ON CONFLICT(isin) DO UPDATE SET " +
    "snapshot_slot_ms=excluded.snapshot_slot_ms," +
    "captured_at_ms=excluded.captured_at_ms," +
    "trade_date=excluded.trade_date," +
    "symbol=excluded.symbol," +
    "tsetmc_ins_code=excluded.tsetmc_ins_code," +
    "market_class=excluded.market_class," +
    "last_price=excluded.last_price," +
    "close_price=excluded.close_price," +
    "traded_value_rial=excluded.traded_value_rial," +
    "traded_shares=excluded.traded_shares," +
    "best_bid=excluded.best_bid," +
    "best_ask=excluded.best_ask," +
    "spread_pct=excluded.spread_pct," +
    "tsetmc_event_date=excluded.tsetmc_event_date," +
    "tsetmc_event_time=excluded.tsetmc_event_time," +
    "market_watch_age_seconds=excluded.market_watch_age_seconds," +
    "history_json=CASE WHEN excluded.trade_date > broker_market_hot.trade_date " +
      "THEN json_array(" + updatePoint + ") " +
      "WHEN json_extract(broker_market_hot.history_json,'$[#-1].snapshot_slot_ms') = excluded.snapshot_slot_ms " +
        "THEN json_set(broker_market_hot.history_json,'$[#-1]'," + updatePoint + ") " +
      "WHEN excluded.captured_at_ms > broker_market_hot.captured_at_ms " +
        "THEN CASE WHEN json_array_length(broker_market_hot.history_json) >= " + HOT_HISTORY_LIMIT +
          " THEN json_remove(json_insert(broker_market_hot.history_json,'$[#]'," + updatePoint + "),'$[0]') " +
          "ELSE json_insert(broker_market_hot.history_json,'$[#]'," + updatePoint + ") END " +
      "ELSE broker_market_hot.history_json END " +
    "WHERE excluded.trade_date > broker_market_hot.trade_date " +
      "OR (excluded.trade_date = broker_market_hot.trade_date " +
      "AND excluded.captured_at_ms >= broker_market_hot.captured_at_ms)";

  const statements = quotes.map(q => {
    const values = [
      slot,capturedAt,tradeDate,q.isin,q.symbol,q.market_class,q.last_price,q.close_price,
      q.traded_value_rial,q.traded_shares,q.best_bid,q.best_ask,q.spread_pct,
      q.tsetmc_event_date,q.tsetmc_event_time,q.market_watch_age_seconds
    ];
    // INSERT's history_json is built from the same public quote fields; UPDATE
    // uses excluded.*. The repeated arguments are only the initial JSON sample.
    return env.DB.prepare(statement).bind(
      q.isin, slot, capturedAt, tradeDate, q.symbol, q.tsetmc_ins_code, q.market_class,
      q.last_price, q.close_price, q.traded_value_rial, q.traded_shares,
      q.best_bid, q.best_ask, q.spread_pct, q.tsetmc_event_date,
      q.tsetmc_event_time, q.market_watch_age_seconds,
      slot, capturedAt, tradeDate, q.isin, q.symbol, q.market_class, q.last_price,
      q.close_price, q.traded_value_rial, q.traded_shares, q.best_bid, q.best_ask,
      q.spread_pct, q.tsetmc_event_date, q.tsetmc_event_time, q.market_watch_age_seconds
    );
  });
  for (let offset=0;offset<statements.length;offset+=50) {
    await env.DB.batch(statements.slice(offset,offset+50));
  }
}
async function ingest(request, env) {
  const auth = request.headers.get("authorization") || "";
  const match = auth.match(/^Bearer ([A-Za-z0-9._-]+)$/);
  if (!match) return json({error:"UNAUTHORIZED"},401);
  let identity;
  try {
    identity = await verifyOidc(match[1]);
  } catch (error) {
    return json({error:"OIDC_REJECTED",code:String(error?.message || "verification_failed")},401);
  }

  const declaredLength = Number(request.headers.get("content-length") || 0);
  if (declaredLength > MAX_BODY_BYTES) return json({error:"BODY_TOO_LARGE"},413);
  let payload;
  try {
    const raw = await request.text();
    if (new TextEncoder().encode(raw).length > MAX_BODY_BYTES) return json({error:"BODY_TOO_LARGE"},413);
    payload = JSON.parse(raw);
  } catch {
    return json({error:"INVALID_JSON"},400);
  }
  if (!payload || payload.schema_version !== 1 || !Array.isArray(payload.quotes)) {
    return json({error:"SCHEMA_VERSION_OR_QUOTES_INVALID"},400);
  }
  if (payload.quotes.length < 1 || payload.quotes.length > 500) {
    return json({error:"QUOTE_BATCH_SIZE_INVALID"},400);
  }
  const capturedAt = Number(payload.captured_at_ms);
  const now = Date.now();
  if (!Number.isFinite(capturedAt) || Math.abs(now-capturedAt) > 5*60*1000) {
    return json({error:"CAPTURE_TIME_STALE_OR_INVALID"},400);
  }
  const tradeDate = Number(payload.trade_date);
  if (!Number.isInteger(tradeDate) || tradeDate < 20100101 || tradeDate > 29991231) {
    return json({error:"TRADE_DATE_INVALID"},400);
  }
  const quotes = payload.quotes.map(row => sanitizeQuote(row, tradeDate)).filter(Boolean);
  if (!quotes.length || quotes.length !== payload.quotes.length) {
    return json({error:"QUOTE_SCHEMA_INVALID",valid_quotes:quotes.length},400);
  }

  // Prepare the compact current-market cache. If this fails, the archive ingest
  // still runs, but the readiness endpoint reports the cache as unavailable.
  let hotCacheReady = false;
  try { await ensureHotMarketTable(env); hotCacheReady = true; } catch {}

  // Every batch uses a one-time GitHub OIDC jti; replay is rejected.
  const jtiResult = await env.DB.prepare(
    "INSERT OR IGNORE INTO broker_ingest_jti (jti,expires_at_ms) VALUES (?,?)"
  ).bind(identity.jti,(identity.issuedAt+MAX_TOKEN_AGE_SECONDS)*1000).run();
  if (Number(jtiResult?.meta?.changes || 0) !== 1) return json({error:"OIDC_TOKEN_REPLAYED"},409);

  // Keep the compact intraday read model at every five-minute scan,
  // while sampling the longer-lived archive only once per fifteen minutes.
  const hotSlot = Math.floor(capturedAt/300000)*300000;
  const archiveSlot = Math.floor(capturedAt/900000)*900000;
  const statements = quotes.map(q => env.DB.prepare(
    "INSERT INTO broker_market_snapshots (snapshot_slot_ms,captured_at_ms,trade_date,isin,symbol,tsetmc_ins_code,market_class,last_price,close_price,traded_value_rial,traded_shares,best_bid,best_ask,spread_pct,tsetmc_event_date,tsetmc_event_time,market_watch_age_seconds) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(snapshot_slot_ms,isin) DO UPDATE SET captured_at_ms=excluded.captured_at_ms,trade_date=excluded.trade_date,symbol=excluded.symbol,tsetmc_ins_code=excluded.tsetmc_ins_code,market_class=excluded.market_class,last_price=excluded.last_price,close_price=excluded.close_price,traded_value_rial=excluded.traded_value_rial,traded_shares=excluded.traded_shares,best_bid=excluded.best_bid,best_ask=excluded.best_ask,spread_pct=excluded.spread_pct,tsetmc_event_date=excluded.tsetmc_event_date,tsetmc_event_time=excluded.tsetmc_event_time,market_watch_age_seconds=excluded.market_watch_age_seconds"
  ).bind(archiveSlot,capturedAt,tradeDate,q.isin,q.symbol,q.tsetmc_ins_code,q.market_class,
    q.last_price,q.close_price,q.traded_value_rial,q.traded_shares,q.best_bid,q.best_ask,q.spread_pct,
    q.tsetmc_event_date,q.tsetmc_event_time,q.market_watch_age_seconds));
  for (let offset=0;offset<statements.length;offset+=50) {
    await env.DB.batch(statements.slice(offset,offset+50));
  }
  if (hotCacheReady) {
    try { await updateHotMarketTable(env,quotes,hotSlot,capturedAt,tradeDate); }
    catch { hotCacheReady = false; }
  }

  // Opportunistic retention cleanup, no additional scheduled trigger required.
  if (new Date(now).getUTCMinutes() === 0) {
    // Retain the latest actual trade session for EACH instrument indefinitely.
    // Other instruments may trade on later/earlier calendar days; a global
    // latest date must not expire a symbol whose own market has not reopened.
    // Older sessions are bounded by RETENTION_DAYS only when that same ISIN
    // has a newer trade_date.
    await env.DB.prepare(
      "DELETE FROM broker_market_snapshots WHERE captured_at_ms < ? AND trade_date < (SELECT COALESCE(MAX(newer.trade_date),0) FROM broker_market_snapshots newer WHERE newer.isin = broker_market_snapshots.isin)"
    ).bind(now-RETENTION_DAYS*86400000).run();
    await env.DB.prepare("DELETE FROM broker_ingest_jti WHERE expires_at_ms < ?")
      .bind(now).run();
  }
  return json({accepted:true,stored_quotes:quotes.length,hot_cache_ready:hotCacheReady,broker_orders_enabled:false});
}


const CALENDAR_CATEGORIES = new Set([
  "MONETARY_POLICY","INFLATION","GROWTH","GEOPOLITICS","ENERGY",
  "COMMODITIES","FX","RATES","EQUITIES","CRYPTO","OTHER"
]);

function calendarSlug(value) {
  return String(value).toLowerCase().replace(/[^a-z0-9]+/g,"-").replace(/^-|-$/g,"").slice(0,70);
}

function sanitizeBlsCalendarEvent(row, sourceUrl, now) {
  if (!row || typeof row !== "object" || Array.isArray(row)) return null;
  const name = cleanString(row.event_name,250);
  const date = cleanString(row.scheduled_date,10);
  const timeMs = Number(row.scheduled_at_ms);
  const timeZone = cleanString(row.time_zone,40);
  const precision = cleanString(row.time_precision,16);
  const category = cleanString(row.event_category,32);
  const rawText = cleanString(row.raw_text,1000);
  if (!name || !/^\d{4}-\d{2}-\d{2}$/.test(date) ||
      !Number.isSafeInteger(timeMs) || timeMs <= 0 ||
      timeZone !== "America/New_York" || precision !== "MINUTE" ||
      !CALENDAR_CATEGORIES.has(category) || !rawText) return null;
  const year = date.slice(0,4);
  const month = date.slice(5,7);
  const expectedSource = "https://blsmon1.bls.gov/schedule/" + year + "/" + month + "_sched_list.htm";
  if (sourceUrl !== expectedSource || row.source_url !== sourceUrl) return null;
  const localParts = Object.fromEntries(new Intl.DateTimeFormat("en-US",{
    timeZone:"America/New_York",year:"numeric",month:"2-digit",day:"2-digit"
  }).formatToParts(new Date(timeMs)).filter(x=>x.type!=="literal").map(x=>[x.type,x.value]));
  const localDate = localParts.year + "-" + localParts.month + "-" + localParts.day;
  if (localDate !== date) return null;
  const dayMs = Date.parse(date + "T00:00:00Z");
  if (!Number.isFinite(dayMs) || dayMs < now-14*86400000 || dayMs > now+200*86400000) return null;
  const eventId = "bls_calendar:" + date + ":" + calendarSlug(name);
  if (row.event_id !== eventId) return null;
  return {
    event_id:eventId,source_id:"bls_calendar",source_url:sourceUrl,
    event_name:name,event_category:category,country_code:"US",
    scheduled_date:date,scheduled_at_ms:timeMs,time_zone:timeZone,
    time_precision:precision,status:"SCHEDULED",raw_text:rawText
  };
}

async function ingestBlsCalendar(request, env) {
  const auth = request.headers.get("authorization") || "";
  const match = auth.match(/^Bearer ([A-Za-z0-9._-]+)$/);
  if (!match) return json({error:"UNAUTHORIZED"},401);
  let identity;
  try {
    identity = await verifyOidc(match[1]);
  } catch (error) {
    return json({error:"OIDC_REJECTED",code:String(error?.message||"verification_failed")},401);
  }
  const declaredLength = Number(request.headers.get("content-length")||0);
  if (declaredLength > MAX_BODY_BYTES) return json({error:"BODY_TOO_LARGE"},413);
  let payload;
  try {
    const raw = await request.text();
    if (new TextEncoder().encode(raw).length > MAX_BODY_BYTES) return json({error:"BODY_TOO_LARGE"},413);
    payload = JSON.parse(raw);
  } catch {
    return json({error:"INVALID_JSON"},400);
  }
  if (!payload || payload.schema_version !== 1 || payload.source_id !== "bls_calendar" ||
      !Array.isArray(payload.events) || payload.events.length < 1 || payload.events.length > 100) {
    return json({error:"CALENDAR_SCHEMA_INVALID"},400);
  }
  const capturedAt = Number(payload.captured_at_ms);
  const now = Date.now();
  if (!Number.isSafeInteger(capturedAt) || Math.abs(now-capturedAt)>5*60*1000) {
    return json({error:"CAPTURE_TIME_STALE_OR_INVALID"},400);
  }
  const sourceUrl = cleanString(payload.source_url,200);
  const events = payload.events.map(row=>sanitizeBlsCalendarEvent(row,sourceUrl,now));
  if (events.some(x=>x===null) || new Set(events.map(x=>x.event_id)).size!==events.length) {
    return json({error:"CALENDAR_EVENT_SCHEMA_INVALID",valid_events:events.filter(Boolean).length},400);
  }
  const jtiResult = await env.DB.prepare(
    "INSERT OR IGNORE INTO broker_ingest_jti (jti,expires_at_ms) VALUES (?,?)"
  ).bind(identity.jti,(identity.issuedAt+MAX_TOKEN_AGE_SECONDS)*1000).run();
  if (Number(jtiResult?.meta?.changes||0)!==1) return json({error:"OIDC_TOKEN_REPLAYED"},409);

  const statements=events.map(event=>env.DB.prepare(
    "INSERT INTO global_macro_calendar(event_id,source_id,source_url,event_name,event_category,country_code,scheduled_date,scheduled_at_ms,time_zone,time_precision,status,captured_at_ms,raw_text) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(event_id) DO UPDATE SET source_url=excluded.source_url,event_name=excluded.event_name,event_category=excluded.event_category,scheduled_date=excluded.scheduled_date,scheduled_at_ms=excluded.scheduled_at_ms,time_zone=excluded.time_zone,time_precision=excluded.time_precision,status=excluded.status,captured_at_ms=excluded.captured_at_ms,raw_text=excluded.raw_text"
  ).bind(event.event_id,event.source_id,event.source_url,event.event_name,event.event_category,event.country_code,event.scheduled_date,event.scheduled_at_ms,event.time_zone,event.time_precision,event.status,capturedAt,event.raw_text));
  for(let offset=0;offset<statements.length;offset+=50) await env.DB.batch(statements.slice(offset,offset+50));
  if(new Date(now).getUTCMinutes()===0) {
    await env.DB.prepare("DELETE FROM broker_ingest_jti WHERE expires_at_ms < ?").bind(now).run();
  }
  return json({accepted:true,stored_events:events.length,source_id:"bls_calendar",live_orders_enabled:false});
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (request.method === "OPTIONS") return json({},204);
    if (url.pathname === "/bourseview-probe") {
      if (request.method !== "POST") return json({error:"METHOD_NOT_ALLOWED"},405);
      return bourseViewProbe(request,env);
    }
    if (url.pathname === "/ingest") {
      if (request.method !== "POST") return json({error:"METHOD_NOT_ALLOWED"},405);
      return ingest(request,env);
    }
    if (url.pathname === "/calendar-ingest") {
      if (request.method !== "POST") return json({error:"METHOD_NOT_ALLOWED"},405);
      return ingestBlsCalendar(request,env);
    }
    if (request.method !== "GET") return json({error:"METHOD_NOT_ALLOWED"},405);
    if (url.pathname === "/health") {
      // Liveness must not scan D1 or fail when the account reaches its daily
      // row-read cap. Use /ready for the bounded hot-cache probe.
      return json({
        service:"mofid-broker-market-feed",
        mode:"public-market-data-only",
        liveness:"OK",
        database_query_performed:false,
        live_orders_enabled:false
      });
    }
    if (url.pathname === "/ready") {
      try {
        await ensureHotMarketTable(env);
        const row = await env.DB.prepare(
          "SELECT COUNT(*) AS instruments,MAX(captured_at_ms) AS latest_ms FROM broker_market_hot"
        ).first();
        return json({
          service:"mofid-broker-market-feed",
          readiness:Number(row?.instruments||0)>0 ? "READY" : "CACHE_EMPTY",
          instruments:Number(row?.instruments||0),
          latest_snapshot_ms:row?.latest_ms??null,
          live_orders_enabled:false
        });
      } catch {
        return json({
          service:"mofid-broker-market-feed",
          readiness:"DATABASE_OR_HOT_CACHE_UNAVAILABLE",
          live_orders_enabled:false
        },503);
      }
    }
    if (url.pathname === "/identities") {
      const limit = Math.max(1,Math.min(1000,Number(url.searchParams.get("limit"))||500));
      await ensureHotMarketTable(env);
      // Public instrument identity crosswalk only; this endpoint never returns account or order data.
      const rows = await env.DB.prepare(
        "SELECT tsetmc_ins_code,isin,symbol,market_class,captured_at_ms FROM broker_market_hot WHERE tsetmc_ins_code IS NOT NULL ORDER BY captured_at_ms DESC LIMIT ?"
      ).bind(limit).all();
      return json({rows:rows.results||[],purpose:"PUBLIC_INSTRUMENT_IDENTITY_CACHE_ONLY",live_orders_enabled:false});
    }
    if (url.pathname === "/latest") {
      const limit = Math.max(1,Math.min(1000,Number(url.searchParams.get("limit"))||500));
      await ensureHotMarketTable(env);
      const freshness = Math.max(60,Math.min(1800,Number(url.searchParams.get("freshness_seconds"))||900));
      const cutoff = Date.now()-freshness*1000;
      const rows = await env.DB.prepare(
        "SELECT snapshot_slot_ms,captured_at_ms,trade_date,isin,symbol,tsetmc_ins_code,market_class,last_price,close_price,traded_value_rial,traded_shares,best_bid,best_ask,spread_pct,tsetmc_event_date,tsetmc_event_time,market_watch_age_seconds FROM broker_market_hot WHERE captured_at_ms>=? ORDER BY traded_value_rial DESC LIMIT ?"
      ).bind(cutoff,limit).all();
      return json({rows:rows.results||[],freshness_seconds:freshness,live_orders_enabled:false});
    }
    if (url.pathname === "/universe") {
      const rawDate = url.searchParams.get("trade_date") || "";
      if (!/^[0-9]{8}$/.test(rawDate)) return json({error:"TRADE_DATE_REQUIRED"},400);
      const limit = Math.max(1,Math.min(1000,Number(url.searchParams.get("limit"))||500));
      // This is a same-session identifier crosswalk for daily-history discovery,
      // not a real-time price endpoint. It intentionally includes the day's
      // last observed quote even after the exchange closes.
      const rows = await env.DB.prepare(
        "SELECT b.trade_date,b.isin,b.symbol,b.tsetmc_ins_code,b.market_class,b.last_price,b.traded_value_rial,b.traded_shares,b.captured_at_ms,b.tsetmc_event_date,b.tsetmc_event_time,b.market_watch_age_seconds FROM broker_market_snapshots b JOIN (SELECT isin,MAX(captured_at_ms) AS latest_ms FROM broker_market_snapshots WHERE trade_date=? AND tsetmc_ins_code IS NOT NULL AND tsetmc_event_date=? AND market_watch_age_seconds BETWEEN -60 AND 240 GROUP BY isin) x ON x.isin=b.isin AND x.latest_ms=b.captured_at_ms WHERE b.tsetmc_ins_code IS NOT NULL ORDER BY b.traded_value_rial DESC LIMIT ?"
      ).bind(Number(rawDate),Number(rawDate),limit).all();
      return json({rows:rows.results||[],purpose:"HISTORICAL_UNIVERSE_DISCOVERY_ONLY",live_orders_enabled:false});
    }
    if (url.pathname === "/session-universe") {
      const limit = Math.max(1,Math.min(1000,Number(url.searchParams.get("limit"))||500));
      // Latest persisted broker session, including instruments without a
      // TSETMC identifier. This endpoint is only for daily-history discovery.
      const cutoff = Date.now() - 14 * 24 * 60 * 60 * 1000;
      const latest = await env.DB.prepare(
        "SELECT MAX(trade_date) AS trade_date FROM broker_market_snapshots WHERE captured_at_ms>=?"
      ).bind(cutoff).first();
      const tradeDate = Number(latest?.trade_date || 0);
      if (!Number.isInteger(tradeDate) || tradeDate < 20100101) {
        return json({rows:[],trade_date:null,purpose:"HISTORICAL_UNIVERSE_DISCOVERY_ONLY",live_orders_enabled:false});
      }
      const rows = await env.DB.prepare(
        "SELECT b.trade_date,b.isin,b.symbol,b.tsetmc_ins_code,b.market_class,b.last_price,b.close_price,b.traded_value_rial,b.traded_shares,b.captured_at_ms,b.tsetmc_event_date,b.tsetmc_event_time,b.market_watch_age_seconds FROM broker_market_snapshots b JOIN (SELECT isin,MAX(captured_at_ms) AS latest_ms FROM broker_market_snapshots WHERE trade_date=? AND captured_at_ms>=? GROUP BY isin) x ON x.isin=b.isin AND x.latest_ms=b.captured_at_ms WHERE b.trade_date=? ORDER BY b.traded_value_rial DESC LIMIT ?"
      ).bind(tradeDate,cutoff,tradeDate,limit).all();
      return json({
        rows:rows.results||[],
        trade_date:tradeDate,
        purpose:"HISTORICAL_UNIVERSE_DISCOVERY_ONLY",
        live_orders_enabled:false
      });
    }
    if (url.pathname === "/opportunity-history") {
      const symbolLimit = Math.max(20, Math.min(300, Number(url.searchParams.get("symbols")) || 300));
      const samples = Math.max(6, Math.min(HOT_HISTORY_LIMIT, Number(url.searchParams.get("samples")) || 20));
      // One hot row per ISIN; history samples are packed in a bounded JSON array.
      // This avoids scanning or ranking the multi-day archive on every 5-minute run.
      await ensureHotMarketTable(env);
      const rotationSlot = Math.floor(Date.now() / 180_000);
      const result = await env.DB.prepare(
        "WITH class_ranked AS (" +
          "SELECT isin,market_class,trade_date,traded_value_rial,captured_at_ms,history_json," +
          "ROW_NUMBER() OVER (PARTITION BY market_class ORDER BY traded_value_rial DESC,captured_at_ms DESC,isin) AS class_rank," +
          "COUNT(*) OVER (PARTITION BY market_class) AS class_count," +
          "ROW_NUMBER() OVER (ORDER BY traded_value_rial DESC,captured_at_ms DESC,isin) AS global_rank " +
          "FROM broker_market_hot" +
        "), quota_rows AS (" +
          "SELECT *,CASE market_class WHEN 'equity' THEN 130 WHEN 'gold_silver' THEN 60 " +
          "WHEN 'fixed_income' THEN 80 WHEN 'agriculture' THEN 20 ELSE 10 END AS class_quota " +
          "FROM class_ranked" +
        "), rotated_rows AS (" +
          "SELECT *,CASE WHEN class_count<=class_quota THEN class_rank ELSE " +
          "((class_rank-1-((?*class_quota)%class_count)+class_count)%class_count)+1 END AS rotated_class_rank " +
          "FROM quota_rows" +
        ") SELECT isin,market_class,trade_date,traded_value_rial,captured_at_ms,history_json " +
        "FROM rotated_rows ORDER BY CASE WHEN rotated_class_rank<=class_quota THEN 0 ELSE 1 END,global_rank LIMIT ?"
      ).bind(rotationSlot,symbolLimit).all();
      const selected = result.results || [];
      const rows = [];
      let latestTradeDate = null;
      const classSymbols = {};
      const sessionsByClass = {};
      for (const item of selected) {
        const marketClass = String(item.market_class || "instrument_specific");
        classSymbols[marketClass] = (classSymbols[marketClass] || 0) + 1;
        if (!sessionsByClass[marketClass]) sessionsByClass[marketClass] = new Set();
        sessionsByClass[marketClass].add(Number(item.trade_date));
        latestTradeDate = Math.max(Number(item.trade_date) || 0,latestTradeDate || 0);
        let history = [];
        try {
          history = JSON.parse(String(item.history_json || "[]"));
        } catch {
          history = [];
        }
        if (!Array.isArray(history)) continue;
        for (const point of history.slice(-samples)) {
          if (!point || typeof point !== "object") continue;
          rows.push(point);
        }
      }
      const sessionCounts = Object.fromEntries(
        Object.entries(sessionsByClass).map(([name,dates]) => [name,dates.size])
      );
      rows.sort((a,b) =>
        (Number(a.captured_at_ms)||0) - (Number(b.captured_at_ms)||0) ||
        String(a.isin||"").localeCompare(String(b.isin||""))
      );
      return json({
        rows,
        trade_date:latestTradeDate,
        reference_mode:"LATEST_TRADE_SESSION_PER_INSTRUMENT_UNTIL_ITS_NEXT_SESSION",
        symbol_limit:symbolLimit,
        samples_per_symbol:samples,
        row_count:rows.length,
        symbol_count:selected.length,
        selected_class_symbol_counts:classSymbols,
        selected_class_session_date_counts:sessionCounts,
        selection_policy:"CLASS_STRATIFIED_ROTATING_TURNOVER_FROM_INGESTED_HOT_ROWS",
        purpose:"PUBLIC_PRICE_HISTORY_FOR_OPPORTUNITY_WATCH_ONLY",
        cache_state:selected.length ? "HOT_CACHE" : "EMPTY_OR_WARMING",
        execution_authorized:false,
        live_orders_enabled:false
      });
    }
    if (url.pathname === "/history") {
      const isin=cleanString(url.searchParams.get("isin")||"",40);
      if (!isin) return json({error:"ISIN_REQUIRED"},400);
      const limit=Math.max(1,Math.min(500,Number(url.searchParams.get("limit"))||120));
      const rows=await env.DB.prepare(
        "SELECT snapshot_slot_ms,captured_at_ms,trade_date,isin,symbol,tsetmc_ins_code,market_class,last_price,close_price,traded_value_rial,traded_shares,best_bid,best_ask,spread_pct,tsetmc_event_date,tsetmc_event_time,market_watch_age_seconds FROM broker_market_snapshots WHERE isin=? ORDER BY captured_at_ms DESC LIMIT ?"
      ).bind(isin,limit).all();
      return json({rows:rows.results||[],live_orders_enabled:false});
    }
    return json({error:"NOT_FOUND"},404);
  }
};
