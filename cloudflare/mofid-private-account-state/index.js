const ISSUER = "https://token.actions.githubusercontent.com";
const AUDIENCE = "mofid-account-snapshot";
const EXPECTED_REPOSITORY = "Mehran0960/mofid-ai-trader";
const EXPECTED_REF = "refs/heads/main";
const EXPECTED_WORKFLOW = "Mehran0960/mofid-ai-trader/.github/workflows/mofid-account-snapshot.yml@refs/heads/main";
const MAX_BODY_BYTES = 65_536;
const MAX_TOKEN_AGE_SECONDS = 600;
const encoder = new TextEncoder();
let jwksCache = null;
let jwksFetchedAt = 0;

function json(data, status=200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": "no-store",
      "x-content-type-options": "nosniff"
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
  return payload;
}

async function verifyGitHubOidc(token) {
  if (typeof token !== "string" || token.length > 12_000) throw new Error("OIDC_TOKEN_INVALID");
  const parts = token.split(".");
  if (parts.length !== 3) throw new Error("OIDC_TOKEN_INVALID");
  const header = JSON.parse(new TextDecoder().decode(decodeBase64Url(parts[0])));
  const claims = JSON.parse(new TextDecoder().decode(decodeBase64Url(parts[1])));
  if (header.alg !== "RS256" || typeof header.kid !== "string") throw new Error("OIDC_ALGORITHM_REJECTED");
  const jwks = await getJwks();
  const jwk = jwks.keys.find(key => key.kid === header.kid && key.kty === "RSA" && key.use === "sig");
  if (!jwk) throw new Error("OIDC_SIGNING_KEY_NOT_FOUND");
  const publicKey = await crypto.subtle.importKey(
    "jwk", jwk,
    {name:"RSASSA-PKCS1-v1_5",hash:"SHA-256"},
    false,["verify"]
  );
  const validSignature = await crypto.subtle.verify(
    {name:"RSASSA-PKCS1-v1_5"},
    publicKey,
    decodeBase64Url(parts[2]),
    encoder.encode(parts[0]+"."+parts[1])
  );
  if (!validSignature) throw new Error("OIDC_SIGNATURE_INVALID");

  const now = Math.floor(Date.now()/1000);
  const audience = claims.aud;
  const audiences = Array.isArray(audience) ? audience : [audience];
  if (claims.iss !== ISSUER) throw new Error("OIDC_ISSUER_REJECTED");
  if (!audiences.includes(AUDIENCE)) throw new Error("OIDC_AUDIENCE_REJECTED");
  if (claims.repository !== EXPECTED_REPOSITORY) throw new Error("OIDC_REPOSITORY_REJECTED");
  if (claims.ref !== EXPECTED_REF) throw new Error("OIDC_REF_REJECTED");
  if (claims.workflow_ref !== EXPECTED_WORKFLOW) throw new Error("OIDC_WORKFLOW_REJECTED");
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

function safeNumber(object,key) {
  if (!Object.prototype.hasOwnProperty.call(object,key)) return null;
  const value = Number(object[key]);
  return Number.isFinite(value) && value >= 0 ? value : null;
}

function safeString(value, maximum=100) {
  if (typeof value !== "string" && typeof value !== "number") return null;
  const text = String(value).trim();
  return text ? text.slice(0,maximum) : null;
}

function safeOrder(row) {
  const parent = row && typeof row === "object" ? row : {};
  const item = parent.order && typeof parent.order === "object" ? parent.order : parent;
  const safe = {};
  const stringFields = {
    order_id: ["orderId","id","orderNumber","orderNo","draft_id","draftId"],
    symbol: ["symbolName","symbol","title"],
    isin: ["symbolIsin","isin","symbol_isin"],
    side: ["side","sideTitle","orderSide"],
    status: ["status","orderStatus","state","statusTitle","draftState","draft_state"],
    created_at: ["createDateTime","createdAt","orderDate","date","sent_datetime","sentDatetime"]
  };
  for (const [target, names] of Object.entries(stringFields)) {
    for (const name of names) {
      const value = safeString(item[name] ?? parent[name], target === "symbol" ? 80 : 100);
      if (value !== null) { safe[target] = value; break; }
    }
  }
  const numericFields = {
    quantity: ["quantity","orderQuantity","volume"],
    price: ["price","orderPrice"],
    filled_quantity: ["filledQuantity","executedQuantity","tradeQuantity","volume_done","volumeDone"],
    remaining_quantity: ["remainingQuantity","remainQuantity"]
  };
  for (const [target, names] of Object.entries(numericFields)) {
    for (const name of names) {
      const value = Number(item[name] ?? parent[name]);
      if (Number.isFinite(value) && value >= 0) { safe[target] = value; break; }
    }
  }
  return safe;
}

function safePortfolioSnapshot(input) {
  if (!input || typeof input !== "object" || Array.isArray(input)) return null;
  const tables = [];
  for (const rawTable of (Array.isArray(input.tables) ? input.tables : []).slice(0,8)) {
    const table = rawTable && typeof rawTable === "object" ? rawTable : {};
    const headers = (Array.isArray(table.headers) ? table.headers : [])
      .slice(0,30).map(value => safeString(value,80) || "");
    const rows = (Array.isArray(table.rows) ? table.rows : []).slice(0,60).map(row =>
      (Array.isArray(row) ? row : []).slice(0,30).map(value => safeString(value,160) || "")
    );
    if (headers.length || rows.length) {
      tables.push({
        selector: safeString(table.selector,120),
        headers,
        rows,
        row_count: Number.isFinite(Number(table.row_count)) ? Math.max(0,Math.min(10000,Number(table.row_count))) : rows.length
      });
    }
  }
  return {
    available: input.available === true,
    route: safeString(input.route,160),
    title: safeString(input.title,120),
    tables,
    table_count: tables.length,
    row_count: tables.reduce((sum,table) => sum + table.row_count,0),
    captured_at: safeString(input.captured_at,40)
  };
}

function sanitiseAccount(payload) {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    throw new Error("ACCOUNT_PAYLOAD_INVALID");
  }
  const account = {};
  for (const key of ["t0","buyPowerT0","buyPowerT1","buyPowerT2","t1","t2","block","blockT2","withdrawBlockT2","marginBlock","credit","avandCredit","walletWithdrawBalanceT0","warrantValueCredit","hamiBalance"]) {
    const value = safeNumber(payload,key);
    if (value !== null) account[key] = value;
  }
  if (!("t0" in account) && !("buyPowerT0" in account) && !("buyPowerT1" in account)) {
    throw new Error("ACCOUNT_BALANCE_FIELDS_MISSING");
  }
  account.currency = "IRR";
  account.source = "read-only EasyTrader account snapshot";
  if (payload.orders_available === true) {
    const orders = Array.isArray(payload.orders) ? payload.orders : [];
    account.orders_available = true;
    account.orders_count = orders.length;
    account.orders = orders.slice(0,100).map(safeOrder);
  }
  if (payload.offline_orders_available === true) {
    const offlineOrders = Array.isArray(payload.offline_orders) ? payload.offline_orders : [];
    account.offline_orders_available = true;
    account.offline_orders_count = offlineOrders.length;
    account.offline_orders = offlineOrders.slice(0,100).map(safeOrder);
  }
  if (payload.conditional_order_page_summary && typeof payload.conditional_order_page_summary === "object") {
    const summary = payload.conditional_order_page_summary;
    const knownPaths = new Set([
      "/menu/conditional",
      "/main-menu(sidebar-menu/conditional)"
    ]);
    const path = String(summary.path || "");
    account.conditional_order_page = {
      status: safeString(summary.status,60) || "UNKNOWN",
      path: knownPaths.has(path) ? path : "OTHER",
      control_count: safeNumber(summary.control_count) ?? 0,
      link_count: safeNumber(summary.link_count) ?? 0,
      order_item_count: safeNumber(summary.order_item_count) ?? 0
    };
  }
  if (Array.isArray(payload.ui_navigation)) {
    const hints = payload.ui_navigation.slice(0,60).map(item => {
      const row = item && typeof item === "object" ? item : {};
      return {
        tag: safeString(row.tag,12),
        role: safeString(row.role,24),
        data_cy: safeString(row.data_cy,80),
        label: safeString(row.label,60),
        href_path: safeString(row.href_path,120)
      };
    }).filter(row => row.data_cy || row.label || row.href_path);
    account.ui_navigation_hints = hints;
    account.ui_navigation_hints_count = hints.length;
  }
  if (Array.isArray(payload.network_paths)) {
    const paths = payload.network_paths.slice(0,80)
      .map(value => safeString(value,160))
      .filter(value => value && value.startsWith("/") && !value.includes("?") && !value.includes("#"));
    account.network_path_hints = [...new Set(paths)];
    account.network_path_hints_count = account.network_path_hints.length;
  }
  if (payload.portfolio_structure && typeof payload.portfolio_structure === "object") {
    const raw = payload.portfolio_structure;
    const tables = (Array.isArray(raw.tables) ? raw.tables : []).slice(0,8).map(table => ({
      selector: safeString(table.selector,40),
      data_cy: safeString(table.data_cy,80),
      class_name: safeString(table.class_name,120),
      headers: (Array.isArray(table.headers) ? table.headers : []).slice(0,20).map(value => safeString(value,80) || ""),
      rows: (Array.isArray(table.rows) ? table.rows : []).slice(0,25).map(row =>
        (Array.isArray(row) ? row : []).slice(0,20).map(value => safeString(value,80) || "")
      ),
      row_count: Number.isFinite(Number(table.row_count)) ? Math.max(0,Math.min(10000,Number(table.row_count))) : 0
    }));
    account.portfolio_structure = {
      available: raw.available === true,
      route: safeString(raw.route,120),
      title: safeString(raw.title,100),
      tab_class: safeString(raw.tab_class,120),
      tables
    };
  }
  const portfolio = safePortfolioSnapshot(payload.portfolio_ui);
  if (portfolio) account.portfolio_ui = portfolio;
  return account;
}

