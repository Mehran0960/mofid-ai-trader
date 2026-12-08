const API_BASE = "https://fundai.ir/api/data/v1";
const USER_AGENT = "mofid-fundai-market-feed/1.0";
const WATCHLIST_SIZE = 6;
const MAX_CANDIDATES = 400;
const MARKET_WATCH_CANDIDATES = 50;
const COMPANY_PAGES_MAX = 5;
const HISTORY_DAYS = 60;
const STREAM_TIMEOUT_MS = 6500;
const STREAM_ENDPOINTS = {
  quote: "/stream/quotes/",
  depth: "/stream/depth/",
  flow: "/stream/flow/"
};

function json(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": "no-store",
      "x-content-type-options": "nosniff"
    }
  });
}

function tehranClock(date = new Date()) {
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
  const values = {};
  for (const part of parts) if (part.type !== "literal") values[part.type] = part.value;
  const hour = Number(values.hour);
  const minute = Number(values.minute);
  const totalMinutes = hour * 60 + minute;
  const weekday = values.weekday;
  return {
    date: values.year + "-" + values.month + "-" + values.day,
    time: values.hour + ":" + values.minute + ":" + values.second,
    weekday,
    totalMinutes,
    tradingDay: ["Sat", "Sun", "Mon", "Tue", "Wed"].includes(weekday),
    fundSession: totalMinutes >= 8 * 60 + 45 && totalMinutes <= 15 * 60 + 10,
    bootstrapSession: totalMinutes >= 9 * 60 + 30 && totalMinutes <= 15 * 60 + 10
  };
}

function numberOrNull(value) {
  if (value === null || value === undefined || value === "") return null;
  const valueNumber = Number(value);
  return Number.isFinite(valueNumber) ? valueNumber : null;
}

function safeCode(value, max = 80) {
  const valueString = String(value || "").replace(/[^A-Z0-9_.:-]/gi, "").slice(0, max);
  return valueString || "UNKNOWN";
}

function payloadRows(payload) {
  if (Array.isArray(payload)) return payload;
  if (Array.isArray(payload && payload.data)) return payload.data;
  if (Array.isArray(payload && payload.results)) return payload.results;
  if (Array.isArray(payload && payload.data && payload.data.results)) return payload.data.results;
  return [];
}

function payloadData(payload) {
  return payload && payload.data && !Array.isArray(payload.data) && typeof payload.data === "object"
    ? payload.data : payload;
}

function classifyFund(row) {
  const name = String(row.name || row.company_name || row.title || "");
  const symbol = String(row.symbol || "");
  const fundType = String(row.fund_type || row.asset_class || "");
  const industry = String(row.industry && (row.industry.name || row.industry.name_en) || "");
  const text = name + " " + symbol + " " + fundType + " " + industry;
  if (/طلا|سکه|زر|عیار|نقره|gold/i.test(text)) return "gold";
  if (/درآمد\\s*ثابت|درآمدثابت|سپرده|اوراق|fixed\\s*income/i.test(text)) return "fixed_income";
  if (/سهامی|سهام|مختلط|شاخصی|اهرم|index|equity|leveraged/i.test(text)) return "equity";
  if (/مبتنی\\s*بر\\s*کالا|کالا|زراعت|انرژی|کشاورزی|مستغلات|املاک|commodity|real\\s*estate/i.test(text)) return "alternative";
  return "other_fund";
}

function isFundCandidate(row) {
  const name = String(row.name || row.company_name || row.title || "");
  const board = String(row.board || row.market || "");
  const fundType = String(row.fund_type || "").trim();
  const text = name + " " + board + " " + String(row.symbol || "");
  return Boolean(fundType) || /صندوق|ETF|exchange.?traded.?fund|investment.?fund/i.test(text);
}

function sampleCandidates(rows, max = MAX_CANDIDATES) {
  const order = ["gold", "fixed_income", "equity", "alternative", "other_fund"];
  const groups = new Map(order.map(key => [key, []]));
  for (const row of rows) {
    const group = classifyFund(row);
    if (!groups.has(group)) groups.set(group, []);
    groups.get(group).push(row);
  }
  for (const group of groups.values()) {
    group.sort((a, b) => String(a.symbol || "").localeCompare(String(b.symbol || "")));
  }
  const limits = {gold: 15, fixed_income: 15, equity: 10, alternative: 5, other_fund: 5};
  const sampled = [];
  for (const groupName of order) {
    const values = groups.get(groupName) || [];
    sampled.push(...values.slice(0, limits[groupName]));
  }
  const seen = new Set(sampled.map(x => String(x.slug)));
  if (sampled.length < max) {
    const rest = rows.filter(x => !seen.has(String(x.slug)));
    rest.sort((a, b) => String(a.symbol || "").localeCompare(String(b.symbol || "")));
    sampled.push(...rest.slice(0, max - sampled.length));
  }
  return sampled.slice(0, max);
}

