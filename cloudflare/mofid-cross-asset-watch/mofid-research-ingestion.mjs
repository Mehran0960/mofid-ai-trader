const FLOW_URL = "https://raw.githubusercontent.com/Mehran0960/mofid-ai-trader/main/data/latest-afterhours-flow-scan.json";
const DAILY_URL = "https://raw.githubusercontent.com/Mehran0960/mofid-ai-trader/main/data/latest-daily-opportunity-scan.json";
const MAX_REPORT_AGE_MS = 72 * 60 * 60 * 1000;
const MAX_OBSERVATIONS = 250;
const ALLOWED_ASSET_CLASSES = new Set([
  "equity", "commodity", "fund_other", "gold_fund",
  "fixed_income", "energy", "fixed_income_fund"
]);
const ALLOWED_FLOW_SIGNALS = new Set([
  "SUSTAINED_LEGAL_ACCUMULATION",
  "SUSTAINED_LEGAL_DISTRIBUTION",
  "MIXED_OR_UNCONFIRMED",
  "INSUFFICIENT_HISTORY"
]);

function finite(value) {
  return typeof value === "number" && Number.isFinite(value);
}

function safeJson(value) {
  try { return JSON.stringify(value); } catch { return "{}"; }
}

function tehranDate(timestampMs) {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Tehran", year: "numeric", month: "2-digit", day: "2-digit"
  }).formatToParts(new Date(timestampMs));
  const map = Object.fromEntries(parts.filter(x => x.type !== "literal").map(x => [x.type, x.value]));
  return map.year + "-" + map.month + "-" + map.day;
}

function dateText(value) {
  const raw = String(value ?? "").replaceAll("-", "");
  if (!/^\d{8}$/.test(raw)) return null;
  const date = raw.slice(0, 4) + "-" + raw.slice(4, 6) + "-" + raw.slice(6, 8);
  return Number.isFinite(Date.parse(date + "T00:00:00Z")) ? date : null;
}

function reportTimestamp(report) {
  const timestamp = Date.parse(String(report?.generated_at_tehran || ""));
  return Number.isFinite(timestamp) ? timestamp : null;
}

async function fetchReport(url, nowMs) {
  try {
    const response = await fetch(url, {
      method: "GET",
      headers: { accept: "application/json" },
      redirect: "follow",
      signal: AbortSignal.timeout(8000)
    });
    if (!response.ok) return { status: "NOT_AVAILABLE", http_status: response.status };
    const report = await response.json();
    const capturedAtMs = reportTimestamp(report);
    if (!capturedAtMs || capturedAtMs > nowMs + 5 * 60_000 ||
        nowMs - capturedAtMs > MAX_REPORT_AGE_MS) {
      return { status: "REJECTED", error_code: "REPORT_TIMESTAMP_INVALID_OR_STALE" };
    }
    return { status: "FETCHED", report, captured_at_ms: capturedAtMs };
  } catch (error) {
    return { status: "NOT_AVAILABLE", error_code: String(error?.name || "FETCH_FAILED").slice(0, 80) };
  }
}

