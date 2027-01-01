import { DurableObject } from "cloudflare:workers";

const EXPECTED = Object.freeze({
  issuer: "https://token.actions.githubusercontent.com",
  audience: "mofid-order-ledger",
  repository: "Mehran0960/mofid-ai-trader",
  repositoryId: "1485086477",
  ownerId: "208072431",
  ref: "refs/heads/main",
  subjects: new Set([
    "repo:Mehran0960@208072431/mofid-ai-trader@1485086477:ref:refs/heads/main",
    "repo:Mehran0960@208072431/mofid-ai-trader@1485086477:environment:mofid-live",
  ]),
  workflowRefs: new Set([
    "Mehran0960/mofid-ai-trader/.github/workflows/mofid-order-ledger-check.yml@refs/heads/main",
    "Mehran0960/mofid-ai-trader/.github/workflows/mofid-automatic-order-runner.yml@refs/heads/main",
    "Mehran0960/mofid-ai-trader/.github/workflows/mofid-one-shot-order.yml@refs/heads/main",
    "Mehran0960/mofid-ai-trader/.github/workflows/deploy-mofid-order-ledger.yml@refs/heads/main",
  ]),
  eventNames: new Set(["workflow_dispatch", "push", "schedule"]),
});



const TRANSITIONS = Object.freeze({
  PREPARED_NOT_SUBMITTED: new Set(["SUBMITTING", "BLOCKED", "EXPIRED"]),
  SUBMITTING: new Set(["ACKNOWLEDGED", "UNKNOWN", "REJECTED", "FAILED_SAFE"]),
  ACKNOWLEDGED: new Set(["OPEN", "PARTIALLY_FILLED", "FILLED", "REJECTED", "CANCEL_PENDING", "EXPIRED"]),
  UNKNOWN: new Set(["ACKNOWLEDGED", "OPEN", "PARTIALLY_FILLED", "FILLED", "REJECTED", "CANCELLED", "EXPIRED"]),
  OPEN: new Set(["PARTIALLY_FILLED", "FILLED", "CANCEL_PENDING", "EXPIRED"]),
  PARTIALLY_FILLED: new Set(["FILLED", "CANCEL_PENDING", "EXPIRED"]),
  CANCEL_PENDING: new Set(["CANCELLED", "PARTIALLY_FILLED", "FILLED", "OPEN", "UNKNOWN"]),
  FILLED: new Set(),
  REJECTED: new Set(),
  CANCELLED: new Set(),
  EXPIRED: new Set(),
  BLOCKED: new Set(),
  FAILED_SAFE: new Set(),
});

let jwksCache = null;
let jwksCacheUntil = 0;

function json(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": "no-store, max-age=0",
      "x-content-type-options": "nosniff",
    },
  });
}