function chooseLiquidFunds(rows) {
  const candidates = rows.map(row => {
    const value = numberOrNull(
      row.value_rial ?? row.traded_value_rial ?? row.total_value_rial ??
      row.value ?? row.traded_value ?? row.turnover_value_rial
    );
    return {
      row,
      value,
      assetClass: classifyFund(row),
      slug: String(row.slug || "").trim(),
      symbol: String(row.symbol || "").trim(),
      name: String(row.name || row.company_name || row.symbol || "").trim()
    };
  }).filter(x =>
    x.slug && x.symbol && x.value !== null && x.value > 0 &&
    x.row.session_open !== false &&
    x.row.is_trading_halted !== true &&
    String(x.row.trading_state || "").toLowerCase() !== "halted"
  );
  candidates.sort((a, b) => b.value - a.value);
  const selected = [];
  const selectedSlugs = new Set();
  const caps = {gold: 2, fixed_income: 2, equity: 1, alternative: 1, other_fund: 1};
  for (const group of ["gold", "fixed_income", "equity", "alternative", "other_fund"]) {
    let count = 0;
    for (const item of candidates) {
      if (item.assetClass !== group || count >= caps[group] || selected.length >= WATCHLIST_SIZE) continue;
      if (selectedSlugs.has(item.slug)) continue;
      selected.push(item);
      selectedSlugs.add(item.slug);
      count++;
    }
  }
  for (const item of candidates) {
    if (selected.length >= WATCHLIST_SIZE) break;
    if (selectedSlugs.has(item.slug)) continue;
    selected.push(item);
    selectedSlugs.add(item.slug);
  }
  return selected.slice(0, WATCHLIST_SIZE);
}

function readStreamTimestamp(value, fallback) {
  for (const field of ["read_at", "changed_at", "updated_at", "timestamp", "at", "time"]) {
    const candidate = value && value[field];
    if (typeof candidate === "number" && Number.isFinite(candidate)) {
      return candidate < 100000000000 ? candidate * 1000 : candidate;
    }
    if (typeof candidate === "string") {
      const ms = Date.parse(candidate);
      if (Number.isFinite(ms)) return ms;
    }
  }
  return fallback;
}

function extractSseBlock(block) {
  let eventName = "message";
  const data = [];
  for (const line of block.split("\n")) {
    if (line.startsWith("event:")) eventName = line.slice(6).trim();
    else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
  }
  if (!data.length) return {eventName, value: null};
  try {
    return {eventName, value: JSON.parse(data.join("\n"))};
  } catch {
    return {eventName, value: null};
  }
}

async function fundaiGet(env, path, options = {}) {
  const key = typeof env.FUNDAI_API_KEY === "string" ? env.FUNDAI_API_KEY.trim() : "";
  if (!key) return {ok:false, code:"API_KEY_NOT_CONFIGURED", status:0, body:null, credits:null};
  const headers = {
    "authorization": "Bearer " + key,
    "accept": options.accept || "application/json",
    "user-agent": USER_AGENT
  };
  if (options.idempotencyKey) headers["Idempotency-Key"] = options.idempotencyKey;
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), options.timeoutMs || 12000);
  try {
    const response = await fetch(API_BASE + path, {
      method: "GET",
      headers,
      signal: controller.signal,
      redirect: "follow"
    });
    const text = await response.text();
    let body = null;
    if (text) {
      try { body = JSON.parse(text); }
      catch { body = {raw_excerpt:text.slice(0,1200)}; }
    }
    return {
      ok: response.ok,
      status: response.status,
      code: response.ok ? "OK" : safeCode(body && (body.error || body.code || body.message) || ("HTTP_" + response.status)),
      body,
      credits: numberOrNull(response.headers.get("x-credits-remaining")),
      charged: numberOrNull(response.headers.get("x-credits-charged")),
      requestId: response.headers.get("x-request-id")
    };
  } catch (error) {
    return {
      ok:false,
      status:0,
      code: error && error.name === "AbortError" ? "REQUEST_TIMEOUT" : "NETWORK_ERROR",
      body:null,
      credits:null,
      charged:null,
      requestId:null
    };
  } finally {
    clearTimeout(timeout);
  }
}