export function validateFlowReport(report, nowMs) {
  if (!report || report.data_status !== "DATA_COVERAGE_OK" ||
      report.source !== "TSETMC market-watch + full historical ClientType series" ||
      report.live_orders_enabled !== false || report.broker_orders_submitted !== false) {
    return { ok: false, error_code: "FLOW_REPORT_CONTRACT_INVALID" };
  }
  const timestamp = reportTimestamp(report);
  const universe = report.market_universe;
  if (!timestamp || timestamp > nowMs + 5 * 60_000 || nowMs - timestamp > MAX_REPORT_AGE_MS ||
      !universe || !Number.isInteger(universe.selected_instruments) ||
      universe.selected_instruments < 1 || universe.selected_instruments > MAX_OBSERVATIONS ||
      !Number.isInteger(universe.successful_history_requests) ||
      universe.successful_history_requests < 1 ||
      universe.successful_history_requests > universe.selected_instruments ||
      !Array.isArray(report.observations) ||
      report.observations.length < 1 || report.observations.length > MAX_OBSERVATIONS ||
      !report.asset_flows || typeof report.asset_flows !== "object") {
    return { ok: false, error_code: "FLOW_REPORT_FIELDS_INVALID" };
  }
  const observedDates = [...new Set(report.observations
    .map(row => dateText(row?.to_date)).filter(Boolean))];
  const tradeDate = observedDates.length === 1 ? observedDates[0] : null;
  if (!tradeDate || report.observations.some(row => {
    if (!/^[0-9]{5,24}$/.test(String(row?.ins_code || "")) ||
        !String(row?.symbol || "").trim() ||
        !ALLOWED_ASSET_CLASSES.has(row?.asset_class) ||
        !ALLOWED_FLOW_SIGNALS.has(row?.signal) ||
        row?.order_candidate !== false ||
        !Number.isInteger(row?.sessions) || row.sessions < 1 || row.sessions > 5) return true;
    const values = [row?.legal_net_flow_rial, row?.real_net_flow_rial, row?.turnover_rial_estimate];
    if (row.signal === "INSUFFICIENT_HISTORY") {
      return values.some(value => value != null && !finite(value));
    }
    return values.some(value => !finite(value)) ||
      !finite(row?.legal_net_turnover_pct) || !finite(row?.real_net_turnover_pct);
  })) {
    return { ok: false, error_code: "FLOW_OBSERVATION_INVALID" };
  }
  for (const [assetClass, row] of Object.entries(report.asset_flows)) {
    if (!ALLOWED_ASSET_CLASSES.has(assetClass) ||
        !Number.isInteger(row?.instrument_count) ||
        !finite(row?.legal_net_turnover_pct) ||
        !finite(row?.real_net_turnover_pct) ||
        !finite(row?.selected_turnover_coverage_pct) ||
        row.selected_turnover_coverage_pct < 0 || row.selected_turnover_coverage_pct > 100) {
      return { ok: false, error_code: "FLOW_ASSET_SUMMARY_INVALID" };
    }
  }
  const ageSeconds = Number(report.freshness?.age_seconds);
  if (report.freshness?.status === "FRESH" ||
      !Number.isFinite(ageSeconds) || ageSeconds < 0 || ageSeconds > 24 * 60 * 60) {
    return { ok: false, error_code: "FLOW_MARKET_WATCH_CLOSE_GATE_INVALID" };
  }
  return { ok: true, tradeDate, capturedAtMs: timestamp };
}

export function validateDailyReport(report, nowMs) {
  const timestamp = reportTimestamp(report);
  const tradeDate = dateText(report?.market_date);
  if (!report || !tradeDate || !timestamp ||
      timestamp > nowMs + 5 * 60_000 || nowMs - timestamp > MAX_REPORT_AGE_MS ||
      report.live_orders_enabled !== false ||
      report.private_account_data_used !== false ||
      !Array.isArray(report.candidates) || report.candidates.length > 50 ||
      !report.paper_strategy) {
    return { ok: false, error_code: "DAILY_REPORT_CONTRACT_INVALID" };
  }
  for (const candidate of report.candidates) {
    if (!String(candidate?.symbol || "").trim() ||
        !["trend_confluence", "breakout_20", "trend_pullback", "momentum_20", "mean_reversion"].includes(candidate?.strategy) ||
        candidate?.paper_eligible !== false ||
        !finite(candidate?.last_close) ||
        !finite(candidate?.entry_min) || !finite(candidate?.entry_max) ||
        !finite(candidate?.stop_reference) || !finite(candidate?.target_reference)) {
      return { ok: false, error_code: "DAILY_CANDIDATE_INVALID" };
    }
  }
  return { ok: true, tradeDate, capturedAtMs: timestamp };
}