export default {
  async fetch(request, env) {
    if (request.method === "GET" && new URL(request.url).pathname === "/health") {
      return json({service:"mofid-private-account-state",ingest_only:true,public_read_enabled:false});
    }
    if (request.method !== "POST" || new URL(request.url).pathname !== "/ingest") {
      return json({error:"NOT_FOUND"},404);
    }
    const auth = request.headers.get("authorization") || "";
    const match = auth.match(/^Bearer ([A-Za-z0-9._-]+)$/);
    if (!match) return json({error:"UNAUTHORIZED"},401);

    let tokenClaims;
    try {
      tokenClaims = await verifyGitHubOidc(match[1]);
    } catch (error) {
      return json({error:"OIDC_REJECTED",code:String(error?.message || "verification_failed")},401);
    }

    const declaredLength = Number(request.headers.get("content-length") || 0);
    if (declaredLength > MAX_BODY_BYTES) return json({error:"BODY_TOO_LARGE"},413);
    let incoming;
    try {
      const raw = await request.text();
      if (new TextEncoder().encode(raw).length > MAX_BODY_BYTES) return json({error:"BODY_TOO_LARGE"},413);
      incoming = JSON.parse(raw);
    } catch {
      return json({error:"INVALID_JSON"},400);
    }
    if (!incoming || incoming.schema_version !== 1) return json({error:"SCHEMA_VERSION_REJECTED"},400);

    let account;
    try {
      account = sanitiseAccount(incoming.account);
    } catch (error) {
      return json({error:String(error?.message || "ACCOUNT_DATA_REJECTED")},400);
    }

    const now = Date.now();
    const snapshotId = crypto.randomUUID();
    const tehranTime = String(incoming.tehran_time || "").slice(0,40);
    const insertJti = await env.DB.prepare(
      "INSERT OR IGNORE INTO used_github_oidc_jti (jti,expires_at_ms) VALUES (?,?)"
    ).bind(tokenClaims.jti,(tokenClaims.issuedAt+MAX_TOKEN_AGE_SECONDS)*1000).run();
    if (Number(insertJti?.meta?.changes || 0) !== 1) return json({error:"OIDC_TOKEN_REPLAYED"},409);

    await env.DB.batch([
      env.DB.prepare("DELETE FROM account_snapshots WHERE captured_at_ms < ?").bind(now-24*60*60*1000),
      env.DB.prepare("DELETE FROM used_github_oidc_jti WHERE expires_at_ms < ?").bind(now),
      env.DB.prepare(
        "INSERT INTO account_snapshots (snapshot_id,captured_at_ms,tehran_time,source,account_json,consumed) VALUES (?,?,?,?,?,0)"
      ).bind(snapshotId,now,tehranTime,"github_actions_oidc",JSON.stringify(account))
    ]);

    return json({
      accepted:true,
      snapshot_id:snapshotId,
      stored_fields:Object.keys(account).length,
      account_values_returned:false,
      live_orders_enabled:false
    });
  }
};