async function logRun(env, runId, values) {
  await env.DB.prepare(
    "INSERT OR REPLACE INTO fundai_monitor_runs (run_id,started_at_ms,completed_at_ms,tehran_date,tehran_time,status,result_code,credits_remaining,candidates_count,watchlist_count,quote_events,depth_events,flow_events,duration_ms) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
  ).bind(
    runId, values.startedAt, values.completedAt ?? null, values.tehranDate,
    values.tehranTime, values.status, values.code,
    values.credits ?? null, values.candidates ?? 0, values.watchlist ?? 0,
    values.quotes ?? 0, values.depth ?? 0, values.flow ?? 0,
    values.durationMs ?? null
  ).run();
}

async function updateControl(env, values) {
  await env.DB.prepare(
    "UPDATE fundai_api_control SET last_me_at_ms=COALESCE(?,last_me_at_ms),credits_remaining=COALESCE(?,credits_remaining),sandbox=COALESCE(?,sandbox),bootstrap_date=COALESCE(?,bootstrap_date),bootstrap_status=COALESCE(?,bootstrap_status),last_cleanup_at_ms=COALESCE(?,last_cleanup_at_ms),updated_at_ms=? WHERE id=1"
  ).bind(
    values.lastMeAt ?? null,
    values.credits ?? null,
    values.sandbox === undefined ? null : (values.sandbox ? 1 : 0),
    values.bootstrapDate ?? null,
    values.bootstrapStatus ?? null,
    values.lastCleanupAt ?? null,
    Date.now()
  ).run();
}

async function getAccountInfo(env, nowMs, force = false) {
  const control = await env.DB.prepare(
    "SELECT last_me_at_ms,credits_remaining,sandbox FROM fundai_api_control WHERE id=1"
  ).first();
  if (!force && Number(control?.last_me_at_ms || 0) > nowMs - 15 * 60 * 1000) {
    return {
      ok:true,
      cached:true,
      credits:numberOrNull(control?.credits_remaining),
      sandbox:Number(control?.sandbox || 0) === 1,
      code:"CACHED_ACCOUNT_STATUS"
    };
  }
  const result = await fundaiGet(env, "/me/", {timeoutMs:10000});
  if (!result.ok) return {ok:false,code:result.code,credits:null,sandbox:false};
  const data = payloadData(result.body) || {};
  const key = data.key || {};
  const credits = numberOrNull(data.credits);
  const sandbox = key.sandbox === true;
  await updateControl(env, {
    lastMeAt:nowMs,
    credits:result.credits ?? credits,
    sandbox
  });
  return {ok:true,cached:false,credits:result.credits ?? credits,sandbox,code:"ACCOUNT_OK"};
}