async function persistFlowReport(env, report, validation) {
  const { tradeDate, capturedAtMs } = validation;
  const scanId = "mofid-flow-" + tradeDate + "-" + capturedAtMs;
  const existing = await env.DB.prepare(
    "SELECT scan_id FROM mofid_flow_scan_runs WHERE scan_id=?"
  ).bind(scanId).first();
  if (existing) return { status: "UNCHANGED", scan_id: scanId, observation_count: 0 };

  const u = report.market_universe;
  const freshness = report.freshness || {};
  await env.DB.prepare(
    "INSERT OR IGNORE INTO mofid_flow_scan_runs " +
    "(scan_id,trade_date,generated_at_ms,source,freshness_status,latest_event_time,market_watch_age_seconds," +
    "eligible_instruments,selected_instruments,successful_history_requests,failed_history_requests," +
    "history_request_coverage_pct,live_orders_enabled,broker_orders_submitted,raw_json) " +
    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,0,0,?)"
  ).bind(
    scanId, tradeDate, capturedAtMs, report.source, freshness.status || null,
    freshness.latest_event_time || null, Math.trunc(Number(freshness.age_seconds) || 0),
    Number(u.eligible_instruments) || 0, u.selected_instruments,
    u.successful_history_requests, Number(u.failed_history_requests) || 0,
    Number(u.history_request_coverage_pct) || 0,
    safeJson({ freshness, market_universe: u, data_status: report.data_status })
  ).run();

  const statements = [];
  for (const [assetClass, row] of Object.entries(report.asset_flows)) {
    statements.push(env.DB.prepare(
      "INSERT OR IGNORE INTO mofid_flow_asset_class_summary " +
      "(scan_id,asset_class,instrument_count,legal_net_flow_rial,real_net_flow_rial,turnover_rial_estimate," +
      "legal_net_turnover_pct,real_net_turnover_pct,selected_turnover_coverage_pct,market_flow_state," +
      "accumulation_count,distribution_count,raw_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)"
    ).bind(
      scanId, assetClass, row.instrument_count, Number(row.legal_net_flow_rial) || 0,
      Number(row.real_net_flow_rial) || 0, Number(row.turnover_rial_estimate) || 0,
      row.legal_net_turnover_pct, row.real_net_turnover_pct, row.selected_turnover_coverage_pct,
      row.market_flow_state || "MIXED_OR_UNCONFIRMED", row.accumulation_count || 0,
      row.distribution_count || 0, safeJson(row)
    ));
  }
  for (const row of report.observations) {
    statements.push(env.DB.prepare(
      "INSERT OR IGNORE INTO mofid_flow_instrument_observations " +
      "(scan_id,ins_code,symbol,asset_class,sessions,confirmed_sessions,from_date,to_date," +
      "legal_net_flow_rial,real_net_flow_rial,turnover_rial_estimate,legal_net_turnover_pct," +
      "real_net_turnover_pct,signal,market_turnover_rial,order_candidate,raw_json) " +
      "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,?)"
    ).bind(
      scanId, String(row.ins_code), String(row.symbol), row.asset_class, row.sessions,
      Number(row.confirmed_sessions) || 0, dateText(row.from_date), dateText(row.to_date),
      row.legal_net_flow_rial ?? null, row.real_net_flow_rial ?? null, row.turnover_rial_estimate ?? null,
      row.legal_net_turnover_pct ?? null, row.real_net_turnover_pct ?? null, row.signal,
      Number(row.market_turnover_rial) || 0, safeJson(row)
    ));
  }
  for (let i = 0; i < statements.length; i += 50) {
    await env.DB.batch(statements.slice(i, i + 50));
  }
  return { status: "SYNCED", scan_id: scanId, observation_count: report.observations.length,
    asset_class_count: Object.keys(report.asset_flows).length };
}

