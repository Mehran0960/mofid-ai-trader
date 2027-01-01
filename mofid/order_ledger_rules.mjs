export const ORDER_STATUSES = Object.freeze([
  "PREPARED_NOT_SUBMITTED",
  "SUBMITTING",
  "ACKNOWLEDGED",
  "UNKNOWN",
  "OPEN",
  "PARTIALLY_FILLED",
  "FILLED",
  "REJECTED",
  "CANCEL_PENDING",
  "CANCELLED",
  "EXPIRED",
  "BLOCKED",
  "FAILED_SAFE",
]);

export const LIVE_EXECUTION_STATUSES = new Set([
  "SUBMITTING",
  "ACKNOWLEDGED",
  "UNKNOWN",
  "OPEN",
  "PARTIALLY_FILLED",
  "FILLED",
  "REJECTED",
  "CANCEL_PENDING",
  "CANCELLED",
  "FAILED_SAFE",
]);

export const TERMINAL_STATUSES = new Set([
  "FILLED", "REJECTED", "CANCELLED", "EXPIRED", "BLOCKED", "FAILED_SAFE",
]);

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

export function transitionAllowed(from, to) {
  return TRANSITIONS[from]?.has(to) === true;
}

export function isPlainRecord(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

export function canonicalJson(value) {
  if (Array.isArray(value)) return "[" + value.map(canonicalJson).join(",") + "]";
  if (isPlainRecord(value)) {
    return "{" + Object.keys(value).sort().map(
      (key) => JSON.stringify(key) + ":" + canonicalJson(value[key])
    ).join(",") + "}";
  }
  return JSON.stringify(value);
}

function containsCredentialKey(value, depth = 0) {
  if (depth > 8) return true;
  if (Array.isArray(value)) return value.some((entry) => containsCredentialKey(entry, depth + 1));
  if (!isPlainRecord(value)) return false;
  return Object.entries(value).some(([key, child]) =>
    /(password|passwd|secret|token|cookie|authorization|api[_-]?key|credential)/i.test(key) ||
    containsCredentialKey(child, depth + 1)
  );
}

export function validateProfileDraft(input) {
  if (!isPlainRecord(input)) return "PROFILE_BODY_INVALID";
  if (typeof input.profile_id !== "string" || !/^[A-Za-z0-9_-]{8,64}$/.test(input.profile_id)) {
    return "PROFILE_ID_INVALID";
  }
  if (typeof input.name !== "string" || input.name.trim().length < 2 || input.name.length > 80) {
    return "PROFILE_NAME_INVALID";
  }
  if (!Number.isSafeInteger(input.version) || input.version < 1) return "PROFILE_VERSION_INVALID";
  if (!isPlainRecord(input.config)) return "PROFILE_CONFIG_MUST_BE_OBJECT";
  if (containsCredentialKey(input.config)) return "PROFILE_MUST_NOT_CONTAIN_CREDENTIALS";
  const serialized = canonicalJson(input.config);
  if (serialized.length < 2 || serialized.length > 12000) return "PROFILE_CONFIG_SIZE_INVALID";
  return null;
}

export function validateOrderIntent(input, now = Date.now()) {
  if (!isPlainRecord(input)) return "INTENT_BODY_INVALID";
  if (typeof input.intent_id !== "string" || !/^[A-Za-z0-9_-]{8,64}$/.test(input.intent_id)) {
    return "INTENT_ID_INVALID";
  }
  if (typeof input.idempotency_key !== "string" || !/^[A-Za-z0-9:_-]{16,128}$/.test(input.idempotency_key)) {
    return "IDEMPOTENCY_KEY_INVALID";
  }
  if (typeof input.profile_id !== "string" || !/^[A-Za-z0-9_-]{8,64}$/.test(input.profile_id)) {
    return "ACTIVE_FILTER_PROFILE_REQUIRED";
  }
  if (!Number.isSafeInteger(input.profile_version) || input.profile_version < 1) {
    return "PROFILE_VERSION_INVALID";
  }
  if (typeof input.symbol !== "string" || !input.symbol.trim() || input.symbol.length > 64) {
    return "SYMBOL_INVALID";
  }
  if (typeof input.isin !== "string" || !/^[A-Z]{2}[A-Z0-9]{10}$/.test(input.isin)) {
    return "ISIN_INVALID";
  }
  if (!["BUY", "SELL"].includes(input.side)) return "SIDE_INVALID";
  if (!["online", "offline"].includes(input.channel)) return "CHANNEL_INVALID";
  if (!Number.isSafeInteger(input.limit_price) || input.limit_price <= 0) return "LIMIT_PRICE_INVALID";
  if (!Number.isSafeInteger(input.quantity) || input.quantity <= 0) return "QUANTITY_INVALID";
  if (input.pretrade_status !== "PREPARED_NOT_SUBMITTED") return "PRETRADE_GATE_NOT_PASSED";
  if (typeof input.evidence_sha256 !== "string" || !/^[a-f0-9]{64}$/i.test(input.evidence_sha256)) {
    return "EVIDENCE_HASH_REQUIRED";
  }
  if (typeof input.strategy !== "string" || !input.strategy.trim() || input.strategy.length > 80) {
    return "STRATEGY_INVALID";
  }
  const created = Date.parse(input.created_at);
  const expires = Date.parse(input.expires_at);
  if (!Number.isFinite(created) || !Number.isFinite(expires)) return "INTENT_TIMESTAMPS_INVALID";
  if (created > now + 30000) return "INTENT_CREATED_IN_FUTURE";
  if (expires <= now || expires <= created) return "INTENT_EXPIRED_OR_INVALID";
  return null;
}