async function loadCompanyCandidates(env, tehranDate) {
  const current = await env.DB.prepare("SELECT COUNT(*) AS n FROM fundai_candidates").first();
  if (Number(current?.n || 0) >= 6) {
    const rows = await env.DB.prepare(
      "SELECT slug,symbol,name,board,asset_class,raw_json FROM fundai_candidates ORDER BY asset_class,symbol LIMIT 1000"
    ).all();
    return {ok:true,rows:rows.results || [],code:"CATALOG_CACHED"};
  }

  const collected = [];
  let cursor = null;
  let page = 0;
  while (page < COMPANY_PAGES_MAX && collected.length < MAX_CANDIDATES) {
    const params = new URLSearchParams();
    params.set("limit","1000");
    if (cursor) params.set("cursor",cursor);
    const idempotencyKey = "mofid-companies-" + tehranDate + "-" + String(page + 1);
    const result = await fundaiGet(env,"/companies/?" + params.toString(),{
      idempotencyKey,
      timeoutMs:15000
    });
    if (!result.ok) return {ok:false,rows:[],code:"COMPANIES_" + result.code};
    const data = payloadRows(result.body);
    for (const row of data) {
      if (!row || typeof row !== "object" || !isFundCandidate(row)) continue;
      const slug = String(row.slug || "").trim();
      const symbol = String(row.symbol || row.ticker || "").trim();
      const name = String(row.name || row.company_name || row.title || symbol).trim();
      if (!slug || !symbol || !name) continue;
      collected.push({
        slug,symbol,name,
        board:String(row.board || row.market || "").slice(0,120),
        assetClass:classifyFund(row),
        raw:JSON.stringify(row).slice(0,6000)
      });
    }
    cursor = result.body && (result.body.next_cursor || result.body.meta?.next_cursor) || null;
    page++;
    if (!cursor || collected.length >= MAX_CANDIDATES) break;
  }

  if (collected.length) {
    const statements = collected.slice(0,MAX_CANDIDATES).map(row => env.DB.prepare(
      "INSERT OR REPLACE INTO fundai_candidates (slug,symbol,name,board,asset_class,raw_json,captured_at_ms) VALUES (?,?,?,?,?,?,?)"
    ).bind(row.slug,row.symbol,row.name,row.board,row.assetClass,row.raw,Date.now()));
    for (let i=0;i<statements.length;i+=50) await env.DB.batch(statements.slice(i,i+50));
  }

  const stored = await env.DB.prepare(
    "SELECT slug,symbol,name,board,asset_class,raw_json FROM fundai_candidates ORDER BY asset_class,symbol LIMIT 1000"
  ).all();
  return {
    ok:(stored.results || []).length >= 6,
    rows:stored.results || [],
    code:(stored.results || []).length >= 6 ? "ETF_CANDIDATES_FOUND" : "TOO_FEW_FUND_CANDIDATES"
  };
}