async function persistDailyReport(env, report, validation) {
  const { tradeDate, capturedAtMs } = validation;
  const scanId = "mofid-daily-" + tradeDate + "-" + capturedAtMs;
  const existing = await env.DB.prepare(
    "SELECT scan_id FROM mofid_daily_scan_runs WHERE scan_id=?"
  ).bind(scanId).first();
  if (existing) return { status: "UNCHANGED", scan_id: scanId, candidate_count: 0 };

  const context = report.shared_macro_context || {};
  await env.DB.prepare(
    "INSERT OR IGNORE INTO mofid_daily_scan_runs " +
    "(scan_id,trade_date,generated_at_ms,market_regime,market_regime_reason,live_context_regime," +
    "daily_history_regime,daily_advance_ratio,selected_instruments,instruments_with_any_history," +
    "instruments_with_120_bars,research_candidate_count,paper_eligible_candidate_count,paper_strategy," +
    "shared_context_status,shared_global_regime,live_orders_enabled,private_account_data_used,raw_json) " +
    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, ?,0,0,?)"
  ).bind(
    scanId, tradeDate, capturedAtMs, report.market_regime || "UNKNOWN",
    report.market_regime_reason || null, report.live_context_regime || "UNKNOWN",
    report.daily_history_regime || "UNKNOWN", report.daily_advance_ratio ?? null,
    Number(report.selected_symbols) || 0, Number(report.symbols_with_any_history) || 0,
    Number(report.symbols_with_history) || 0, Array.isArray(report.candidates) ? report.candidates.length : 0,
    Number(report.paper_eligible_candidate_count) || 0, report.paper_strategy || null,
    context.status || "UNAVAILABLE", context.global_regime || null,
    safeJson({ market_date: report.market_date, market_regime: report.market_regime,
      market_regime_reason: report.market_regime_reason, strategy_diagnostics: report.strategy_diagnostics,
      shared_macro_context: context, paper_portfolio: report.paper_portfolio })
  ).run();

  const statements = report.candidates.map((candidate, index) => env.DB.prepare(
    "INSERT OR IGNORE INTO mofid_daily_scan_candidates " +
    "(scan_id,rank,symbol,strategy,signal_score,last_close,entry_min,entry_max,stop_reference," +
    "target_reference,target_net_pct,paper_eligible,raw_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)"
  ).bind(
    scanId, Number(candidate.rank) || index + 1, String(candidate.symbol),
    String(candidate.strategy), candidate.signal_score ?? null, candidate.last_close,
    candidate.entry_min, candidate.entry_max, candidate.stop_reference,
    candidate.target_reference, candidate.target_net_pct ?? null, 0, safeJson(candidate)
  ));
  for (let i = 0; i < statements.length; i += 50) {
    await env.DB.batch(statements.slice(i, i + 50));
  }
  return { status: "SYNCED", scan_id: scanId, candidate_count: statements.length };
}

export async function syncMofidResearchReports(env, nowMs = Date.now()) {
  if (!env?.DB || !Number.isSafeInteger(nowMs) || nowMs <= 0) {
    return { status: "UNAVAILABLE", reason: "D1_BINDING_OR_CLOCK_UNAVAILABLE" };
  }
  const [flowFetched, dailyFetched] = await Promise.all([
    fetchReport(FLOW_URL, nowMs), fetchReport(DAILY_URL, nowMs)
  ]);
  let flow = { status: flowFetched.status, error_code: flowFetched.error_code || null };
  let daily = { status: dailyFetched.status, error_code: dailyFetched.error_code || null };

  if (flowFetched.status === "FETCHED") {
    const validation = validateFlowReport(flowFetched.report, nowMs);
    flow = validation.ok
      ? await persistFlowReport(env, flowFetched.report, validation)
      : { status: "REJECTED", error_code: validation.error_code };
  }
  if (dailyFetched.status === "FETCHED") {
    const validation = validateDailyReport(dailyFetched.report, nowMs);
    daily = validation.ok
      ? await persistDailyReport(env, dailyFetched.report, validation)
      : { status: "REJECTED", error_code: validation.error_code };
  }
  const statuses = [flow.status, daily.status];
  const allSuccessful = statuses.every(x => x === "SYNCED" || x === "UNCHANGED");
  const anySuccessful = statuses.some(x => x === "SYNCED" || x === "UNCHANGED");
  const anyRejected = statuses.some(x => x === "REJECTED" || x === "ERROR");
  const status = allSuccessful
    ? (statuses.includes("SYNCED") ? "SYNCED" : "UNCHANGED")
    : anySuccessful
      ? "PARTIAL"
      : anyRejected ? "ERROR" : "NOT_AVAILABLE";
  return { status, flow, daily, captured_at_ms: nowMs, research_only: true,
    order_authorized: false, live_orders_enabled: false };
}

