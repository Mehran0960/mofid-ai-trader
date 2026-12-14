import assert from "node:assert/strict";
import test from "node:test";
import {
  readLatestMofidResearch,
  syncMofidResearchReports,
  validateDailyReport,
  validateFlowReport
} from "../cloudflare/mofid-cross-asset-watch/mofid-research-ingestion.mjs";

const NOW = Date.parse("2026-12-14T19:55:00.000Z");
const captured = new Date(NOW).toISOString();

function validFlowReport() {
  return {
    generated_at_tehran: captured,
    source: "TSETMC market-watch + full historical ClientType series",
    data_status: "DATA_COVERAGE_OK",
    live_orders_enabled: false,
    broker_orders_submitted: false,
    freshness: {status: "STALE", latest_event_time: "18:38:03", age_seconds: 14539},
    market_universe: {
      eligible_instruments: 1407,
      selected_instruments: 1,
      successful_history_requests: 1,
      failed_history_requests: 0,
      history_request_coverage_pct: 100
    },
    asset_flows: {
      equity: {
        instrument_count: 3,
        legal_net_flow_rial: 1000000,
        real_net_flow_rial: -1000000,
        turnover_rial_estimate: 10000000,
        legal_net_turnover_pct: 10,
        real_net_turnover_pct: -10,
        selected_turnover_coverage_pct: 57.9,
        market_flow_state: "LEGAL_INFLOW",
        accumulation_count: 1,
        distribution_count: 0
      }
    },
    observations: [{
      ins_code: "123456789",
      symbol: "نماد",
      asset_class: "equity",
      sessions: 5,
      confirmed_sessions: 3,
      from_date: 20261208,
      to_date: 20261214,
      legal_net_flow_rial: 1000000,
      real_net_flow_rial: -1000000,
      turnover_rial_estimate: 10000000,
      legal_net_turnover_pct: 10,
      real_net_turnover_pct: -10,
      signal: "SUSTAINED_LEGAL_ACCUMULATION",
      market_turnover_rial: 5000000,
      order_candidate: false
    }]
  };
}

function validDailyReport() {
  return {
    generated_at_tehran: captured,
    market_date: 20261214,
    live_orders_enabled: false,
    private_account_data_used: false,
    paper_strategy: "breakout_20",
    market_regime: "NEUTRAL",
    market_regime_reason: "MIXED",
    live_context_regime: "UNKNOWN",
    daily_history_regime: "NEUTRAL",
    daily_advance_ratio: 0.53,
    selected_symbols: 50,
    symbols_with_any_history: 36,
    symbols_with_history: 14,
    paper_eligible_candidate_count: 0,
    shared_macro_context: {status: "RESEARCH_CONTEXT_READY", global_regime: "RISK_OFF"},
    candidates: [{
      rank: 1,
      symbol: "كالا|123456789",
      strategy: "momentum_20",
      signal_score: 84,
      last_close: 16270,
      entry_min: 15977,
      entry_max: 16562,
      stop_reference: 14983,
      target_reference: 19194,
      target_net_pct: 16.15,
      paper_eligible: false
    }]
  };
}

test("accepts a complete after-hours flow report while preserving the stale-quote label", () => {
  const report = validFlowReport();
  const result = validateFlowReport(report, NOW);
  assert.equal(result.ok, true);
  assert.equal(result.tradeDate, "2026-12-14");
  assert.equal(result.capturedAtMs, NOW);
  assert.equal(report.freshness.status, "STALE");
});

test("rejects a flow report that tries to authorize an order", () => {
  const report = validFlowReport();
  report.observations[0].order_candidate = true;
  assert.equal(validateFlowReport(report, NOW).ok, false);
});

test("rejects a flow report with an unbounded or unsupported asset class", () => {
  const report = validFlowReport();
  report.observations[0].asset_class = "unknown";
  assert.equal(validateFlowReport(report, NOW).ok, false);
});

test("rejects a flow report whose capture time is too old", () => {
  const report = validFlowReport();
  report.generated_at_tehran = new Date(NOW - 73 * 60 * 60 * 1000).toISOString();
  assert.equal(validateFlowReport(report, NOW).ok, false);
});

test("accepts daily research candidates only when every private/live authority flag is off", () => {
  const report = validDailyReport();
  const result = validateDailyReport(report, NOW);
  assert.equal(result.ok, true);
  assert.equal(result.tradeDate, "2026-12-14");
});

test("rejects daily reports that declare private account data or paper eligibility", () => {
  const privateReport = validDailyReport();
  privateReport.private_account_data_used = true;
  assert.equal(validateDailyReport(privateReport, NOW).ok, false);

  const eligibleReport = validDailyReport();
  eligibleReport.candidates[0].paper_eligible = true;
  assert.equal(validateDailyReport(eligibleReport, NOW).ok, false);
});