async function selectAndPersistWatchlist(env, tehranDate, creditsBefore) {
  const catalog = await loadCompanyCandidates(env,tehranDate);
  if (!catalog.ok) { await updateControl(env,{bootstrapDate:tehranDate,bootstrapStatus:catalog.code}); return {ok:false,code:catalog.code,candidates:catalog.rows.length,watchlist:0,credits:creditsBefore}; }
  const candidates = sampleCandidates(catalog.rows,MARKET_WATCH_CANDIDATES);
  if (candidates.length < 6) { await updateControl(env,{bootstrapDate:tehranDate,bootstrapStatus:"TOO_FEW_SAMPLE_CANDIDATES"}); return {ok:false,code:"TOO_FEW_SAMPLE_CANDIDATES",candidates:candidates.length,watchlist:0,credits:creditsBefore}; }
  if (creditsBefore === null || creditsBefore < 73) {
    await updateControl(env,{bootstrapDate:tehranDate,bootstrapStatus:"CREDITS_BELOW_BOOTSTRAP_GUARD"});
    return {ok:false,code:"CREDITS_BELOW_BOOTSTRAP_GUARD",candidates:candidates.length,watchlist:0,credits:creditsBefore};
  }

  const symbols = candidates.map(x => String(x.symbol)).join(",");
  const stateKey = "mofid-trading-state-" + tehranDate;
  const tradingState = await fundaiGet(env,"/market/trading-state/?" + new URLSearchParams({symbols}),{
    idempotencyKey:stateKey,
    timeoutMs:12000
  });
  if (!tradingState.ok) {
    return {ok:false,code:"TRADING_STATE_" + tradingState.code,candidates:candidates.length,watchlist:0,credits:tradingState.credits ?? creditsBefore};
  }
  const stateRows = payloadRows(tradingState.body);
  const active = stateRows.some(row =>
    String(row.trading_state || "").toLowerCase() === "trading" ||
    row.session_open === true ||
    row.is_trading === true
  );
  if (!active) {
    await updateControl(env,{bootstrapDate:tehranDate,bootstrapStatus:"MARKET_CLOSED"});
    return {ok:false,code:"MARKET_CLOSED_OR_NO_ACTIVE_FUND",candidates:candidates.length,watchlist:0,credits:tradingState.credits ?? creditsBefore};
  }

  const attemptDate = await env.DB.prepare(
    "SELECT bootstrap_date FROM fundai_api_control WHERE id=1"
  ).first();
  if (String(attemptDate?.bootstrap_date || "") === tehranDate) {
    return {ok:false,code:"BOOTSTRAP_ALREADY_ATTEMPTED_TODAY",candidates:candidates.length,watchlist:0,credits:tradingState.credits ?? creditsBefore};
  }
  await updateControl(env,{bootstrapStatus:"MARKET_WATCH_IN_PROGRESS"});

  const watch = await fundaiGet(env,"/market/watch/?" + new URLSearchParams({symbols}),{
    idempotencyKey:"mofid-etf-market-watch-" + tehranDate,
    timeoutMs:18000
  });
  if (!watch.ok) {
    await updateControl(env,{bootstrapStatus:"MARKET_WATCH_" + watch.code});
    return {ok:false,code:"MARKET_WATCH_" + watch.code,candidates:candidates.length,watchlist:0,credits:watch.credits ?? tradingState.credits ?? creditsBefore};
  }
  await updateControl(env,{bootstrapDate:tehranDate,bootstrapStatus:"MARKET_WATCH_RECEIVED"});
  const meta = watch.body && watch.body.meta || {};
  const stale = meta.stale && meta.stale !== false;
  if (meta.market_open !== true || stale) {
    await updateControl(env,{bootstrapStatus:"MARKET_WATCH_NOT_FRESH"});
    return {ok:false,code:"MARKET_WATCH_NOT_FRESH",candidates:candidates.length,watchlist:0,credits:watch.credits ?? creditsBefore};
  }

  const candidateMap = new Map(candidates.map(row => [String(row.slug),row]));
  const marketRows = payloadRows(watch.body).map(row => {
    const candidate = candidateMap.get(String(row.slug || ""));
    return {
      ...row,
      asset_class: candidate?.asset_class || row.asset_class,
      fund_type: candidate?.fund_type || row.fund_type
    };
  });
  const selected = chooseLiquidFunds(marketRows);
  if (selected.length < 3) {
    await updateControl(env,{bootstrapStatus:"MARKET_WATCH_TOO_FEW_LIQUID_FUNDS"});
    return {ok:false,code:"TOO_FEW_LIQUID_FUNDS",candidates:candidates.length,watchlist:selected.length,credits:watch.credits ?? creditsBefore};
  }

  await env.DB.prepare("DELETE FROM fundai_watchlist").run();
  const statements = selected.map((item,index) => env.DB.prepare(
    "INSERT INTO fundai_watchlist (slug,symbol,name,asset_class,value_rial,selection_rank,selected_at_ms,active) VALUES (?,?,?,?,?,?,?,1)"
  ).bind(item.slug,item.symbol,item.name,item.assetClass,item.value,index+1,Date.now()));
  await env.DB.batch(statements);
  await updateControl(env,{bootstrapStatus:"WATCHLIST_SELECTED"});

  let successfulHistory = 0;
  const creditsAfterWatch = watch.credits ?? tradingState.credits ?? creditsBefore;
  const expectedHistoryCost = selected.length * Math.ceil(HISTORY_DAYS / 10);
  if (creditsAfterWatch !== null && creditsAfterWatch >= expectedHistoryCost + 6) {
    for (const item of selected) {
      const exists = await env.DB.prepare(
        "SELECT COUNT(*) AS n FROM fundai_prices_history WHERE slug=?"
      ).bind(item.slug).first();
      if (Number(exists?.n || 0) >= Math.min(HISTORY_DAYS,30)) {
        successfulHistory++;
        continue;
      }
      const result = await fundaiGet(
        env,
        "/companies/" + encodeURIComponent(item.slug) + "/prices/?" + new URLSearchParams({limit:String(HISTORY_DAYS)}),
        {
          idempotencyKey:"mofid-prices-" + tehranDate + "-" + item.slug + "-" + HISTORY_DAYS,
          timeoutMs:15000
        }
      );
      if (!result.ok) continue;
      const bars = payloadRows(result.body);
      if (!bars.length) continue;
      const inserts = bars.map((bar,index) => {
        const dateKey = String(
          bar.date || bar.trade_date || bar.tradeDate || bar.dEven || bar.time || ("row-" + index)
        );
        return env.DB.prepare(
          "INSERT OR REPLACE INTO fundai_prices_history (slug,bar_key,captured_at_ms,raw_json) VALUES (?,?,?,?)"
        ).bind(item.slug,dateKey,Date.now(),JSON.stringify(bar).slice(0,5000));
      });
      for (let i=0;i<inserts.length;i+=80) await env.DB.batch(inserts.slice(i,i+80));
      successfulHistory++;
      if (result.credits !== null) await updateControl(env,{credits:result.credits});
    }
  }

  const remaining = await env.DB.prepare("SELECT COUNT(*) AS n FROM fundai_watchlist WHERE active=1").first();
  await updateControl(env,{
    bootstrapStatus:successfulHistory === selected.length ? "READY" : "READY_HISTORY_PARTIAL",
    credits:watch.credits ?? tradingState.credits ?? creditsBefore
  });
  return {
    ok:true,
    code:successfulHistory === selected.length ? "WATCHLIST_AND_HISTORY_READY" : "WATCHLIST_READY_HISTORY_PARTIAL",
    candidates:candidates.length,
    watchlist:Number(remaining?.n || selected.length),
    credits:watch.credits ?? tradingState.credits ?? creditsBefore
  };
}

