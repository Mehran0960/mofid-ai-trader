# Cloudflare Browser Run — Mofid Runtime Status

Last checked: 2026-12-08

## Verified in the connected Cloudflare account

- The existing Cloudflare account connection is working; no new account was created.
- Browser Run custom scripts successfully ran using the Playwright runner.
- The broker's own login page loaded at the exact domain `https://login.emofid.com/Login` (HTTP 200).
- Playwright identified the username and password controls and the login button. No credentials were entered, no form was submitted, and no account data or cookies were read or stored.
- The account-state Worker remains separate from public GitHub execution and has no Mofid credentials bound to it.
- A separate D1 database named `mofid-dry-run-control` was created with EU jurisdiction. It stores only dry-run intent metadata and sanitized audit events.
- A separate Worker named `mofid-dry-run-gateway` was deployed. It is bound to the dry-run D1 database and a Browser Run binding.
- The new Worker has no secrets configured. Its `workers.dev` subdomain and preview URLs are both disabled; no public route was added.
- The new Worker exposes only `GET /health`, authenticated `POST /intents`, and authenticated `GET /intents` handlers in its code. It has no Mofid login, account-read, order-submit, buy, sell, amend, or cancel capability.
- The new Worker's API-side command token is intentionally not configured yet. Authenticated intent endpoints fail closed until a 32-character-or-longer token is set as a Cloudflare Worker Secret and a private invocation path is established.
- The dry-run database currently contains zero intent rows and zero event rows.

## Browser Run budget and operating model

Cloudflare's published Workers Free limits currently include:
- 10 minutes of Browser Run time per UTC day;
- up to 3 concurrent Browser Sessions;
- one new browser instance every 20 seconds;
- 60-second default inactivity timeout, extendable with `keep_alive` up to 20 minutes;
- Quick Actions rate-limited to one request every 10 seconds.

Browser Run is therefore not suitable for continuously polling the broker or running a browser all day. The system should collect public market data using ordinary Workers and broker-independent feeds, perform strategy/risk analysis without a browser, and invoke Browser Run only for occasional account/UI checks or a single approved UI action. The 10-minute free allowance may be adequate for low-frequency use, but this must be measured from actual authenticated read-only sessions before it is treated as sufficient.

Workers Paid includes 10 browser hours per month, then additional browser time is billed at $0.09 per hour. Do not upgrade until actual consumption is measured and there is a demonstrated need.

Official references:
- https://developers.cloudflare.com/browser-run/limits/
- https://developers.cloudflare.com/browser-run/pricing/
- https://developers.cloudflare.com/browser-run/quick-actions/

## Dry-run persistence

The D1 schema is intentionally fail-closed:
- `dry_run_intents` accepts only `SIMULATED` or `BLOCKED` decisions.
- The mode is constrained to `DRY_RUN`.
- `live_execution_allowed` is constrained to `0`; an attempt to store `1` is rejected by SQLite.
- A unique `idempotency_key` prevents duplicate intents.
- Prices and quantities must be positive.
- `dry_run_events` stores only sanitized JSON details and a small set of non-sensitive event types.
- Credentials, account numbers, raw broker payloads, and browser cookies must never be written to this database.

The schema is versioned in `migrations/20261208_mofid_dry_run_control.sql`.

## Dedicated Worker behavior

`mofid-dry-run-gateway`:
- Uses the isolated `mofid-dry-run-control` D1 database.
- Has a Browser Run binding available for a future, separately reviewed read-only workflow.
- Requires a dedicated `COMMAND_TOKEN` Worker Secret for all intent reads/writes; until then those routes return a configuration error.
- Accepts only strictly validated dry-run intents, with freshness and expiry checks.
- Uses a unique idempotency key and records one event only for a newly inserted intent.
- Hardcodes `mode='DRY_RUN'` and `live_execution_allowed=0`; the database schema independently enforces the same rule.
- Has no broker credentials or broker order adapter.
- Is not reachable through workers.dev or preview URLs.

## User action required — none yet

Do not send credentials or tokens in chat. No account or plan change is needed at this stage.

When the separate read-only broker-login stage is ready, the account owner will need to add the broker username and password directly through Cloudflare's Worker Secrets UI. A separate command token and private invocation method will be configured independently. These steps must not involve GitHub Actions, repository files, public workflows, or source-code literals.

## Private read-only session trigger

- The private `mofid-dry-run-gateway` Worker now uses the Browser Run `BROWSER.script()` binding for a single read-only login check. It uses the official `https://login.emofid.com/Login` origin and the selectors verified from the live login page.
- The Worker has no public `workers.dev` or preview endpoint. It stores only non-sensitive session outcome metadata in `readonly_session_runs`; it does not read or store account balances, holdings, order data, cookies, or page text.
- The existing `mofid-market-monitor` Cron Worker has an internal Service binding to the private Worker. It triggers one read-only attempt during 12:05–12:20 Asia/Tehran on trading days, with a unique per-day key in D1. No extra Cron schedule was added.
- A manual trigger on the market-monitor Worker is protected by a 256-bit random Cloudflare Secret named `INTERNAL_TRIGGER_TOKEN`. Its value is not in GitHub, Worker source, or this document.
- The private Worker has not been given `MOFID_USERNAME` or `MOFID_PASSWORD` yet. If those Secrets are absent, it does not launch a browser.
- The first login attempt never reads account data. It reports only whether the login form was submitted, whether the page moved to an allowed Mofid hostname, and whether OTP/CAPTCHA/manual challenge intervention is needed. It never bypasses challenges.
- No broker order or account-data endpoint is present in this workflow.

## Remaining gates

1. Measure Browser Run consumption and session stability using a broker-authorized read-only session.
2. Confirm current account route eligibility and order-ticket behavior without submitting an order.
3. Establish private triggering and audit controls; keep all Secrets outside GitHub.
4. Only then add a separately reviewed read-only login routine. Do not store raw account payloads, cookies, or credential values in D1 or logs.
5. Keep real order submission disabled until all checks pass and a separate explicit authorization for a tiny pilot is obtained.

No real order was submitted by this work.