function isRecord(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function canonicalJson(value) {
  if (Array.isArray(value)) return "[" + value.map(canonicalJson).join(",") + "]";
  if (isRecord(value)) {
    return "{" + Object.keys(value).sort().map(
      (key) => JSON.stringify(key) + ":" + canonicalJson(value[key])
    ).join(",") + "}";
  }
  return JSON.stringify(value);
}

async function sha256(value) {
  const bytes = new TextEncoder().encode(typeof value === "string" ? value : canonicalJson(value));
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return [...new Uint8Array(digest)].map((byte) => byte.toString(16).padStart(2, "0")).join("");
}

function decodeBase64Url(value) {
  const base64 = value.replace(/-/g, "+").replace(/_/g, "/")
    .padEnd(Math.ceil(value.length / 4) * 4, "=");
  const binary = atob(base64);
  return Uint8Array.from(binary, (char) => char.charCodeAt(0));
}

function decodeJsonPart(value) {
  return JSON.parse(new TextDecoder().decode(decodeBase64Url(value)));
}

async function getGithubKeys() {
  const now = Date.now();
  if (jwksCache && jwksCacheUntil > now) return jwksCache;
  const response = await fetch("https://token.actions.githubusercontent.com/.well-known/jwks", {
    headers: { accept: "application/json" },
    cf: { cacheTtl: 300, cacheEverything: true },
  });
  if (!response.ok) throw new Error("GITHUB_JWKS_UNAVAILABLE");
  const document = await response.json();
  if (!Array.isArray(document.keys) || document.keys.length === 0) {
    throw new Error("GITHUB_JWKS_INVALID");
  }
  jwksCache = document.keys;
  jwksCacheUntil = now + 5 * 60 * 1000;
  return jwksCache;
}

async function verifyGithubActionsToken(request) {
  const authorization = request.headers.get("authorization") || "";
  const match = /^Bearer ([A-Za-z0-9._~-]+)$/.exec(authorization);
  if (!match) return "MISSING_BEARER_TOKEN";

  const parts = match[1].split(".");
  if (parts.length !== 3) return "JWT_SHAPE_INVALID";

  let header;
  let claims;
  try {
    header = decodeJsonPart(parts[0]);
    claims = decodeJsonPart(parts[1]);
  } catch {
    return "JWT_DECODE_FAILED";
  }
  if (header.alg !== "RS256" || typeof header.kid !== "string") return "JWT_HEADER_INVALID";

  const now = Math.floor(Date.now() / 1000);
  if (claims.iss !== EXPECTED.issuer) return "ISSUER_MISMATCH";
  const audiences = Array.isArray(claims.aud) ? claims.aud : [claims.aud];
  if (!audiences.includes(EXPECTED.audience)) return "AUDIENCE_MISMATCH";
  if (!Number.isFinite(claims.exp) || claims.exp <= now) return "TOKEN_EXPIRED_OR_EXP_MISSING";
  if (Number.isFinite(claims.nbf) && claims.nbf > now + 30) return "TOKEN_NOT_YET_VALID";
  if (Number.isFinite(claims.iat) && claims.iat > now + 60) return "TOKEN_ISSUED_IN_FUTURE";

  const identityMismatches = [];
  if (claims.repository !== EXPECTED.repository) identityMismatches.push("REPOSITORY");
  if (String(claims.repository_id) !== EXPECTED.repositoryId) identityMismatches.push("REPOSITORY_ID");
  if (String(claims.repository_owner_id) !== EXPECTED.ownerId) identityMismatches.push("OWNER_ID");
  if (claims.ref !== EXPECTED.ref) identityMismatches.push("REF");
  if (!EXPECTED.subjects.has(claims.sub)) identityMismatches.push("SUBJECT");
  if (!EXPECTED.workflowRefs.has(claims.workflow_ref)) identityMismatches.push("WORKFLOW_REF");
  if (!EXPECTED.eventNames.has(claims.event_name)) identityMismatches.push("EVENT_NAME");
  if (identityMismatches.length) {
    return "WORKFLOW_IDENTITY_CLAIM_MISMATCH:" + identityMismatches.join("_");
  }

  const oneShotWorkflowRef = "Mehran0960/mofid-ai-trader/.github/workflows/mofid-one-shot-order.yml@refs/heads/main";
  if (
    claims.workflow_ref === oneShotWorkflowRef &&
    (claims.event_name !== "workflow_dispatch" || claims.actor !== "Mehran0960")
  ) {
    return "ONE_SHOT_WORKFLOW_REQUIRES_OWNER_MANUAL_DISPATCH";
  }

  const url = new URL(request.url);
  const runnerWorkflowRef = "Mehran0960/mofid-ai-trader/.github/workflows/mofid-automatic-order-runner.yml@refs/heads/main";
  if (
    url.pathname === "/v1/automation/enable" ||
    url.pathname === "/v1/automation/disable"
  ) {
    if (
      request.method !== "POST" ||
      claims.workflow_ref !== runnerWorkflowRef ||
      claims.event_name !== "workflow_dispatch" ||
      claims.actor !== "Mehran0960"
    ) return "AUTOMATION_CONTROL_REQUIRES_OWNER_MANUAL_DISPATCH";
  }
  if (url.pathname === "/v1/automation/renew") {
    if (
      request.method !== "POST" ||
      claims.workflow_ref !== runnerWorkflowRef ||
      !["schedule", "workflow_dispatch", "push"].includes(claims.event_name)
    ) return "AUTOMATION_RENEWAL_REQUIRES_TRUSTED_RUNNER";
  }

  let jwk;
  try {
    const keys = await getGithubKeys();
    jwk = keys.find((key) => key.kid === header.kid && key.kty === "RSA" && key.use !== "enc");
  } catch {
    return "GITHUB_JWKS_UNAVAILABLE";
  }
  if (!jwk) return "SIGNING_KEY_NOT_FOUND";

  try {
    const publicKey = await crypto.subtle.importKey(
      "jwk", jwk, { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" }, false, ["verify"]
    );
    const valid = await crypto.subtle.verify(
      "RSASSA-PKCS1-v1_5",
      publicKey,
      decodeBase64Url(parts[2]),
      new TextEncoder().encode(parts[0] + "." + parts[1])
    );
    return valid ? true : "JWT_SIGNATURE_INVALID";
  } catch {
    return "JWT_SIGNATURE_VERIFICATION_FAILED";
  }
}

async function readJsonBody(request, maximum = 24000) {
  const declared = Number(request.headers.get("content-length") || 0);
  if (declared > maximum) return { error: "REQUEST_TOO_LARGE" };
  const raw = await request.text();
  if (raw.length > maximum) return { error: "REQUEST_TOO_LARGE" };
  try {
    return { value: JSON.parse(raw) };
  } catch {
    return { error: "JSON_INVALID" };
  }
}

function containsSecretKey(value, depth = 0) {
  if (depth > 8) return true;
  if (Array.isArray(value)) return value.some((entry) => containsSecretKey(entry, depth + 1));
  if (!isRecord(value)) return false;
  return Object.entries(value).some(([key, child]) =>
    /(password|passwd|secret|token|cookie|authorization|api[_-]?key|credential)/i.test(key) ||
    containsSecretKey(child, depth + 1)
  );
}

function validateProfile(input) {
  if (!isRecord(input)) return "PROFILE_BODY_INVALID";
  if (typeof input.profile_id !== "string" || !/^[A-Za-z0-9_-]{8,64}$/.test(input.profile_id)) {
    return "PROFILE_ID_INVALID";
  }
  if (typeof input.name !== "string" || input.name.trim().length < 2 || input.name.length > 80) {
    return "PROFILE_NAME_INVALID";
  }
  if (!Number.isSafeInteger(input.version) || input.version < 1) return "PROFILE_VERSION_INVALID";
  if (!isRecord(input.config)) return "PROFILE_CONFIG_MUST_BE_OBJECT";
  if (containsSecretKey(input.config)) return "PROFILE_MUST_NOT_CONTAIN_CREDENTIALS";
  const size = canonicalJson(input.config).length;
  if (size < 2 || size > 12000) return "PROFILE_CONFIG_SIZE_INVALID";
  return null;
}

function normalizeIntent(input, now = Date.now()) {
  if (!isRecord(input)) return { error: "INTENT_BODY_INVALID" };
  if (typeof input.intent_id !== "string" || !/^[A-Za-z0-9_-]{8,64}$/.test(input.intent_id)) {
    return { error: "INTENT_ID_INVALID" };
  }
  if (typeof input.idempotency_key !== "string" || !/^[A-Za-z0-9:_-]{16,128}$/.test(input.idempotency_key)) {
    return { error: "IDEMPOTENCY_KEY_INVALID" };
  }
  if (typeof input.profile_id !== "string" || !/^[A-Za-z0-9_-]{8,64}$/.test(input.profile_id)) {
    return { error: "ACTIVE_FILTER_PROFILE_REQUIRED" };
  }
  if (!Number.isSafeInteger(input.profile_version) || input.profile_version < 1) {
    return { error: "PROFILE_VERSION_INVALID" };
  }
  if (typeof input.symbol !== "string" || !input.symbol.trim() || input.symbol.length > 64) {
    return { error: "SYMBOL_INVALID" };
  }
  if (typeof input.isin !== "string" || !/^[A-Z]{2}[A-Z0-9]{10}$/.test(input.isin)) {
    return { error: "ISIN_INVALID" };
  }
  if (!["BUY", "SELL"].includes(input.side)) return { error: "SIDE_INVALID" };
  if (!["online", "offline"].includes(input.channel)) return { error: "CHANNEL_INVALID" };
  if (!Number.isSafeInteger(input.limit_price) || input.limit_price <= 0) return { error: "LIMIT_PRICE_INVALID" };
  if (!Number.isSafeInteger(input.quantity) || input.quantity <= 0) return { error: "QUANTITY_INVALID" };
  if (input.pretrade_status !== "PREPARED_NOT_SUBMITTED") return { error: "PRETRADE_GATE_NOT_PASSED" };
  if (typeof input.evidence_sha256 !== "string" || !/^[a-f0-9]{64}$/i.test(input.evidence_sha256)) {
    return { error: "EVIDENCE_HASH_REQUIRED" };
  }
  if (typeof input.strategy !== "string" || !input.strategy.trim() || input.strategy.length > 80) {
    return { error: "STRATEGY_INVALID" };
  }
  const created = Date.parse(input.created_at);
  const expires = Date.parse(input.expires_at);
  if (!Number.isFinite(created) || !Number.isFinite(expires)) return { error: "INTENT_TIMESTAMPS_INVALID" };
  if (created > now + 30000) return { error: "INTENT_CREATED_IN_FUTURE" };
  if (expires <= now || expires <= created) return { error: "INTENT_EXPIRED_OR_INVALID" };

  return {
    value: {
      intent_id: input.intent_id,
      idempotency_key: input.idempotency_key,
      profile_id: input.profile_id,
      profile_version: input.profile_version,
      symbol: input.symbol.trim(),
      isin: input.isin,
      side: input.side,
      channel: input.channel,
      limit_price: input.limit_price,
      quantity: input.quantity,
      strategy: input.strategy.trim(),
      evidence_sha256: input.evidence_sha256.toLowerCase(),
      pretrade_status: input.pretrade_status,
      created_at: new Date(created).toISOString(),
      expires_at: new Date(expires).toISOString(),
    },
  };
}


function normalizeOneShotOrder(input, now = Date.now()) {
  if (!isRecord(input)) return { error: "ONE_SHOT_BODY_INVALID" };
  if (typeof input.request_id !== "string" || !/^[A-Za-z0-9_-]{8,64}$/.test(input.request_id)) {
    return { error: "ONE_SHOT_REQUEST_ID_INVALID" };
  }
  if (typeof input.idempotency_key !== "string" || !/^[A-Za-z0-9:_-]{16,128}$/.test(input.idempotency_key)) {
    return { error: "ONE_SHOT_IDEMPOTENCY_KEY_INVALID" };
  }
  if (typeof input.symbol !== "string" || !input.symbol.trim() || input.symbol.length > 80) {
    return { error: "ONE_SHOT_SYMBOL_INVALID" };
  }
  if (typeof input.isin !== "string" || !/^[A-Z]{2}[A-Z0-9]{10}$/.test(input.isin)) {
    return { error: "ONE_SHOT_ISIN_INVALID" };
  }
  if (input.side !== "BUY") return { error: "ONE_SHOT_SIDE_NOT_ENABLED" };
  if (!["online", "offline"].includes(input.channel)) return { error: "ONE_SHOT_CHANNEL_NOT_ENABLED" };
  if (!Number.isSafeInteger(input.limit_price) || input.limit_price <= 0) {
    return { error: "ONE_SHOT_PRICE_INVALID" };
  }
  if (!Number.isSafeInteger(input.quantity) || input.quantity <= 0 || input.quantity > 100000000) {
    return { error: "ONE_SHOT_QUANTITY_INVALID" };
  }
  if (input.price_policy !== "broker_prefilled") return { error: "ONE_SHOT_PRICE_MUST_BE_BROKER_PREFILLED" };
  if (input.confirmation !== "AUTHORIZE_EXACTLY_ONE_MOFID_ORDER") {
    return { error: "ONE_SHOT_EXPLICIT_CONFIRMATION_REQUIRED" };
  }
  if (typeof input.evidence_sha256 !== "string" || !/^[a-f0-9]{64}$/i.test(input.evidence_sha256)) {
    return { error: "ONE_SHOT_EVIDENCE_HASH_REQUIRED" };
  }
  const created = Date.parse(input.created_at);
  const expires = Date.parse(input.expires_at);
  if (!Number.isFinite(created) || !Number.isFinite(expires)) {
    return { error: "ONE_SHOT_TIMESTAMPS_INVALID" };
  }
  if (created > now + 30000) return { error: "ONE_SHOT_CREATED_IN_FUTURE" };
  if (expires <= now || expires <= created || expires - created > 5 * 60 * 1000) {
    return { error: "ONE_SHOT_EXPIRY_MUST_BE_WITHIN_FIVE_MINUTES" };
  }
  return {
    value: {
      request_id: input.request_id,
      idempotency_key: input.idempotency_key,
      symbol: input.symbol.trim(),
      isin: input.isin,
      side: input.side,
      channel: input.channel,
      limit_price: input.limit_price,
      quantity: input.quantity,
      price_policy: input.price_policy,
      evidence_sha256: input.evidence_sha256.toLowerCase(),
      created_at: new Date(created).toISOString(),
      expires_at: new Date(expires).toISOString(),
    },
  };
}

export class MofidOrderLedger extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.ctx.blockConcurrencyWhile(async () => {
      this.ctx.storage.sql.exec(`
        CREATE TABLE IF NOT EXISTS system_control (
          singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
          live_submission_enabled INTEGER NOT NULL CHECK (live_submission_enabled IN (0,1)),
          global_kill_switch_active INTEGER NOT NULL CHECK (global_kill_switch_active IN (0,1)),
          continuous_automation_enabled INTEGER NOT NULL DEFAULT 0 CHECK (continuous_automation_enabled IN (0,1)),
          active_profile_id TEXT,
          active_profile_version INTEGER,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          live_until TEXT
        );
        INSERT OR IGNORE INTO system_control
          (singleton, live_submission_enabled, global_kill_switch_active, created_at, updated_at)
        VALUES (1, 0, 1, datetime('now'), datetime('now'));

        CREATE TABLE IF NOT EXISTS filter_profiles (
          profile_id TEXT NOT NULL,
          version INTEGER NOT NULL,
          name TEXT NOT NULL,
          status TEXT NOT NULL CHECK (status IN ('DRAFT','ACTIVE')),
          config_json TEXT NOT NULL,
          config_sha256 TEXT NOT NULL,
          created_at TEXT NOT NULL,
          activated_at TEXT,
          PRIMARY KEY (profile_id, version)
        );
        CREATE UNIQUE INDEX IF NOT EXISTS one_active_filter_profile
          ON filter_profiles(status) WHERE status = 'ACTIVE';

        CREATE TABLE IF NOT EXISTS order_intents (
          intent_id TEXT PRIMARY KEY,
          idempotency_key TEXT NOT NULL UNIQUE,
          profile_id TEXT NOT NULL,
          profile_version INTEGER NOT NULL,
          symbol TEXT NOT NULL,
          isin TEXT NOT NULL,
          side TEXT NOT NULL CHECK (side IN ('BUY','SELL')),
          channel TEXT NOT NULL CHECK (channel IN ('online','offline')),
          limit_price INTEGER NOT NULL CHECK (limit_price > 0),
          quantity INTEGER NOT NULL CHECK (quantity > 0),
          strategy TEXT NOT NULL,
          evidence_sha256 TEXT NOT NULL,
          intent_fingerprint TEXT NOT NULL,
          status TEXT NOT NULL,
          created_at TEXT NOT NULL,
          expires_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          broker_order_id TEXT
        );
        CREATE INDEX IF NOT EXISTS order_intents_created_at
          ON order_intents(created_at DESC);
        CREATE UNIQUE INDEX IF NOT EXISTS one_active_order_per_isin
          ON order_intents(isin)
          WHERE status IN (
            'PREPARED_NOT_SUBMITTED','SUBMITTING','ACKNOWLEDGED','UNKNOWN',
            'OPEN','PARTIALLY_FILLED','CANCEL_PENDING'
          );

        CREATE TABLE IF NOT EXISTS order_events (
          event_id TEXT PRIMARY KEY,
          intent_id TEXT NOT NULL,
          from_status TEXT,
          to_status TEXT NOT NULL,
          reason_code TEXT NOT NULL,
          occurred_at TEXT NOT NULL,
          details_sha256 TEXT NOT NULL,
          FOREIGN KEY(intent_id) REFERENCES order_intents(intent_id)
        );
        CREATE INDEX IF NOT EXISTS order_events_intent
          ON order_events(intent_id, occurred_at);


        CREATE TABLE IF NOT EXISTS one_shot_orders (
          request_id TEXT PRIMARY KEY,
          idempotency_key TEXT NOT NULL UNIQUE,
          symbol TEXT NOT NULL,
          isin TEXT NOT NULL,
          side TEXT NOT NULL CHECK (side = 'BUY'),
          channel TEXT NOT NULL CHECK (channel IN ('online','offline')),
          limit_price INTEGER NOT NULL CHECK (limit_price > 0),
          quantity INTEGER NOT NULL CHECK (quantity > 0),
          price_policy TEXT NOT NULL CHECK (price_policy = 'broker_prefilled'),
          evidence_sha256 TEXT NOT NULL,
          fingerprint TEXT NOT NULL,
          status TEXT NOT NULL CHECK (status IN ('AUTHORIZED','SUBMITTING','ACKNOWLEDGED','OPEN','PARTIALLY_FILLED','FILLED','UNKNOWN','REJECTED','CANCELLED','EXPIRED','FAILED_SAFE','BLOCKED')),
          created_at TEXT NOT NULL,
          expires_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          broker_order_id TEXT,
          reason_code TEXT
        );
        CREATE UNIQUE INDEX IF NOT EXISTS one_active_one_shot_request
          ON one_shot_orders(status)
          WHERE status IN ('AUTHORIZED','SUBMITTING','ACKNOWLEDGED','OPEN','PARTIALLY_FILLED','UNKNOWN');
        CREATE INDEX IF NOT EXISTS one_shot_orders_created_at
          ON one_shot_orders(created_at DESC);

        CREATE TABLE IF NOT EXISTS one_shot_order_events (
          event_id TEXT PRIMARY KEY,
          request_id TEXT NOT NULL,
          from_status TEXT,
          to_status TEXT NOT NULL,
          reason_code TEXT NOT NULL,
          occurred_at TEXT NOT NULL,
          details_sha256 TEXT NOT NULL,
          FOREIGN KEY(request_id) REFERENCES one_shot_orders(request_id)
        );
        CREATE TRIGGER IF NOT EXISTS one_shot_events_no_update
          BEFORE UPDATE ON one_shot_order_events
          BEGIN SELECT RAISE(ABORT, 'ONE_SHOT_EVENT_LOG_IS_APPEND_ONLY'); END;
        CREATE TRIGGER IF NOT EXISTS one_shot_events_no_delete
          BEFORE DELETE ON one_shot_order_events
          BEGIN SELECT RAISE(ABORT, 'ONE_SHOT_EVENT_LOG_IS_APPEND_ONLY'); END;

        CREATE TRIGGER IF NOT EXISTS order_events_no_update
          BEFORE UPDATE ON order_events
          BEGIN SELECT RAISE(ABORT, 'ORDER_EVENT_LOG_IS_APPEND_ONLY'); END;
        CREATE TRIGGER IF NOT EXISTS order_events_no_delete
          BEFORE DELETE ON order_events
          BEGIN SELECT RAISE(ABORT, 'ORDER_EVENT_LOG_IS_APPEND_ONLY'); END;

        CREATE TABLE IF NOT EXISTS system_events (
          event_id TEXT PRIMARY KEY,
          event_type TEXT NOT NULL,
          profile_id TEXT,
          profile_version INTEGER,
          occurred_at TEXT NOT NULL,
          details_sha256 TEXT NOT NULL
        );
        CREATE TRIGGER IF NOT EXISTS system_events_no_update
          BEFORE UPDATE ON system_events
          BEGIN SELECT RAISE(ABORT, 'SYSTEM_EVENT_LOG_IS_APPEND_ONLY'); END;
        CREATE TRIGGER IF NOT EXISTS system_events_no_delete
          BEFORE DELETE ON system_events
          BEGIN SELECT RAISE(ABORT, 'SYSTEM_EVENT_LOG_IS_APPEND_ONLY'); END;
      `);
      const controlColumns = this.ctx.storage.sql.exec("PRAGMA table_info(system_control)").toArray();
      if (!controlColumns.some((column) => column.name === "live_until")) {
        this.ctx.storage.sql.exec("ALTER TABLE system_control ADD COLUMN live_until TEXT");
      }
      if (!controlColumns.some((column) => column.name === "continuous_automation_enabled")) {
        this.ctx.storage.sql.exec(
          "ALTER TABLE system_control ADD COLUMN continuous_automation_enabled INTEGER NOT NULL DEFAULT 0 CHECK (continuous_automation_enabled IN (0,1))"
        );
      }
      const intentColumns = this.ctx.storage.sql.exec("PRAGMA table_info(order_intents)").toArray();
      if (!intentColumns.some((column) => column.name === "broker_order_id")) {
        this.ctx.storage.sql.exec("ALTER TABLE order_intents ADD COLUMN broker_order_id TEXT");
      }
    });
  }

  sql() {
    return this.ctx.storage.sql;
  }

  async expireStalePreparedIntents() {
    const now = new Date().toISOString();
    const detailsHash = await sha256({ reason_code: "INTENT_EXPIRY_REACHED", broker_operation: "none" });
    const armExpiryHash = await sha256({ event_type: "EXECUTION_ARM_EXPIRED", broker_operation: "none" });
    const oneShotHash = await sha256({ reason_code: "ONE_SHOT_AUTHORIZATION_EXPIRED", broker_operation: "none" });
    return this.ctx.storage.transactionSync(() => {
      const stale = this.sql().exec(
        "SELECT intent_id, status FROM order_intents WHERE status = 'PREPARED_NOT_SUBMITTED' AND expires_at <= ?",
        now
      ).toArray();
      for (const row of stale) {
        this.sql().exec(
          "UPDATE order_intents SET status = 'EXPIRED', updated_at = ? WHERE intent_id = ? AND status = 'PREPARED_NOT_SUBMITTED'",
          now, row.intent_id
        );
        this.sql().exec(
          "INSERT INTO order_events (event_id, intent_id, from_status, to_status, reason_code, occurred_at, details_sha256) VALUES (?, ?, 'PREPARED_NOT_SUBMITTED', 'EXPIRED', 'INTENT_EXPIRY_REACHED', ?, ?)",
          crypto.randomUUID(), row.intent_id, now, detailsHash
        );
      }
      const staleOneShot = this.sql().exec(
        "SELECT request_id FROM one_shot_orders WHERE status = 'AUTHORIZED' AND expires_at <= ?",
        now
      ).toArray();
      for (const row of staleOneShot) {
        this.sql().exec(
          "UPDATE one_shot_orders SET status = 'EXPIRED', updated_at = ?, reason_code = 'ONE_SHOT_AUTHORIZATION_EXPIRED' WHERE request_id = ? AND status = 'AUTHORIZED'",
          now, row.request_id
        );
        this.sql().exec(
          "INSERT INTO one_shot_order_events (event_id, request_id, from_status, to_status, reason_code, occurred_at, details_sha256) VALUES (?, ?, 'AUTHORIZED', 'EXPIRED', 'ONE_SHOT_AUTHORIZATION_EXPIRED', ?, ?)",
          crypto.randomUUID(), row.request_id, now, oneShotHash
        );
      }
      const control = this.sql().exec(
        "SELECT live_submission_enabled, global_kill_switch_active, continuous_automation_enabled, active_profile_id, active_profile_version, live_until FROM system_control WHERE singleton = 1"
      ).one();
      if (
        control.live_submission_enabled === 1 &&
        control.live_until &&
        Date.parse(control.live_until) <= Date.parse(now)
      ) {
        this.sql().exec(
          "UPDATE system_control SET live_submission_enabled = 0, global_kill_switch_active = 1, continuous_automation_enabled = 0, live_until = NULL, updated_at = ? WHERE singleton = 1",
          now
        );
        this.sql().exec(
          "INSERT INTO system_events (event_id, event_type, profile_id, profile_version, occurred_at, details_sha256) VALUES (?, 'EXECUTION_ARM_EXPIRED', ?, ?, ?, ?)",
          crypto.randomUUID(), control.active_profile_id, control.active_profile_version, now, armExpiryHash
        );
      }
      return stale.length;
    });
  }

  async expireLiveExecutionLease() {
    const initial = this.sql().exec(
      "SELECT live_until FROM system_control WHERE singleton = 1"
    ).one();
    const initialExpiry = initial?.live_until;
    if (typeof initialExpiry !== "string" || !Number.isFinite(Date.parse(initialExpiry))) {
      return false;
    }
    const nowMs = Date.now();
    if (Date.parse(initialExpiry) > nowMs) return false;

    const now = new Date(nowMs).toISOString();
    const eventHash = await sha256({
      event_type: "EXECUTION_LEASE_EXPIRED",
      expired_live_until: initialExpiry,
      continuous_automation_remains_enabled: true,
    });
    return this.ctx.storage.transactionSync(() => {
      const current = this.sql().exec(
        "SELECT live_until FROM system_control WHERE singleton = 1"
      ).one();
      if (
        current.live_until !== initialExpiry ||
        typeof current.live_until !== "string" ||
        Date.parse(current.live_until) > nowMs
      ) return false;

      // Expiration restores the global kill switch but deliberately preserves
      // continuous_automation_enabled; only a trusted scheduled cycle can
      // request a fresh lease, and only while that separate flag remains on.
      this.sql().exec(
        "UPDATE system_control SET live_submission_enabled = 0, global_kill_switch_active = 1, live_until = NULL, updated_at = ? WHERE singleton = 1",
        now
      );
      this.sql().exec(
        "INSERT INTO system_events (event_id, event_type, occurred_at, details_sha256) VALUES (?, 'EXECUTION_LEASE_EXPIRED', ?, ?)",
        crypto.randomUUID(), now, eventHash
      );
      return true;
    });
  }

  async scheduleNextExpiry() {
    const row = this.sql().exec(
      "SELECT MIN(expires_at) AS next_expiry FROM order_intents WHERE status = 'PREPARED_NOT_SUBMITTED'"
    ).toArray()[0];
    const oneShot = this.sql().exec(
      "SELECT MIN(expires_at) AS next_expiry FROM one_shot_orders WHERE status = 'AUTHORIZED'"
    ).toArray()[0];
    const control = this.sql().exec(
      "SELECT live_until FROM system_control WHERE singleton = 1"
    ).one();
    const candidates = [row?.next_expiry, oneShot?.next_expiry, control?.live_until]
      .filter((value) => typeof value === "string")
      .map((value) => Date.parse(value))
      .filter((value) => Number.isFinite(value));
    if (!candidates.length) {
      await this.ctx.storage.deleteAlarm();
      return;
    }
    await this.ctx.storage.setAlarm(Math.min(...candidates));
  }

  async alarm() {
    await this.expireLiveExecutionLease();
    await this.expireStalePreparedIntents();
    await this.scheduleNextExpiry();
  }

  async getStatus() {
    await this.expireLiveExecutionLease();
    await this.expireStalePreparedIntents();
    await this.scheduleNextExpiry();
    const control = this.sql().exec(
      "SELECT live_submission_enabled, global_kill_switch_active, continuous_automation_enabled, active_profile_id, active_profile_version, live_until FROM system_control WHERE singleton = 1"
    ).one();
    const counts = this.sql().exec(
      "SELECT status, COUNT(*) AS count FROM order_intents GROUP BY status ORDER BY status"
    ).toArray();
    const recent = this.sql().exec(
      "SELECT intent_id, symbol, side, channel, status, created_at FROM order_intents ORDER BY created_at DESC LIMIT 10"
    ).toArray();
    return {
      live_submission_enabled: control.live_submission_enabled === 1,
      global_kill_switch_active: control.global_kill_switch_active === 1,
      continuous_automation_enabled: control.continuous_automation_enabled === 1,
      live_until: control.live_until,
      active_filter_profile: control.active_profile_id ? {
        profile_id: control.active_profile_id,
        version: control.active_profile_version,
      } : null,
      order_counts: counts,
      recent_intents: recent,
      execution_capability: "LEDGER_ONLY_NO_BROKER_SUBMISSION",
    };
  }

  async listProfiles() {
    return this.sql().exec(
      "SELECT profile_id, version, name, status, config_json, config_sha256, created_at, activated_at FROM filter_profiles ORDER BY created_at DESC LIMIT 50"
    ).toArray().map((row) => ({
      profile_id: row.profile_id,
      version: row.version,
      name: row.name,
      status: row.status,
      config: JSON.parse(row.config_json),
      config_sha256: row.config_sha256,
      created_at: row.created_at,
      activated_at: row.activated_at,
    }));
  }

  async saveProfileDraft(input) {
    const error = validateProfile(input);
    if (error) return { ok: false, error };
    const configJson = canonicalJson(input.config);
    const configHash = await sha256(configJson);
    const createdAt = new Date().toISOString();
    return this.ctx.storage.transactionSync(() => {
      const current = this.sql().exec(
        "SELECT config_sha256, name FROM filter_profiles WHERE profile_id = ? AND version = ?",
        input.profile_id, input.version
      ).toArray()[0];
      if (current) {
        if (current.config_sha256 === configHash && current.name === input.name.trim()) {
          return { ok: true, duplicate: true, status: "DRAFT", profile_id: input.profile_id, version: input.version };
        }
        return { ok: false, error: "PROFILE_VERSION_CONFLICT" };
      }
      this.sql().exec(
        "INSERT INTO filter_profiles (profile_id, version, name, status, config_json, config_sha256, created_at) VALUES (?, ?, ?, 'DRAFT', ?, ?, ?)",
        input.profile_id, input.version, input.name.trim(), configJson, configHash, createdAt
      );
      return { ok: true, duplicate: false, status: "DRAFT", profile_id: input.profile_id, version: input.version, config_sha256: configHash };
    });
  }

  async activateProfile(input) {
    if (!isRecord(input) || input.confirm !== true) return { ok: false, error: "EXPLICIT_FILTER_ACTIVATION_CONFIRMATION_REQUIRED" };
    if (typeof input.profile_id !== "string" || !Number.isSafeInteger(input.version)) {
      return { ok: false, error: "PROFILE_REFERENCE_INVALID" };
    }
    const now = new Date().toISOString();
    const auditHash = await sha256({ event_type: "FILTER_PROFILE_ACTIVATED", profile_id: input.profile_id, version: input.version, user_confirmed: true });
    return this.ctx.storage.transactionSync(() => {
      const profile = this.sql().exec(
        "SELECT profile_id, version, status FROM filter_profiles WHERE profile_id = ? AND version = ?",
        input.profile_id, input.version
      ).toArray()[0];
      if (!profile) return { ok: false, error: "FILTER_PROFILE_NOT_FOUND" };
      this.sql().exec("UPDATE filter_profiles SET status = 'DRAFT', activated_at = NULL WHERE status = 'ACTIVE'");
      this.sql().exec(
        "UPDATE filter_profiles SET status = 'ACTIVE', activated_at = ? WHERE profile_id = ? AND version = ?",
        now, input.profile_id, input.version
      );
      this.sql().exec(
        "UPDATE system_control SET active_profile_id = ?, active_profile_version = ?, continuous_automation_enabled = 0, live_submission_enabled = 0, global_kill_switch_active = 1, live_until = NULL, updated_at = ? WHERE singleton = 1",
        input.profile_id, input.version, now
      );
      this.sql().exec(
        "INSERT INTO system_events (event_id, event_type, profile_id, profile_version, occurred_at, details_sha256) VALUES (?, 'FILTER_PROFILE_ACTIVATED', ?, ?, ?, ?)",
        crypto.randomUUID(), input.profile_id, input.version, now, auditHash
      );
      return { ok: true, status: "ACTIVE", profile_id: input.profile_id, version: input.version, live_submission_enabled: false };
    });
  }

  async reserveIntent(input) {
    const parsed = normalizeIntent(input);
    if (parsed.error) return { ok: false, error: parsed.error };
    const intent = parsed.value;
    const fingerprint = await sha256(intent);
    const now = new Date().toISOString();

    const result = this.ctx.storage.transactionSync(() => {
      const existingKey = this.sql().exec(
        "SELECT intent_id, intent_fingerprint, status FROM order_intents WHERE idempotency_key = ?",
        intent.idempotency_key
      ).toArray()[0];
      if (existingKey) {
        if (existingKey.intent_fingerprint !== fingerprint) {
          return { ok: false, error: "IDEMPOTENCY_KEY_REUSED_WITH_DIFFERENT_INTENT", conflict: true };
        }
        return { ok: true, duplicate: true, intent_id: existingKey.intent_id, status: existingKey.status };
      }

      const control = this.sql().exec(
        "SELECT active_profile_id, active_profile_version, live_submission_enabled FROM system_control WHERE singleton = 1"
      ).one();
      if (
        control.active_profile_id !== intent.profile_id ||
        control.active_profile_version !== intent.profile_version
      ) return { ok: false, error: "FILTER_PROFILE_NOT_ACTIVE" };

      const sameSymbol = this.sql().exec(
        "SELECT intent_id, status FROM order_intents WHERE isin = ? AND status IN ('PREPARED_NOT_SUBMITTED','SUBMITTING','ACKNOWLEDGED','UNKNOWN','OPEN','PARTIALLY_FILLED','CANCEL_PENDING') LIMIT 1",
        intent.isin
      ).toArray()[0];
      if (sameSymbol) return { ok: false, error: "ACTIVE_ORDER_FOR_ISIN_EXISTS", existing_intent_id: sameSymbol.intent_id };


      this.sql().exec(
        "INSERT INTO order_intents (intent_id, idempotency_key, profile_id, profile_version, symbol, isin, side, channel, limit_price, quantity, strategy, evidence_sha256, intent_fingerprint, status, created_at, expires_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PREPARED_NOT_SUBMITTED', ?, ?, ?)",
        intent.intent_id, intent.idempotency_key, intent.profile_id, intent.profile_version,
        intent.symbol, intent.isin, intent.side, intent.channel, intent.limit_price, intent.quantity,
        intent.strategy, intent.evidence_sha256, fingerprint, intent.created_at, intent.expires_at, now
      );
      this.sql().exec(
        "INSERT INTO order_events (event_id, intent_id, from_status, to_status, reason_code, occurred_at, details_sha256) VALUES (?, ?, NULL, 'PREPARED_NOT_SUBMITTED', 'PRETRADE_GATE_PASSED_LEDGER_ONLY', ?, ?)",
        crypto.randomUUID(), intent.intent_id, now, fingerprint
      );
      return {
        ok: true,
        duplicate: false,
        intent_id: intent.intent_id,
        status: "PREPARED_NOT_SUBMITTED",
        live_submission_enabled: control.live_submission_enabled === 1,
      };
    });
    if (result.ok && !result.duplicate) await this.scheduleNextExpiry();
    return result;
  }


  async authorizeOneShotOrder(input) {
    const parsed = normalizeOneShotOrder(input);
    if (parsed.error) return { ok: false, error: parsed.error };
    const request = parsed.value;
    const fingerprint = await sha256(request);
    const now = new Date().toISOString();
    const eventHash = await sha256({
      event_type: "ONE_SHOT_ORDER_AUTHORIZED",
      request_id: request.request_id,
      evidence_sha256: request.evidence_sha256,
    });
    return this.ctx.storage.transactionSync(() => {
      const byKey = this.sql().exec(
        "SELECT request_id, fingerprint, status FROM one_shot_orders WHERE idempotency_key = ?",
        request.idempotency_key
      ).toArray()[0];
      if (byKey) {
        if (byKey.fingerprint !== fingerprint) {
          return { ok: false, error: "ONE_SHOT_IDEMPOTENCY_KEY_REUSED" };
        }
        return { ok: true, duplicate: true, request_id: byKey.request_id, status: byKey.status };
      }

      const byId = this.sql().exec(
        "SELECT request_id, fingerprint, status FROM one_shot_orders WHERE request_id = ?",
        request.request_id
      ).toArray()[0];
      if (byId) return { ok: false, error: "ONE_SHOT_REQUEST_ID_ALREADY_USED" };

      const control = this.sql().exec(
        "SELECT live_submission_enabled, global_kill_switch_active FROM system_control WHERE singleton = 1"
      ).one();
      if (
        control.live_submission_enabled !== 0 ||
        control.global_kill_switch_active !== 1
      ) return { ok: false, error: "GLOBAL_KILL_SWITCH_MUST_REMAIN_ACTIVE_FOR_ONE_SHOT" };

      const pending = this.sql().exec(
        "SELECT request_id FROM one_shot_orders WHERE status IN ('AUTHORIZED','SUBMITTING','ACKNOWLEDGED','OPEN','PARTIALLY_FILLED','UNKNOWN') LIMIT 1"
      ).toArray()[0];
      if (pending) return { ok: false, error: "UNRESOLVED_ONE_SHOT_ORDER_ALREADY_EXISTS" };

      const ambiguous = this.sql().exec(
        "SELECT intent_id FROM order_intents WHERE status IN ('SUBMITTING','UNKNOWN') LIMIT 1"
      ).toArray()[0];
      if (ambiguous) return { ok: false, error: "AMBIGUOUS_AUTOMATIC_ORDER_STATE_BLOCKS_ONE_SHOT" };

      const sameSymbol = this.sql().exec(
        "SELECT intent_id FROM order_intents WHERE isin = ? AND status IN ('PREPARED_NOT_SUBMITTED','SUBMITTING','ACKNOWLEDGED','UNKNOWN','OPEN','PARTIALLY_FILLED','CANCEL_PENDING') LIMIT 1",
        request.isin
      ).toArray()[0];
      if (sameSymbol) return { ok: false, error: "ACTIVE_LEDGER_ORDER_FOR_SYMBOL_EXISTS" };

      this.sql().exec(
        "INSERT INTO one_shot_orders (request_id, idempotency_key, symbol, isin, side, channel, limit_price, quantity, price_policy, evidence_sha256, fingerprint, status, created_at, expires_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'AUTHORIZED', ?, ?, ?)",
        request.request_id, request.idempotency_key, request.symbol, request.isin,
        request.side, request.channel, request.limit_price, request.quantity,
        request.price_policy, request.evidence_sha256, fingerprint,
        request.created_at, request.expires_at, now
      );
      this.sql().exec(
        "INSERT INTO one_shot_order_events (event_id, request_id, from_status, to_status, reason_code, occurred_at, details_sha256) VALUES (?, ?, NULL, 'AUTHORIZED', 'EXACT_ONE_ORDER_AUTHORIZED', ?, ?)",
        crypto.randomUUID(), request.request_id, now, eventHash
      );
      return {
        ok: true,
        duplicate: false,
        request_id: request.request_id,
        status: "AUTHORIZED",
        fingerprint,
        global_kill_switch_unchanged: true,
      };
    });
  }

  async beginOneShotOrder(input) {
    if (
      !isRecord(input) ||
      typeof input.request_id !== "string" ||
      !/^[A-Za-z0-9_-]{8,64}$/.test(input.request_id) ||
      typeof input.idempotency_key !== "string" ||
      !/^[A-Za-z0-9:_-]{16,128}$/.test(input.idempotency_key) ||
      typeof input.fingerprint !== "string" ||
      !/^[a-f0-9]{64}$/i.test(input.fingerprint)
    ) return { ok: false, error: "ONE_SHOT_BEGIN_BODY_INVALID" };

    const now = new Date().toISOString();
    const eventHash = await sha256({ event_type: "ONE_SHOT_BROKER_SUBMISSION_STARTED", request_id: input.request_id });
    return this.ctx.storage.transactionSync(() => {
      const row = this.sql().exec(
        "SELECT request_id, idempotency_key, fingerprint, status, expires_at FROM one_shot_orders WHERE request_id = ?",
        input.request_id
      ).toArray()[0];
      if (!row) return { ok: false, error: "ONE_SHOT_REQUEST_NOT_FOUND" };
      if (row.idempotency_key !== input.idempotency_key || row.fingerprint !== input.fingerprint) {
        return { ok: false, error: "ONE_SHOT_REQUEST_FINGERPRINT_MISMATCH" };
      }
      const control = this.sql().exec(
        "SELECT live_submission_enabled, global_kill_switch_active FROM system_control WHERE singleton = 1"
      ).one();
      if (
        control.live_submission_enabled !== 0 ||
        control.global_kill_switch_active !== 1
      ) return { ok: false, error: "GLOBAL_KILL_SWITCH_MUST_REMAIN_ACTIVE_FOR_ONE_SHOT" };
      if (row.status !== "AUTHORIZED") return { ok: false, error: "ONE_SHOT_REQUEST_NOT_AUTHORIZED" };
      if (Date.parse(row.expires_at) <= Date.parse(now)) {
        this.sql().exec(
          "UPDATE one_shot_orders SET status = 'EXPIRED', updated_at = ?, reason_code = 'ONE_SHOT_AUTHORIZATION_EXPIRED' WHERE request_id = ?",
          now, input.request_id
        );
        return { ok: false, error: "ONE_SHOT_AUTHORIZATION_EXPIRED" };
      }
      this.sql().exec(
        "UPDATE one_shot_orders SET status = 'SUBMITTING', updated_at = ? WHERE request_id = ? AND status = 'AUTHORIZED'",
        now, input.request_id
      );
      this.sql().exec(
        "INSERT INTO one_shot_order_events (event_id, request_id, from_status, to_status, reason_code, occurred_at, details_sha256) VALUES (?, ?, 'AUTHORIZED', 'SUBMITTING', 'ONE_SHOT_SUBMISSION_STARTED', ?, ?)",
        crypto.randomUUID(), input.request_id, now, eventHash
      );
      return { ok: true, duplicate: false, request_id: input.request_id, status: "SUBMITTING" };
    });
  }

  async recordOneShotOrderResult(input) {
    if (
      !isRecord(input) ||
      typeof input.request_id !== "string" ||
      !/^[A-Za-z0-9_-]{8,64}$/.test(input.request_id) ||
      typeof input.to_status !== "string" ||
      typeof input.reason_code !== "string" ||
      !/^[A-Z0-9_]{3,80}$/.test(input.reason_code)
    ) return { ok: false, error: "ONE_SHOT_RESULT_BODY_INVALID" };
    const allowed = new Set([
      "ACKNOWLEDGED","OPEN","PARTIALLY_FILLED","FILLED","UNKNOWN",
      "REJECTED","CANCELLED","EXPIRED","FAILED_SAFE",
    ]);
    if (!allowed.has(input.to_status)) return { ok: false, error: "ONE_SHOT_RESULT_STATUS_INVALID" };
    const brokerOrderId = input.broker_order_id == null ? null : String(input.broker_order_id).trim();
    if (brokerOrderId != null && !/^[A-Za-z0-9_-]{1,120}$/.test(brokerOrderId)) {
      return { ok: false, error: "ONE_SHOT_BROKER_ORDER_ID_INVALID" };
    }
    const now = new Date().toISOString();
    const detailsHash = await sha256({
      request_id: input.request_id,
      to_status: input.to_status,
      reason_code: input.reason_code,
      broker_order_id: brokerOrderId,
    });
    return this.ctx.storage.transactionSync(() => {
      const row = this.sql().exec(
        "SELECT status FROM one_shot_orders WHERE request_id = ?",
        input.request_id
      ).toArray()[0];
      if (!row) return { ok: false, error: "ONE_SHOT_REQUEST_NOT_FOUND" };
      const transitions = {
        SUBMITTING: new Set(["ACKNOWLEDGED","UNKNOWN","REJECTED","FAILED_SAFE"]),
        ACKNOWLEDGED: new Set(["OPEN","PARTIALLY_FILLED","FILLED","UNKNOWN","REJECTED","CANCELLED","EXPIRED"]),
        OPEN: new Set(["PARTIALLY_FILLED","FILLED","UNKNOWN","CANCELLED","EXPIRED"]),
        PARTIALLY_FILLED: new Set(["FILLED","UNKNOWN","CANCELLED","EXPIRED"]),
        UNKNOWN: new Set(["ACKNOWLEDGED","OPEN","PARTIALLY_FILLED","FILLED","REJECTED","CANCELLED","EXPIRED"]),
      };
      if (!transitions[row.status]?.has(input.to_status)) {
        return { ok: false, error: "ONE_SHOT_INVALID_STATUS_TRANSITION", current_status: row.status };
      }
      this.sql().exec(
        "UPDATE one_shot_orders SET status = ?, updated_at = ?, broker_order_id = ?, reason_code = ? WHERE request_id = ?",
        input.to_status, now, brokerOrderId, input.reason_code, input.request_id
      );
      this.sql().exec(
        "INSERT INTO one_shot_order_events (event_id, request_id, from_status, to_status, reason_code, occurred_at, details_sha256) VALUES (?, ?, ?, ?, ?, ?, ?)",
        crypto.randomUUID(), input.request_id, row.status, input.to_status, input.reason_code, now, detailsHash
      );
      return { ok: true, request_id: input.request_id, status: input.to_status };
    });
  }


  async getOneShotOrder(requestId) {
    if (typeof requestId !== "string" || !/^[A-Za-z0-9_-]{8,64}$/.test(requestId)) {
      return { ok: false, error: "ONE_SHOT_REQUEST_ID_INVALID" };
    }
    const row = this.sql().exec(
      "SELECT request_id, symbol, isin, side, channel, limit_price, quantity, price_policy, status, broker_order_id, reason_code, created_at, expires_at, updated_at FROM one_shot_orders WHERE request_id = ?",
      requestId
    ).toArray()[0];
    if (!row) return { ok: false, error: "ONE_SHOT_REQUEST_NOT_FOUND" };
    const events = this.sql().exec(
      "SELECT event_id, from_status, to_status, reason_code, occurred_at, details_sha256 FROM one_shot_order_events WHERE request_id = ? ORDER BY occurred_at",
      requestId
    ).toArray();
    return { ok: true, order: row, events };
  }

  async getIntent(intentId) {
    if (typeof intentId !== "string" || !/^[A-Za-z0-9_-]{8,64}$/.test(intentId)) {
      return { ok: false, error: "INTENT_ID_INVALID" };
    }
    const row = this.sql().exec(
      "SELECT intent_id, idempotency_key, profile_id, profile_version, symbol, isin, side, channel, limit_price, quantity, strategy, evidence_sha256, status, created_at, expires_at, updated_at, broker_order_id FROM order_intents WHERE intent_id = ?",
      intentId
    ).toArray()[0];
    if (!row) return { ok: false, error: "INTENT_NOT_FOUND" };
    const events = this.sql().exec(
      "SELECT event_id, from_status, to_status, reason_code, occurred_at, details_sha256 FROM order_events WHERE intent_id = ? ORDER BY occurred_at",
      intentId
    ).toArray();
    return { ok: true, intent: row, events };
  }


  async enableContinuousAutomation(input) {
    if (
      !isRecord(input) ||
      input.confirmation !== "ENABLE_CONTINUOUS_MOFID_AUTOMATION" ||
      typeof input.profile_id !== "string" ||
      !/^[A-Za-z0-9_-]{8,64}$/.test(input.profile_id) ||
      !Number.isSafeInteger(input.profile_version) ||
      input.profile_version < 1 ||
      typeof input.reason !== "string" ||
      input.reason.trim().length < 8 ||
      input.reason.length > 200
    ) return { ok: false, error: "CONTINUOUS_AUTOMATION_EXPLICIT_CONFIRMATION_REQUIRED" };

    const now = new Date().toISOString();
    const auditHash = await sha256({
      event_type: "CONTINUOUS_AUTOMATION_ENABLED",
      profile_id: input.profile_id,
      profile_version: input.profile_version,
      reason: input.reason.trim(),
      live_submission_enabled: false,
      global_kill_switch_active: true,
    });
    const result = this.ctx.storage.transactionSync(() => {
      const control = this.sql().exec(
        "SELECT active_profile_id, active_profile_version, live_submission_enabled, global_kill_switch_active FROM system_control WHERE singleton = 1"
      ).one();
      if (
        control.active_profile_id !== input.profile_id ||
        control.active_profile_version !== input.profile_version
      ) return { ok: false, error: "ACTIVE_FILTER_PROFILE_MISMATCH" };
      if (
        control.live_submission_enabled !== 0 ||
        control.global_kill_switch_active !== 1
      ) return { ok: false, error: "DISARM_BEFORE_ENABLING_CONTINUOUS_AUTOMATION" };

      const activeProfile = this.sql().exec(
        "SELECT config_json FROM filter_profiles WHERE profile_id = ? AND version = ? AND status = 'ACTIVE'",
        input.profile_id, input.profile_version
      ).toArray()[0];
      if (!activeProfile) return { ok: false, error: "ACTIVE_FILTER_PROFILE_NOT_FOUND" };
      let config;
      try { config = JSON.parse(activeProfile.config_json); } catch { config = null; }
      if (
        !isRecord(config) ||
        config.enabled !== true ||
        config.schema_version !== 1 ||
        !Array.isArray(config.filters) ||
        config.filters.length < 1 ||
        !Array.isArray(config.sides) ||
        !config.sides.includes("BUY") ||
        !["auto", "online", "offline"].includes(config.channel_policy) ||
        !["broker_prefilled", "route_aware"].includes(config.price_policy) ||
        !isRecord(config.sizing) ||
        !isRecord(config.risk)
      ) return { ok: false, error: "ACTIVE_FILTER_PROFILE_NOT_CONTINUOUS_ORDER_READY" };

      const ambiguous = this.sql().exec(
        "SELECT intent_id FROM order_intents WHERE status IN ('SUBMITTING','UNKNOWN') LIMIT 1"
      ).toArray()[0];
      if (ambiguous) return { ok: false, error: "AMBIGUOUS_ORDER_STATE_BLOCKS_CONTINUOUS_AUTOMATION" };
      const oneShot = this.sql().exec(
        "SELECT request_id FROM one_shot_orders WHERE status IN ('AUTHORIZED','SUBMITTING','ACKNOWLEDGED','OPEN','PARTIALLY_FILLED','UNKNOWN') LIMIT 1"
      ).toArray()[0];
      if (oneShot) return { ok: false, error: "UNRESOLVED_ONE_SHOT_ORDER_BLOCKS_CONTINUOUS_AUTOMATION" };

      const alreadyEnabled = this.sql().exec(
        "SELECT continuous_automation_enabled FROM system_control WHERE singleton = 1"
      ).one().continuous_automation_enabled === 1;
      if (!alreadyEnabled) {
        this.sql().exec(
          "UPDATE system_control SET continuous_automation_enabled = 1, live_submission_enabled = 0, global_kill_switch_active = 1, live_until = NULL, updated_at = ? WHERE singleton = 1",
          now
        );
        this.sql().exec(
          "INSERT INTO system_events (event_id, event_type, profile_id, profile_version, occurred_at, details_sha256) VALUES (?, 'CONTINUOUS_AUTOMATION_ENABLED', ?, ?, ?, ?)",
          crypto.randomUUID(), input.profile_id, input.profile_version, now, auditHash
        );
      }
      return {
        ok: true,
        continuous_automation_enabled: true,
        live_submission_enabled: false,
        global_kill_switch_active: true,
        profile_id: input.profile_id,
        profile_version: input.profile_version,
        first_order_not_submitted: true,
      };
    });
    await this.scheduleNextExpiry();
    return result;
  }

  async disableContinuousAutomation(input) {
    if (
      !isRecord(input) ||
      input.confirmation !== "DISABLE_CONTINUOUS_MOFID_AUTOMATION" ||
      typeof input.reason !== "string" ||
      input.reason.trim().length < 4 ||
      input.reason.length > 200
    ) return { ok: false, error: "CONTINUOUS_AUTOMATION_DISABLE_CONFIRMATION_REQUIRED" };

    const now = new Date().toISOString();
    const auditHash = await sha256({
      event_type: "CONTINUOUS_AUTOMATION_DISABLED",
      reason: input.reason.trim(),
      broker_operation: "none",
    });
    const wasEnabled = this.ctx.storage.transactionSync(() => {
      const row = this.sql().exec(
        "SELECT continuous_automation_enabled FROM system_control WHERE singleton = 1"
      ).one();
      this.sql().exec(
        "UPDATE system_control SET continuous_automation_enabled = 0, live_submission_enabled = 0, global_kill_switch_active = 1, live_until = NULL, updated_at = ? WHERE singleton = 1",
        now
      );
      this.sql().exec(
        "INSERT INTO system_events (event_id, event_type, occurred_at, details_sha256) VALUES (?, 'CONTINUOUS_AUTOMATION_DISABLED', ?, ?)",
        crypto.randomUUID(), now, auditHash
      );
      return row.continuous_automation_enabled === 1;
    });
    await this.scheduleNextExpiry();
    return {
      ok: true,
      was_enabled: wasEnabled,
      continuous_automation_enabled: false,
      live_submission_enabled: false,
      global_kill_switch_active: true,
      broker_orders_cancelled: false,
    };
  }

  async armContinuousExecution(input) {
    if (
      !isRecord(input) ||
      typeof input.profile_id !== "string" ||
      !/^[A-Za-z0-9_-]{8,64}$/.test(input.profile_id) ||
      !Number.isSafeInteger(input.profile_version) ||
      input.profile_version < 1
    ) return { ok: false, error: "CONTINUOUS_ARM_PROFILE_REFERENCE_INVALID" };

    const nowMs = Date.now();
    const now = new Date(nowMs).toISOString();
    const liveUntil = new Date(nowMs + 10 * 60 * 1000).toISOString();
    const auditHash = await sha256({
      event_type: "CONTINUOUS_EXECUTION_LEASE_RENEWED",
      profile_id: input.profile_id,
      profile_version: input.profile_version,
      live_until: liveUntil,
      workflow_run_id: String(input.workflow_run_id || "").slice(0, 40),
    });
    const result = this.ctx.storage.transactionSync(() => {
      const control = this.sql().exec(
        "SELECT active_profile_id, active_profile_version, continuous_automation_enabled, live_submission_enabled, global_kill_switch_active FROM system_control WHERE singleton = 1"
      ).one();
      if (control.continuous_automation_enabled !== 1) {
        return { ok: false, error: "CONTINUOUS_AUTOMATION_NOT_ENABLED" };
      }
      if (
        control.active_profile_id !== input.profile_id ||
        control.active_profile_version !== input.profile_version
      ) return { ok: false, error: "ACTIVE_FILTER_PROFILE_MISMATCH" };

      const activeProfile = this.sql().exec(
        "SELECT config_json FROM filter_profiles WHERE profile_id = ? AND version = ? AND status = 'ACTIVE'",
        input.profile_id, input.profile_version
      ).toArray()[0];
      if (!activeProfile) return { ok: false, error: "ACTIVE_FILTER_PROFILE_NOT_FOUND" };
      let config;
      try { config = JSON.parse(activeProfile.config_json); } catch { config = null; }
      if (
        !isRecord(config) ||
        config.enabled !== true ||
        config.schema_version !== 1 ||
        !Array.isArray(config.filters) ||
        config.filters.length < 1 ||
        !Array.isArray(config.sides) ||
        !config.sides.includes("BUY") ||
        !["auto", "online", "offline"].includes(config.channel_policy) ||
        !["broker_prefilled", "route_aware"].includes(config.price_policy) ||
        !isRecord(config.sizing) ||
        !isRecord(config.risk)
      ) return { ok: false, error: "ACTIVE_FILTER_PROFILE_NOT_CONTINUOUS_ORDER_READY" };

      const ambiguous = this.sql().exec(
        "SELECT intent_id FROM order_intents WHERE status IN ('SUBMITTING','UNKNOWN') LIMIT 1"
      ).toArray()[0];
      if (ambiguous) return { ok: false, error: "AMBIGUOUS_ORDER_STATE_BLOCKS_CONTINUOUS_AUTOMATION" };
      const oneShot = this.sql().exec(
        "SELECT request_id FROM one_shot_orders WHERE status IN ('AUTHORIZED','SUBMITTING','ACKNOWLEDGED','OPEN','PARTIALLY_FILLED','UNKNOWN') LIMIT 1"
      ).toArray()[0];
      if (oneShot) return { ok: false, error: "UNRESOLVED_ONE_SHOT_ORDER_BLOCKS_CONTINUOUS_AUTOMATION" };

      this.sql().exec(
        "UPDATE system_control SET live_submission_enabled = 1, global_kill_switch_active = 0, live_until = ?, updated_at = ? WHERE singleton = 1",
        liveUntil, now
      );
      this.sql().exec(
        "INSERT INTO system_events (event_id, event_type, profile_id, profile_version, occurred_at, details_sha256) VALUES (?, 'CONTINUOUS_EXECUTION_LEASE_RENEWED', ?, ?, ?, ?)",
        crypto.randomUUID(), input.profile_id, input.profile_version, now, auditHash
      );
      return {
        ok: true,
        duplicate: false,
        continuous_automation_enabled: true,
        live_submission_enabled: true,
        global_kill_switch_active: false,
        live_until: liveUntil,
        profile_id: input.profile_id,
        profile_version: input.profile_version,
      };
    });
    if (result.ok) await this.scheduleNextExpiry();
    return result;
  }

  async armExecution(input) {
    if (
      !isRecord(input) ||
      input.confirmation !== "ARM_LIVE_MOFID_ORDERS_FOR_10_MINUTES" ||
      typeof input.profile_id !== "string" ||
      !Number.isSafeInteger(input.profile_version) ||
      typeof input.reason !== "string" ||
      input.reason.trim().length < 8 ||
      input.reason.length > 200
    ) return { ok: false, error: "EXPLICIT_TIME_LIMITED_ARM_CONFIRMATION_REQUIRED" };

    const nowMs = Date.now();
    const now = new Date(nowMs).toISOString();
    const liveUntil = new Date(nowMs + 10 * 60 * 1000).toISOString();
    const auditHash = await sha256({
      event_type: "EXECUTION_ARMED",
      profile_id: input.profile_id,
      profile_version: input.profile_version,
      live_until: liveUntil,
      reason: input.reason.trim(),
    });
    const result = this.ctx.storage.transactionSync(() => {
      const control = this.sql().exec(
        "SELECT active_profile_id, active_profile_version, live_submission_enabled, global_kill_switch_active, continuous_automation_enabled FROM system_control WHERE singleton = 1"
      ).one();
      if (
        control.active_profile_id !== input.profile_id ||
        control.active_profile_version !== input.profile_version
      ) return { ok: false, error: "ACTIVE_FILTER_PROFILE_MISMATCH" };
      if (control.continuous_automation_enabled === 1) {
        return { ok: false, error: "CONTINUOUS_AUTOMATION_ENABLED_USE_LEASE_RENEWAL" };
      }
      if (control.live_submission_enabled === 1 || control.global_kill_switch_active === 0) {
        return { ok: false, error: "EXECUTION_ALREADY_ARMED_DISARM_FIRST" };
      }

      const activeProfile = this.sql().exec(
        "SELECT config_json FROM filter_profiles WHERE profile_id = ? AND version = ? AND status = 'ACTIVE'",
        input.profile_id, input.profile_version
      ).toArray()[0];
      if (!activeProfile) return { ok: false, error: "ACTIVE_FILTER_PROFILE_NOT_FOUND" };
      let config;
      try { config = JSON.parse(activeProfile.config_json); } catch { config = null; }
      if (
        !config ||
        config.enabled !== true ||
        config.schema_version !== 1 ||
        !Array.isArray(config.filters) ||
        config.filters.length < 1 ||
        !isRecord(config.sizing) ||
        !isRecord(config.risk)
      ) {
        return { ok: false, error: "ACTIVE_FILTER_PROFILE_DISABLED_OR_INVALID" };
      }

      const ambiguous = this.sql().exec(
        "SELECT intent_id FROM order_intents WHERE status IN ('SUBMITTING','UNKNOWN') LIMIT 1"
      ).toArray()[0];
      if (ambiguous) return { ok: false, error: "AMBIGUOUS_ORDER_STATE_BLOCKS_ARM" };

      this.sql().exec(
        "UPDATE system_control SET live_submission_enabled = 1, global_kill_switch_active = 0, live_until = ?, updated_at = ? WHERE singleton = 1",
        liveUntil, now
      );
      this.sql().exec(
        "INSERT INTO system_events (event_id, event_type, profile_id, profile_version, occurred_at, details_sha256) VALUES (?, 'EXECUTION_ARMED', ?, ?, ?, ?)",
        crypto.randomUUID(), input.profile_id, input.profile_version, now, auditHash
      );
      return {
        ok: true,
        live_submission_enabled: true,
        global_kill_switch_active: false,
        live_until: liveUntil,
        profile_id: input.profile_id,
        profile_version: input.profile_version,
      };
    });
    if (result.ok) await this.scheduleNextExpiry();
    return result;
  }

  async disarmExecution(input) {
    const reason = isRecord(input) && typeof input.reason_code === "string" &&
      /^[A-Z0-9_]{3,80}$/.test(input.reason_code)
      ? input.reason_code : "OPERATOR_KILL_SWITCH";
    const now = new Date().toISOString();
    const auditHash = await sha256({ event_type: "EXECUTION_DISARMED", reason_code: reason });
    this.ctx.storage.transactionSync(() => {
      this.ctx.storage.sql.exec(
        "UPDATE system_control SET live_submission_enabled = 0, global_kill_switch_active = 1, continuous_automation_enabled = 0, live_until = NULL, updated_at = ? WHERE singleton = 1",
        now
      );
      this.ctx.storage.sql.exec(
        "INSERT INTO system_events (event_id, event_type, occurred_at, details_sha256) VALUES (?, 'EXECUTION_DISARMED', ?, ?)",
        crypto.randomUUID(), now, auditHash
      );
    });
    await this.scheduleNextExpiry();
    return { ok: true, live_submission_enabled: false, global_kill_switch_active: true };
  }

  async beginSubmission(input) {
    if (
      !isRecord(input) ||
      typeof input.intent_id !== "string" ||
      !/^[A-Za-z0-9_-]{8,64}$/.test(input.intent_id) ||
      typeof input.idempotency_key !== "string" ||
      !/^[A-Za-z0-9:_-]{16,128}$/.test(input.idempotency_key)
    ) return { ok: false, error: "BEGIN_SUBMISSION_BODY_INVALID" };

    await this.expireStalePreparedIntents();
    const now = new Date().toISOString();
    const eventHash = await sha256({
      event_type: "BROKER_UI_SUBMISSION_STARTED",
      intent_id: input.intent_id,
    });
    return this.ctx.storage.transactionSync(() => {
      const control = this.sql().exec(
        "SELECT live_submission_enabled, global_kill_switch_active, active_profile_id, active_profile_version, live_until FROM system_control WHERE singleton = 1"
      ).one();
      const liveUntilMs = typeof control.live_until === "string" ? Date.parse(control.live_until) : NaN;
      if (
        control.live_submission_enabled !== 1 ||
        control.global_kill_switch_active !== 0 ||
        !Number.isFinite(liveUntilMs) ||
        liveUntilMs <= Date.parse(now)
      ) return { ok: false, error: "LIVE_EXECUTION_NOT_ARMED" };

      const row = this.sql().exec(
        "SELECT intent_id, idempotency_key, profile_id, profile_version, status, expires_at FROM order_intents WHERE intent_id = ?",
        input.intent_id
      ).toArray()[0];
      if (!row) return { ok: false, error: "INTENT_NOT_FOUND" };
      if (row.idempotency_key !== input.idempotency_key) {
        return { ok: false, error: "IDEMPOTENCY_KEY_MISMATCH" };
      }
      if (
        !["online", "offline"].includes(row.channel) ||
        (row.channel === "offline" && row.side !== "BUY")
      ) {
        return { ok: false, error: "BROKER_ADAPTER_NOT_ENABLED_FOR_INTENT" };
      }
      if (row.status !== "PREPARED_NOT_SUBMITTED") {
        return { ok: false, error: "INTENT_NOT_PREPARED", current_status: row.status };
      }
      if (Date.parse(row.expires_at) <= Date.parse(now)) {
        return { ok: false, error: "INTENT_EXPIRED" };
      }
      if (
        control.active_profile_id !== row.profile_id ||
        control.active_profile_version !== row.profile_version
      ) return { ok: false, error: "INTENT_PROFILE_NO_LONGER_ACTIVE" };

      this.sql().exec(
        "UPDATE order_intents SET status = 'SUBMITTING', updated_at = ? WHERE intent_id = ? AND status = 'PREPARED_NOT_SUBMITTED'",
        now, input.intent_id
      );
      this.sql().exec(
        "INSERT INTO order_events (event_id, intent_id, from_status, to_status, reason_code, occurred_at, details_sha256) VALUES (?, ?, 'PREPARED_NOT_SUBMITTED', 'SUBMITTING', 'BROKER_UI_SUBMISSION_STARTED', ?, ?)",
        crypto.randomUUID(), input.intent_id, now, eventHash
      );
      return { ok: true, duplicate: false, intent_id: input.intent_id, status: "SUBMITTING" };
    });
  }

  async recordBrokerResult(input) {
    if (
      !isRecord(input) ||
      typeof input.intent_id !== "string" ||
      !/^[A-Za-z0-9_-]{8,64}$/.test(input.intent_id) ||
      typeof input.to_status !== "string" ||
      typeof input.reason_code !== "string" ||
      !/^[A-Z0-9_]{3,80}$/.test(input.reason_code)
    ) return { ok: false, error: "BROKER_RESULT_BODY_INVALID" };

    const to = input.to_status;
    const allowed = new Set([
      "ACKNOWLEDGED", "UNKNOWN", "OPEN", "PARTIALLY_FILLED",
      "FILLED", "REJECTED", "CANCELLED", "EXPIRED", "FAILED_SAFE",
    ]);
    if (!allowed.has(to)) return { ok: false, error: "BROKER_RESULT_STATUS_INVALID" };
    const brokerOrderId = input.broker_order_id == null ? null : String(input.broker_order_id).trim();
    if (brokerOrderId != null && !/^[A-Za-z0-9_-]{1,120}$/.test(brokerOrderId)) {
      return { ok: false, error: "BROKER_ORDER_ID_INVALID" };
    }

    const now = new Date().toISOString();
    const detailsHash = await sha256({
      intent_id: input.intent_id,
      to_status: to,
      reason_code: input.reason_code,
      broker_order_id: brokerOrderId,
    });
    const result = this.ctx.storage.transactionSync(() => {
      const row = this.sql().exec(
        "SELECT status, broker_order_id FROM order_intents WHERE intent_id = ?",
        input.intent_id
      ).toArray()[0];
      if (!row) return { ok: false, error: "INTENT_NOT_FOUND" };
      if (row.broker_order_id && brokerOrderId && row.broker_order_id !== brokerOrderId) {
        return { ok: false, error: "BROKER_ORDER_ID_CONFLICT" };
      }
      if (row.status === to) return { ok: true, duplicate: true, status: to, broker_order_id: row.broker_order_id };
      if (!TRANSITIONS[row.status]?.has(to)) {
        return { ok: false, error: "INVALID_BROKER_STATUS_TRANSITION", current_status: row.status };
      }
      const finalBrokerId = brokerOrderId || row.broker_order_id || null;
      if (["ACKNOWLEDGED", "OPEN", "PARTIALLY_FILLED", "FILLED", "CANCELLED"].includes(to) && !finalBrokerId) {
        return { ok: false, error: "BROKER_ORDER_ID_REQUIRED_FOR_CONFIRMED_STATE" };
      }
      this.sql().exec(
        "UPDATE order_intents SET status = ?, broker_order_id = ?, updated_at = ? WHERE intent_id = ?",
        to, finalBrokerId, now, input.intent_id
      );
      this.sql().exec(
        "INSERT INTO order_events (event_id, intent_id, from_status, to_status, reason_code, occurred_at, details_sha256) VALUES (?, ?, ?, ?, ?, ?, ?)",
        crypto.randomUUID(), input.intent_id, row.status, to, input.reason_code, now, detailsHash
      );
      return { ok: true, status: to, broker_order_id: finalBrokerId };
    });
    if (result.ok && !result.duplicate) await this.scheduleNextExpiry();
    return result;
  }

  async transitionIntent(input) {
    if (!isRecord(input) || typeof input.intent_id !== "string" || typeof input.to_status !== "string") {
      return { ok: false, error: "TRANSITION_BODY_INVALID" };
    }
    const to = input.to_status;
    if (!["BLOCKED", "EXPIRED"].includes(to)) {
      return { ok: false, error: "LIVE_SUBMISSION_LOCKED_NO_BROKER_STATE_CHANGES" };
    }
    const reason = typeof input.reason_code === "string" && /^[A-Z0-9_]{3,80}$/.test(input.reason_code)
      ? input.reason_code : "SAFE_LOCAL_TERMINATION";
    const now = new Date().toISOString();
    const detailsHash = await sha256({ reason_code: reason, broker_operation: "none" });
    const result = this.ctx.storage.transactionSync(() => {
      const row = this.sql().exec(
        "SELECT status FROM order_intents WHERE intent_id = ?",
        input.intent_id
      ).toArray()[0];
      if (!row) return { ok: false, error: "INTENT_NOT_FOUND" };
      if (row.status === to) return { ok: true, duplicate: true, status: to };
      if (!TRANSITIONS[row.status]?.has(to)) return { ok: false, error: "INVALID_STATUS_TRANSITION", current_status: row.status };
      this.sql().exec(
        "UPDATE order_intents SET status = ?, updated_at = ? WHERE intent_id = ?",
        to, now, input.intent_id
      );
      this.sql().exec(
        "INSERT INTO order_events (event_id, intent_id, from_status, to_status, reason_code, occurred_at, details_sha256) VALUES (?, ?, ?, ?, ?, ?, ?)",
        crypto.randomUUID(), input.intent_id, row.status, to, reason, now, detailsHash
      );
      return { ok: true, status: to, live_submission_enabled: false };
    });
    if (result.ok && !result.duplicate) await this.scheduleNextExpiry();
    return result;
  }
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (request.method === "GET" && url.pathname === "/health") {
      try {
        const id = env.ORDER_LEDGER.idFromName("mofid-primary-account");
        const ledger = env.ORDER_LEDGER.get(id);
        const state = await ledger.getStatus();
        if (state.execution_capability !== "LEDGER_ONLY_NO_BROKER_SUBMISSION") {
          return json({ ok: false, error: "LEDGER_HEALTH_CHECK_FAILED" }, 503);
        }
        return json({
          ok: true,
          service: "mofid-order-ledger",
          mode: "LEDGER_ONLY",
          storage_ready: true,
        });
      } catch {
        return json({ ok: false, error: "LEDGER_UNAVAILABLE" }, 503);
      }
    }
    if (request.method !== "GET" && request.method !== "POST") {
      return json({ ok: false, error: "METHOD_NOT_ALLOWED" }, 405);
    }
    const authResult = await verifyGithubActionsToken(request);
    if (authResult !== true) {
      return json({
        ok: false,
        error: "UNAUTHORIZED_WORKFLOW_IDENTITY",
        diagnostic: authResult,
      }, 401);
    }

    try {
      const id = env.ORDER_LEDGER.idFromName("mofid-primary-account");
      const ledger = env.ORDER_LEDGER.get(id);

      if (request.method === "GET" && url.pathname === "/v1/status") {
        return json(await ledger.getStatus());
      }
      if (request.method === "GET" && url.pathname === "/v1/profiles") {
        return json({ profiles: await ledger.listProfiles() });
      }
      if (request.method === "GET" && url.pathname.startsWith("/v1/one-shot/")) {
        const requestId = decodeURIComponent(url.pathname.slice("/v1/one-shot/".length));
        const result = await ledger.getOneShotOrder(requestId);
        return json(result, result.ok ? 200 : 404);
      }
      if (request.method === "GET" && url.pathname.startsWith("/v1/intents/")) {
        const intentId = decodeURIComponent(url.pathname.slice("/v1/intents/".length));
        const result = await ledger.getIntent(intentId);
        return json(result, result.ok ? 200 : 404);
      }

      if (request.method === "POST") {
        const body = await readJsonBody(request);
        if (body.error) return json({ ok: false, error: body.error }, 400);
        let result;
        if (url.pathname === "/v1/profiles/draft") result = await ledger.saveProfileDraft(body.value);
        else if (url.pathname === "/v1/profiles/activate") result = await ledger.activateProfile(body.value);
        else if (url.pathname === "/v1/execution/arm") result = await ledger.armExecution(body.value);
        else if (url.pathname === "/v1/execution/disarm") result = await ledger.disarmExecution(body.value);
        else if (url.pathname === "/v1/automation/enable") result = await ledger.enableContinuousAutomation(body.value);
        else if (url.pathname === "/v1/automation/disable") result = await ledger.disableContinuousAutomation(body.value);
        else if (url.pathname === "/v1/automation/renew") result = await ledger.armContinuousExecution(body.value);
        else if (url.pathname === "/v1/intents/reserve") result = await ledger.reserveIntent(body.value);
        else if (url.pathname === "/v1/intents/begin-submission") result = await ledger.beginSubmission(body.value);
        else if (url.pathname === "/v1/intents/broker-result") result = await ledger.recordBrokerResult(body.value);
        else if (url.pathname === "/v1/intents/transition") result = await ledger.transitionIntent(body.value);
        else if (url.pathname === "/v1/one-shot/authorize") result = await ledger.authorizeOneShotOrder(body.value);
        else if (url.pathname === "/v1/one-shot/begin") result = await ledger.beginOneShotOrder(body.value);
        else if (url.pathname === "/v1/one-shot/result") result = await ledger.recordOneShotOrderResult(body.value);
        else return json({ ok: false, error: "NOT_FOUND" }, 404);

        return json(result, result.ok ? 200 : 409);
      }
      return json({ ok: false, error: "NOT_FOUND" }, 404);
    } catch {
      return json({ ok: false, error: "INTERNAL_ERROR" }, 500);
    }
  },
};