async function collectSse(env, eventType, watchlist, nowMs) {
  const symbols = watchlist.map(x => x.slug).join(",");
  const params = new URLSearchParams({symbols});
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(),STREAM_TIMEOUT_MS);
  const output = new Map();
  let status = null;
  let errorCode = null;
  let remainingCredits = null;
  try {
    const response = await fetch(API_BASE + STREAM_ENDPOINTS[eventType] + "?" + params.toString(), {
      method:"GET",
      headers:{
        "authorization":"Bearer " + env.FUNDAI_API_KEY,
        "accept":"text/event-stream",
        "cache-control":"no-cache",
        "user-agent":USER_AGENT
      },
      signal:controller.signal
    });
    remainingCredits = numberOrNull(response.headers.get("x-credits-remaining"));
    if (!response.ok || !response.body) {
      const text = await response.text().catch(() => "");
      return {events:[],status:null,errorCode:"STREAM_HTTP_" + response.status + "_" + safeCode(text.slice(0,40)),credits:remainingCredits};
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let finished = false;
    while (!finished && output.size < watchlist.length) {
      const chunk = await reader.read();
      if (chunk.done) break;
      buffer += decoder.decode(chunk.value,{stream:true});
      buffer = buffer.replace(/\r\n/g,"\n");
      let boundary = buffer.indexOf("\n\n");
      while (boundary >= 0) {
        const block = buffer.slice(0,boundary);
        buffer = buffer.slice(boundary+2);
        boundary = buffer.indexOf("\n\n");
        const parsed = extractSseBlock(block);
        const item = parsed.value;
        if (!item || typeof item !== "object") continue;
        if (parsed.eventName === "status") {
          status = item;
          if (item.market_open === false) finished = true;
          continue;
        }
        if (parsed.eventName === "error") {
          errorCode = safeCode(item.error || item.code || "STREAM_ERROR");
          finished = true;
          continue;
        }
        const slug = String(item.slug || "").trim();
        if (!slug) continue;
        output.set(slug,item);
        if (output.size >= watchlist.length) finished = true;
      }
    }
    try { await reader.cancel(); } catch {}
    return {events:Array.from(output.entries()).map(([slug,value])=>({slug,value})),status,errorCode,credits:remainingCredits};
  } catch (error) {
    return {
      events:Array.from(output.entries()).map(([slug,value])=>({slug,value})),
      status,
      errorCode:error && error.name === "AbortError" ? (output.size ? "STREAM_TIMEOUT_PARTIAL" : "STREAM_TIMEOUT_NO_DATA") : "STREAM_FETCH_ERROR",
      credits:remainingCredits
    };
  } finally {
    clearTimeout(timeout);
    controller.abort();
  }
}

async function persistStreamEvents(env, eventType, stream, nowMs) {
  const statements = [];
  for (const entry of stream.events || []) {
    const item = entry.value;
    const sourceAt = readStreamTimestamp(item,nowMs);
    const stale = stream.status && (stream.status.stale === true ||
      String(stream.status.stale || "").toLowerCase() === "source-unavailable");
    const symbol = String(item.symbol || "").slice(0,80);
    const eventId = eventType + "|" + entry.slug + "|" + String(sourceAt);
    const raw = JSON.stringify(item).slice(0,12000);
    statements.push(env.DB.prepare(
      "INSERT OR REPLACE INTO fundai_live_events (event_id,event_type,slug,symbol,source_at_ms,captured_at_ms,is_stale,last_price_rial,close_price_rial,last_change_pct,close_change_pct,value_rial,volume,trades,individual_net_flow_rial,raw_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
    ).bind(
      eventId,eventType,entry.slug,symbol,sourceAt,nowMs,stale ? 1 : 0,
      numberOrNull(item.last_price_rial),
      numberOrNull(item.close_price_rial),
      numberOrNull(item.last_change_pct),
      numberOrNull(item.close_change_pct),
      numberOrNull(item.value_rial),
      numberOrNull(item.volume),
      numberOrNull(item.trades),
      numberOrNull(item.individual_net_flow_rial),
      raw
    ));
  }
  for (let i=0;i<statements.length;i+=50) await env.DB.batch(statements.slice(i,i+50));
  return statements.length;
}

