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

function tehranDate(now = new Date()) {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Tehran",
    year: "numeric",
    month: "2-digit",
    day: "2-digit"
  }).formatToParts(now);
  const values = Object.fromEntries(parts.map(x => [x.type, x.value]));
  return `${values.year}-${values.month}-${values.day}`;
}

async function finishReadonlyRun(env, runKey, values) {
  await env.DB.prepare(
    "UPDATE readonly_session_runs SET completed_at_ms=?,status=?,result_code=?,login_title=?,final_host=?,browser_duration_ms=?,challenge_detected=?,account_data_read=0 WHERE run_key=?"
  ).bind(
    Date.now(), values.status, values.code,
    values.title || null, values.host || null,
    values.durationMs ?? null, values.challenge ? 1 : 0, runKey
  ).run();
}

async function scheduledReadonlyLogin(env) {
  const username = typeof env.MOFID_USERNAME === "string" ? env.MOFID_USERNAME : "";
  const password = typeof env.MOFID_PASSWORD === "string" ? env.MOFID_PASSWORD : "";
  if (!username || !password) return { status: "NOT_STARTED", code: "CREDENTIALS_NOT_CONFIGURED", account_data_read: false };
  if (!env.BROWSER || !env.DB) return { status: "NOT_STARTED", code: "REQUIRED_BINDING_MISSING", account_data_read: false };

  const runKey = tehranDate();
  const started = Date.now();
  const inserted = await env.DB.prepare(
    "INSERT INTO readonly_session_runs(run_key,attempted_at_ms,status,result_code,account_data_read) VALUES(?,?,'RUNNING','STARTED',0) ON CONFLICT(run_key) DO NOTHING"
  ).bind(runKey, started).run();
  if (Number(inserted?.meta?.changes || 0) !== 1) {
    return { status: "SKIPPED", code: "ALREADY_ATTEMPTED_TODAY", account_data_read: false };
  }

  let outcome = { status: "FAILED", code: "BROWSER_RUN_FAILED", title: null, host: null, challenge: false };
  let sessionId = null;
  try {
    const code = `async ({ page }) => {
      await page.goto("https://login.emofid.com/Login", {
        waitUntil: "domcontentloaded",
        timeout: 20000
      });
      const initial = new URL(page.url());
      if (initial.protocol !== "https:" || initial.hostname !== "login.emofid.com") {
        return { code: "UNTRUSTED_INITIAL_LOGIN_ORIGIN", title: await page.title(), host: initial.hostname, challenge: false, authenticated: false };
      }

      const username = page.locator("#user-name");
      const password = page.locator("#password");
      const submit = page.locator('button[type="submit"]');
      if (await username.count() !== 1 || await password.count() !== 1 ||
          await submit.count() !== 1 || !(await username.isVisible()) ||
          !(await password.isVisible()) || !(await submit.isEnabled())) {
        return { code: "EXPECTED_LOGIN_FORM_NOT_FOUND", title: await page.title(), host: initial.hostname, challenge: false, authenticated: false };
      }

      await username.fill(${JSON.stringify(username)});
      await password.fill(${JSON.stringify(password)});
      await submit.click({ timeout: 8000 });
      await page.waitForTimeout(2500);

      const finalUrl = new URL(page.url());
      const title = await page.title();
      const passwordFields = page.locator('input[type="password"]');
      const otpFields = page.locator('input[autocomplete="one-time-code"], input[name*="otp" i], input[id*="otp" i]');
      const captchaFrames = page.locator('iframe[src*="captcha" i], iframe[title*="captcha" i]');
      const challengeText = await page.getByText(/رمز یکبار مصرف|کد تایید|captcha|security challenge/i).count().catch(() => 0);
      const challenge = (await otpFields.count()) > 0 || (await captchaFrames.count()) > 0 || challengeText > 0;

      if (challenge) {
        return { code: "CHALLENGE_REQUIRED_MANUAL_REVIEW", title, host: finalUrl.hostname, challenge: true, authenticated: false };
      }
      if (finalUrl.protocol === "https:" &&
          ["d.easytrader.ir", "easytrader.ir"].includes(finalUrl.hostname) &&
          (await passwordFields.count()) === 0) {
        return { code: "AUTHENTICATED_READ_ONLY", title, host: finalUrl.hostname, challenge: false, authenticated: true };
      }
      if (finalUrl.hostname === "login.emofid.com" && (await passwordFields.count()) > 0) {
        return { code: "LOGIN_NOT_CONFIRMED", title, host: finalUrl.hostname, challenge: false, authenticated: false };
      }
      return { code: "UNEXPECTED_POST_LOGIN_STATE", title, host: finalUrl.hostname, challenge: false, authenticated: false };
    }`;

    const browserResponse = await env.BROWSER.script(code, {
      library: "playwright",
      timeout: 40000,
      keepAlive: 10000
    });
    let payload = browserResponse;
    if (browserResponse && typeof browserResponse.json === "function") {
      payload = await browserResponse.json();
      sessionId = browserResponse.headers?.get?.("cf-browser-session-id") || null;
    }
    const result = payload?.result ?? payload;
    const ok = payload?.success !== false && result?.authenticated === true &&
      result?.code === "AUTHENTICATED_READ_ONLY";
    outcome = {
      status: ok ? "COMPLETED" : "FAILED",
      code: safeText(result?.code || "BROWSER_RESULT_UNAVAILABLE", 80),
      title: safeText(result?.title || "", 100),
      host: safeText(result?.host || "", 100),
      challenge: result?.challenge === true
    };
  } catch {
    outcome = { status: "FAILED", code: "BROWSER_OR_LOGIN_ERROR", title: null, host: null, challenge: false };
  } finally {
    if (sessionId && env.BROWSER && typeof env.BROWSER.closeSession === "function") {
      try { await env.BROWSER.closeSession(sessionId); } catch {}
    }
  }

  await finishReadonlyRun(env, runKey, {
    ...outcome,
    durationMs: Date.now() - started
  });

  // No balances, holdings, orders, credentials, cookies or page text are read or persisted.
  return {
    status: outcome.status,
    code: outcome.code,
    title: outcome.title,
    host: outcome.host,
    browser_duration_ms: Date.now() - started,
    account_data_read: false
  };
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
        broker_credentials_configured: Boolean(env.MOFID_USERNAME && env.MOFID_PASSWORD),
        database_binding_present: Boolean(env.DB),
        browser_binding_present: Boolean(env.BROWSER)
      });
    }

    // Only the existing market-monitor Worker can call this through a service binding.
    if (request.method === "POST" && url.pathname === "/scheduled-readonly") {
      try {
        return json(await scheduledReadonlyLogin(env));
      } catch {
        return json({ status: "FAILED", code: "READONLY_WORKFLOW_ERROR", account_data_read: false }, 500);
      }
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