async function latestRows(db, sql, params = []) {
  try {
    const statement = db.prepare(sql);
    const query = params.length ? statement.bind(...params) : statement;
    const result = await query.all();
    return result?.results || [];
  } catch { return []; }
}

export async function readLatestMofidResearch(env) {
  if (!env?.DB) return { status: "UNAVAILABLE", research_only: true };
  const flowRuns = await latestRows(env.DB,
    "SELECT scan_id,trade_date,generated_at_ms,source,freshness_status,market_watch_age_seconds," +
    "eligible_instruments,selected_instruments,successful_history_requests,failed_history_requests," +
    "history_request_coverage_pct FROM mofid_flow_scan_runs ORDER BY generated_at_ms DESC LIMIT 1");
  const dailyRuns = await latestRows(env.DB,
    "SELECT scan_id,trade_date,generated_at_ms,market_regime,market_regime_reason,live_context_regime," +
    "daily_history_regime,daily_advance_ratio,selected_instruments,instruments_with_any_history," +
    "instruments_with_120_bars,research_candidate_count,paper_eligible_candidate_count,paper_strategy," +
    "shared_context_status,shared_global_regime FROM mofid_daily_scan_runs ORDER BY generated_at_ms DESC LIMIT 1");
  const flow = flowRuns[0] || null;
  const daily = dailyRuns[0] || null;
  if (!flow && !daily) return { status: "NOT_AVAILABLE", research_only: true,
    affects_trade_direction: false, order_authorized: false, live_orders_enabled: false };
  let assetClasses = [], accumulation = [], distribution = [], candidates = [];
  if (flow) {
    assetClasses = await latestRows(env.DB,
      "SELECT asset_class,instrument_count,legal_net_turnover_pct,real_net_turnover_pct," +
      "selected_turnover_coverage_pct,market_flow_state,accumulation_count,distribution_count " +
      "FROM mofid_flow_asset_class_summary WHERE scan_id=? ORDER BY asset_class",
      [flow.scan_id]);
    const result = await env.DB.prepare(
      "SELECT symbol,asset_class,legal_net_turnover_pct,real_net_turnover_pct,signal,sessions," +
      "confirmed_sessions,market_turnover_rial FROM mofid_flow_instrument_observations " +
      "WHERE scan_id=? AND signal IN ('SUSTAINED_LEGAL_ACCUMULATION','SUSTAINED_LEGAL_DISTRIBUTION') " +
      "ORDER BY ABS(legal_net_turnover_pct) DESC LIMIT 80"
    ).bind(flow.scan_id).all();
    for (const row of result?.results || []) {
      if (row.signal === "SUSTAINED_LEGAL_ACCUMULATION") accumulation.push(row);
      else distribution.push(row);
    }
  }
  if (daily) {
    const result = await env.DB.prepare(
      "SELECT rank,symbol,strategy,signal_score,last_close,entry_min,entry_max,stop_reference," +
      "target_reference,target_net_pct,paper_eligible FROM mofid_daily_scan_candidates " +
      "WHERE scan_id=? ORDER BY rank"
    ).bind(daily.scan_id).all();
    candidates = result?.results || [];
  }
  return {
    schema_version: 1, service: "mofid-cross-asset-watch",
    status: "RESEARCH_ONLY", flow_run: flow, asset_classes: assetClasses,
    sustained_accumulation: accumulation, sustained_distribution: distribution,
    daily_run: daily, daily_candidates: candidates,
    research_only: true, affects_trade_direction: false,
    order_authorized: false, live_orders_enabled: false
  };
}