async function cleanupOldData(env, nowMs) {
  const control = await env.DB.prepare(
    "SELECT last_cleanup_at_ms FROM fundai_api_control WHERE id=1"
  ).first();
  if (Number(control?.last_cleanup_at_ms || 0) > nowMs - 6 * 60 * 60 * 1000) return;
  const cutoff = nowMs - 45 * 24 * 60 * 60 * 1000;
  await env.DB.batch([
    env.DB.prepare("DELETE FROM fundai_live_events WHERE captured_at_ms<?").bind(cutoff),
    env.DB.prepare("DELETE FROM fundai_monitor_runs WHERE started_at_ms<?").bind(cutoff),
    env.DB.prepare("UPDATE fundai_api_control SET last_cleanup_at_ms=?,updated_at_ms=? WHERE id=1").bind(nowMs,nowMs)
  ]);
}

async function runScheduled(env, controller) {
  const startedAt = Date.now();
  const runId = String(startedAt);
  const clock = tehranClock(new Date(startedAt));
  let run = {
    startedAt,tehranDate:clock.date,tehranTime:clock.time,status:"SKIPPED",
    code:"OUTSIDE_FUND_SESSION",credits:null,candidates:0,watchlist:0,
    quotes:0,depth:0,flow:0
  };

  if (!clock.tradingDay || !clock.fundSession) {
    await logRun(env,runId,{...run,completedAt:Date.now(),durationMs:Date.now()-startedAt});
    return;
  }

  const key = typeof env.FUNDAI_API_KEY === "string" ? env.FUNDAI_API_KEY.trim() : "";
  if (!key) {
    run.code = "API_KEY_NOT_CONFIGURED";
    run.status = "BLOCKED";
    await logRun(env,runId,{...run,completedAt:Date.now(),durationMs:Date.now()-startedAt});
    return;
  }

  const lock = await env.DB.prepare(
    "UPDATE fundai_api_control SET last_started_at_ms=?,updated_at_ms=? WHERE id=1 AND last_started_at_ms<=?"
  ).bind(startedAt,startedAt,startedAt-55000).run();
  if (Number(lock?.meta?.changes || 0) !== 1) {
    run.code = "RUN_LOCKED";
    run.status = "SKIPPED";
    await logRun(env,runId,{...run,completedAt:Date.now(),durationMs:Date.now()-startedAt});
    return;
  }

  try {
    const account = await getAccountInfo(env,startedAt,false);
    if (!account.ok) {
      run.code = "FUNDAI_ACCOUNT_" + account.code;
      run.status = "BLOCKED";
      await logRun(env,runId,{...run,completedAt:Date.now(),durationMs:Date.now()-startedAt});
      return;
    }
    run.credits = account.credits;
    if (account.sandbox) {
      run.code = "SANDBOX_KEY_NOT_LIVE_DATA";
      run.status = "BLOCKED";
      await logRun(env,runId,{...run,completedAt:Date.now(),durationMs:Date.now()-startedAt});
      return;
    }

    let watch = await env.DB.prepare(
      "SELECT slug,symbol,name,asset_class,value_rial,selection_rank FROM fundai_watchlist WHERE active=1 ORDER BY selection_rank"
    ).all();
    if (!(watch.results || []).length) {
      if (!clock.bootstrapSession) {
        run.code = "WAITING_FOR_MARKET_OPEN_CONFIRMATION";
        run.status = "WAITING";
        await logRun(env,runId,{...run,completedAt:Date.now(),durationMs:Date.now()-startedAt});
        return;
      }
      const attempt = await env.DB.prepare(
        "SELECT bootstrap_date FROM fundai_api_control WHERE id=1"
      ).first();
      if (String(attempt?.bootstrap_date || "") !== clock.date) {
        const bootstrap = await selectAndPersistWatchlist(env,clock.date,account.credits);
        run.code = bootstrap.code;
        run.candidates = bootstrap.candidates || 0;
        run.watchlist = bootstrap.watchlist || 0;
        run.credits = bootstrap.credits ?? run.credits;
        if (!bootstrap.ok) {
          run.status = "WAITING";
          await logRun(env,runId,{...run,completedAt:Date.now(),durationMs:Date.now()-startedAt});
          return;
        }
        watch = await env.DB.prepare(
          "SELECT slug,symbol,name,asset_class,value_rial,selection_rank FROM fundai_watchlist WHERE active=1 ORDER BY selection_rank"
        ).all();
      } else {
        run.code = "BOOTSTRAP_ALREADY_ATTEMPTED_TODAY";
        run.status = "WAITING";
        await logRun(env,runId,{...run,completedAt:Date.now(),durationMs:Date.now()-startedAt});
        return;
      }
    }

    const watchlist = watch.results || [];
    run.watchlist = watchlist.length;
    if (watchlist.length < 3) {
      run.code = "WATCHLIST_TOO_SMALL";
      run.status = "BLOCKED";
      await logRun(env,runId,{...run,completedAt:Date.now(),durationMs:Date.now()-startedAt});
      return;
    }

    const creditsBeforeStreams = numberOrNull(run.credits);
    const expectedDailyStreamCost = watchlist.length * 3 * 0.2;
    if (creditsBeforeStreams === null || creditsBeforeStreams < expectedDailyStreamCost + 1) {
      run.code = "LOW_CREDITS_STREAM_GUARD";
      run.status = "BLOCKED";
      await logRun(env,runId,{...run,completedAt:Date.now(),durationMs:Date.now()-startedAt});
      return;
    }

    const quoted = await collectSse(env,"quote",watchlist,startedAt);
    const depth = await collectSse(env,"depth",watchlist,startedAt);
    const flow = await collectSse(env,"flow",watchlist,startedAt);
    run.quotes = await persistStreamEvents(env,"quote",quoted,startedAt);
    run.depth = await persistStreamEvents(env,"depth",depth,startedAt);
    run.flow = await persistStreamEvents(env,"flow",flow,startedAt);
    run.credits = flow.credits ?? depth.credits ?? quoted.credits ?? run.credits;
    await updateControl(env,{credits:run.credits});

    const anyData = run.quotes + run.depth + run.flow > 0;
    const complete = run.quotes >= watchlist.length && run.depth >= watchlist.length && run.flow >= watchlist.length;
    run.status = complete ? "OK" : (anyData ? "PARTIAL" : "NO_DATA");
    run.code = complete ? "LIVE_STREAMS_CAPTURED" :
      [quoted.errorCode,depth.errorCode,flow.errorCode].filter(Boolean).join("|").slice(0,80) ||
      (anyData ? "PARTIAL_STREAM_COVERAGE" : "NO_STREAM_EVENTS");

    await cleanupOldData(env,startedAt);
    await logRun(env,runId,{...run,completedAt:Date.now(),durationMs:Date.now()-startedAt});
  } catch (error) {
    run.status = "FAILED";
    run.code = safeCode(error && error.message || "SCHEDULED_RUN_FAILED");
    await logRun(env,runId,{...run,completedAt:Date.now(),durationMs:Date.now()-startedAt});
  }
}