test("syncs valid public reports into D1 with all order-authority flags hard-disabled", async () => {
  const flow = validFlowReport();
  const daily = validDailyReport();
  const writes = [];
  const db = {
    prepare(sql) {
      const statement = {
        sql,
        args: [],
        bind(...args) { this.args = args; return this; },
        async first() { return null; },
        async run() { writes.push({sql: this.sql, args: this.args}); return {success: true}; },
        async all() { return {results: []}; }
      };
      return statement;
    },
    async batch(statements) {
      writes.push(...statements.map(x => ({sql: x.sql, args: x.args})));
      return {success: true};
    }
  };

  const previousFetch = globalThis.fetch;
  globalThis.fetch = async url => ({
    ok: true,
    status: 200,
    async json() {
      return String(url).includes("afterhours-flow") ? flow : daily;
    }
  });
  try {
    const result = await syncMofidResearchReports({DB: db}, NOW);
    assert.equal(result.status, "SYNCED");
    assert.equal(result.flow.status, "SYNCED");
    assert.equal(result.daily.status, "SYNCED");
    assert.equal(result.order_authorized, false);
    assert.equal(result.live_orders_enabled, false);
    assert.ok(writes.length >= 5);
    assert.ok(writes.every(x => !/UPDATE\\s+(?:paper_trades|mofid_daily_scan_candidates)/i.test(x.sql)));
  } finally {
    globalThis.fetch = previousFetch;
  }
});


test("reads asset-class summaries and candidates by their scan IDs", async () => {
  const calls = [];
  const db = {
    prepare(sql) {
      let args = [];
      return {
        bind(...values) { args = values; return this; },
        async all() {
          calls.push({sql, args});
          if (sql.includes("FROM mofid_flow_scan_runs")) {
            return {results: [{scan_id: "flow-1", trade_date: "2026-12-14"}]};
          }
          if (sql.includes("FROM mofid_daily_scan_runs")) {
            return {results: [{scan_id: "daily-1", trade_date: "2026-12-14"}]};
          }
          if (sql.includes("FROM mofid_flow_asset_class_summary")) {
            return {results: [{asset_class: "equity", market_flow_state: "LEGAL_INFLOW"}]};
          }
          if (sql.includes("FROM mofid_flow_instrument_observations")) {
            return {results: [
              {symbol: "نماد۱", signal: "SUSTAINED_LEGAL_ACCUMULATION"},
              {symbol: "نماد۲", signal: "SUSTAINED_LEGAL_DISTRIBUTION"}
            ]};
          }
          if (sql.includes("FROM mofid_daily_scan_candidates")) {
            return {results: [{rank: 1, symbol: "كالا", paper_eligible: 0}]};
          }
          return {results: []};
        }
      };
    }
  };
  const result = await readLatestMofidResearch({DB: db});
  assert.equal(result.status, "RESEARCH_ONLY");
  assert.equal(result.asset_classes.length, 1);
  assert.equal(result.asset_classes[0].asset_class, "equity");
  assert.equal(result.sustained_accumulation.length, 1);
  assert.equal(result.sustained_distribution.length, 1);
  assert.equal(result.daily_candidates.length, 1);
  const assetClassCall = calls.find(x => x.sql.includes("FROM mofid_flow_asset_class_summary"));
  assert.deepEqual(assetClassCall.args, ["flow-1"]);
  assert.equal(result.order_authorized, false);
  assert.equal(result.live_orders_enabled, false);
});


test("preserves insufficient-history observations without inventing flow values or dates", () => {
  const report = validFlowReport();
  report.observations.unshift({
    ins_code: "987654321",
    symbol: "نماد کم‌سابقه",
    asset_class: "equity",
    sessions: 1,
    signal: "INSUFFICIENT_HISTORY",
    confirmed_sessions: 0,
    order_candidate: false
  });
  const result = validateFlowReport(report, NOW);
  assert.equal(result.ok, true);
  assert.equal(result.tradeDate, "2026-12-14");
});


test("reports PARTIAL when one Mofid report syncs and the other is unavailable", async () => {
  const flow = validFlowReport();
  const db = {
    prepare(sql) {
      return {
        bind() { return this; },
        async first() { return null; },
        async run() { return {success: true}; }
      };
    },
    async batch() { return {success: true}; }
  };
  const previousFetch = globalThis.fetch;
  globalThis.fetch = async url => String(url).includes("afterhours-flow")
    ? {ok: true, status: 200, async json() { return flow; }}
    : {ok: false, status: 503, async json() { return {}; }};
  try {
    const result = await syncMofidResearchReports({DB: db}, NOW);
    assert.equal(result.flow.status, "SYNCED");
    assert.equal(result.daily.status, "NOT_AVAILABLE");
    assert.equal(result.status, "PARTIAL");
  } finally {
    globalThis.fetch = previousFetch;
  }
});
