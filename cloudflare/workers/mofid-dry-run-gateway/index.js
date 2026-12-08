const json = (data, status = 200) =>
  new Response(JSON.stringify(data), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": "no-store",
      "x-content-type-options": "nosniff",
      "referrer-policy": "no-referrer"
    }
  });

function safeText(value, max = 80) {
  return typeof value === "string" ? value.trim().slice(0, max) : "";
}

async function readJson(request) {
  const type = request.headers.get("content-type") || "";
  if (!type.toLowerCase().includes("application/json")) return null;
  const raw = await request.text();
  if (raw.length > 8192) return null;
  try { return JSON.parse(raw); } catch { return null; }
}

function authenticated(request, env) {
  const expected = typeof env.COMMAND_TOKEN === "string" ? env.COMMAND_TOKEN : "";
  if (expected.length < 32) return false;
  return (request.headers.get("authorization") || "") === `Bearer ${expected}`;
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (request.method === "GET" && url.pathname === "/health") {
      return json({
        service: "mofid-dry-run-gateway",
        status: "healthy",
        mode: "DRY_RUN_ONLY",
        live_execution_allowed: false,
        command_secret_configured: typeof env.COMMAND_TOKEN === "string" && env.COMMAND_TOKEN.length >= 32,
        database_binding_present: Boolean(env.DB),
        browser_binding_present: Boolean(env.BROWSER),
        broker_credentials_configured: false
      });
    }

    if (url.pathname === "/intents" && request.method === "POST") {
      if (!authenticated(request, env)) {
        const configured = typeof env.COMMAND_TOKEN === "string" && env.COMMAND_TOKEN.length >= 32;
        return configured ? json({ ok: false, code: "UNAUTHORIZED" }, 401) :
          json({ ok: false, code: "COMMAND_SECRET_NOT_CONFIGURED" }, 503);
      }
      const body = await readJson(request);
      if (!body || typeof body !== "object" || Array.isArray(body))
        return json({ ok: false, code: "INVALID_JSON" }, 400);

      const intentId = safeText(body.intent_id, 80);
      const idempotencyKey = safeText(body.idempotency_key, 128);
      const symbol = safeText(body.instrument_code, 32);
      const isin = safeText(body.isin, 32);
      const side = safeText(body.side, 8).toUpperCase();
      const price = Number(body.limit_price);
      const quantity = Number(body.quantity);
      const sourceAt = Number(body.source_at_ms);
      const expiresAt = Number(body.expires_at_ms);
      const now = Date.now();

      if (!/^[A-Za-z0-9._:-]{8,80}$/.test(intentId) ||
          !/^[A-Za-z0-9._:-]{8,128}$/.test(idempotencyKey) ||
          !/^[\p{L}\p{N}._-]{1,32}$/u.test(symbol) ||
          !/^[A-Za-z0-9]{6,32}$/.test(isin) ||
          !["BUY", "SELL"].includes(side) ||
          !Number.isSafeInteger(price) || price <= 0 ||
          !Number.isSafeInteger(quantity) || quantity <= 0 ||
          !Number.isSafeInteger(sourceAt) ||
          !Number.isSafeInteger(expiresAt))
        return json({ ok: false, code: "INVALID_INTENT_FIELDS" }, 400);

      let decision = "SIMULATED";
      let reason = "DRY_RUN_ACCEPTED";
      if (sourceAt > now + 5000 || now - sourceAt > 60000) {
        decision = "BLOCKED"; reason = "STALE_OR_FUTURE_SOURCE_TIMESTAMP";
      } else if (expiresAt <= now || expiresAt > now + 15 * 60 * 1000) {
        decision = "BLOCKED"; reason = "INVALID_EXPIRY_WINDOW";
      }

      try {
        const insertion = await env.DB.prepare(
          "INSERT INTO dry_run_intents (intent_id,idempotency_key,instrument_code,isin,side,limit_price,quantity,source_at_ms,created_at_ms,expires_at_ms,decision,reason_code,mode,live_execution_allowed) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'DRY_RUN',0) ON CONFLICT(idempotency_key) DO NOTHING"
        ).bind(
          intentId,idempotencyKey,symbol,isin,side,price,quantity,sourceAt,now,expiresAt,decision,reason
        ).run();

        const row = await env.DB.prepare(
          "SELECT intent_id,idempotency_key,instrument_code,isin,side,limit_price,quantity,source_at_ms,created_at_ms,expires_at_ms,decision,reason_code,mode,live_execution_allowed FROM dry_run_intents WHERE idempotency_key=?"
        ).bind(idempotencyKey).first();

        if (!row) return json({ ok: false, code: "INTENT_NOT_PERSISTED" }, 500);

        const insertedNew = Number(insertion?.meta?.changes || 0) === 1;
        if (insertedNew) {
          await env.DB.prepare(
            "INSERT INTO dry_run_events (event_id,intent_id,event_type,event_at_ms,details_json) VALUES (?,?,?,?,?)"
          ).bind(
            crypto.randomUUID(),row.intent_id,row.decision === "SIMULATED" ? "SIMULATED" : "BLOCKED",Date.now(),
            JSON.stringify({ reason_code: row.reason_code })
          ).run();
        }

        return json({ ok: true, duplicate: !insertedNew, intent: row });
      } catch {
        return json({ ok: false, code: "DRY_RUN_STORAGE_ERROR" }, 500);
      }
    }

    if (url.pathname === "/intents" && request.method === "GET") {
      if (!authenticated(request, env)) {
        const configured = typeof env.COMMAND_TOKEN === "string" && env.COMMAND_TOKEN.length >= 32;
        return configured ? json({ ok: false, code: "UNAUTHORIZED" }, 401) :
          json({ ok: false, code: "COMMAND_SECRET_NOT_CONFIGURED" }, 503);
      }
      const limit = Math.max(1, Math.min(50, Number(url.searchParams.get("limit")) || 20));
      const rows = await env.DB.prepare(
        "SELECT intent_id,instrument_code,isin,side,limit_price,quantity,source_at_ms,created_at_ms,expires_at_ms,decision,reason_code,mode,live_execution_allowed FROM dry_run_intents ORDER BY created_at_ms DESC LIMIT ?"
      ).bind(limit).all();
      return json({ ok: true, intents: rows.results || [] });
    }
    return json({ ok: false, code: "NOT_FOUND" }, 404);
  }
};