export default {
  async scheduled(controller,env,ctx) {
    return runScheduled(env,controller);
  },
  async fetch(request,env) {
    const url = new URL(request.url);
    if (request.method === "GET" && url.pathname === "/health") {
      const [control,run,count] = await Promise.all([
        env.DB.prepare("SELECT last_me_at_ms,credits_remaining,sandbox,bootstrap_date,bootstrap_status FROM fundai_api_control WHERE id=1").first(),
        env.DB.prepare("SELECT started_at_ms,completed_at_ms,status,result_code,credits_remaining,watchlist_count,quote_events,depth_events,flow_events FROM fundai_monitor_runs ORDER BY started_at_ms DESC LIMIT 1").first(),
        env.DB.prepare("SELECT COUNT(*) AS n FROM fundai_watchlist WHERE active=1").first()
      ]);
      return json({
        service:"mofid-fundai-market-feed",
        mode:"READ_ONLY_MARKET_DATA",
        api_key_configured:Boolean(env.FUNDAI_API_KEY),
        sandbox_key:Number(control?.sandbox || 0) === 1,
        credits_remaining:control?.credits_remaining ?? null,
        bootstrap_status:control?.bootstrap_status ?? "NOT_STARTED",
        watchlist_count:Number(count?.n || 0),
        last_run:run || null,
        live_orders_enabled:false
      });
    }
    return json({error:"not_found"},404);
  }
};