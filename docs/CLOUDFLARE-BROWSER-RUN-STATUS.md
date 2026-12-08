# Cloudflare Browser Run — Mofid Runtime Status

Last checked: 2026-12-08

## Verified in the connected Cloudflare account

- The existing Cloudflare account connection is working; no new account was created.
- Browser Run custom scripts were tested successfully via the Cloudflare Browser Run API and the official Playwright runner.
- The broker's login page is available at the exact origin https://login.emofid.com/Login (HTTP 200). The expected username/password fields and submit button were identified. No credentials were entered during that page-inspection test.
- A separate D1 database named mofid-dry-run-control was created with EU jurisdiction.
- The database contains two dry-run tables and a third non-sensitive readonly_session_runs audit table. It stores only login attempt status, time, final host/title, duration, and challenge flag. It never stores credentials, account balances, holdings, orders, cookies, or page text.
- A private Worker named mofid-dry-run-gateway is deployed with a D1 binding and Browser Run binding. Its workers.dev subdomain and preview URLs are disabled.
- The existing mofid-market-monitor Cron Worker has an internal Service Binding to mofid-dry-run-gateway. The trigger is not exposed as a public route and no extra Cron schedule was added.
- The current mofid-market-monitor schedule is unchanged: * 5-9 * * SAT,SUN,MON,TUE,WED. Its code invokes one read-only login attempt only during 12:05–12:20 Asia/Tehran; the target Worker enforces a unique per-Tehran-day key.
- The private Worker now has Worker Secrets named MOFID_USERNAME and MOFID_PASSWORD. Only their presence was verified; secret values were not read or exposed. The private audit table still contains zero login attempts, so successful authentication remains unverified.
- No Mofid credentials are connected to GitHub Actions, GitHub Secrets, the public repository, or public execution.
- The public local-market feed currently returns upstream timeout/530 and stale-data results. It must not be used to produce actionable TSE orders until a trustworthy local feed is restored.

## Browser Run operating model

The private Worker uses the Cloudflare Browser Run binding's BROWSER.script() method for multi-step Playwright automation. This is documented by Cloudflare and does not require Replit or a separate browser VM.

Cloudflare Workers Free currently has a 10-minute Browser Run allowance per UTC day. The design therefore keeps all strategy calculations and public-market data collection outside the browser. The browser is invoked only for one scheduled read-only account login check. Actual authenticated consumption must be measured after the owner configures the credentials.

Official references:
- https://developers.cloudflare.com/browser-run/script/
- https://developers.cloudflare.com/browser-run/reference/browser-binding-api/
- https://developers.cloudflare.com/browser-run/limits/
- https://developers.cloudflare.com/browser-run/pricing/

## Dedicated Worker behavior

mofid-dry-run-gateway:

- Has no public workers.dev or preview endpoint.
- Uses the isolated EU D1 database mofid-dry-run-control.
- Uses the Browser Run binding only for the scheduled read-only login check.
- Its POST /scheduled-readonly handler is called only via the internal Service Binding from mofid-market-monitor.
- Requires the MOFID_USERNAME and MOFID_PASSWORD Cloudflare Worker Secrets; both secret bindings are currently present on the private Worker.
- On a scheduled attempt, it navigates only to the official https://login.emofid.com/Login origin, verifies the expected login fields, submits the credentials from private Worker Secrets, and checks whether the browser moves to an allowed Mofid application hostname.
- It detects OTP/CAPTCHA/manual challenges and stops. It does not attempt to bypass them.
- It does not read account balances, holdings, order lists, or any broker trading data.
- It does not contain a broker order adapter or a live order submission route.
- Its /intents endpoints are dry-run only and separately require COMMAND_TOKEN; this token is not needed for the scheduled read-only login check.

## Current credential status

The read-only login routine is deployed and both required secret bindings are present. No successful login attempt is recorded yet; the next scheduled attempt is limited to the configured Tehran session window.

No further credential entry is required at this stage. Keep both values stored only as Cloudflare Worker Secrets; do not copy them into GitHub, repository files, logs or chat.

The secret values were not retrieved during verification. The login result must still be confirmed from the private readonly_session_runs audit table after the next eligible attempt.

With both secret bindings present, the existing scheduled Worker will attempt one read-only login in the next 12:05–12:20 Asia/Tehran window on a scheduled trading day, subject to its daily idempotency guard.

## Remaining gates

1. Confirm a successful authenticated read-only login and measure actual Browser Run consumption.
2. Add a separate, reviewed reader for buying power, holdings, and the broker-visible order list. Do not retain raw account payloads or cookies.
3. Restore a trustworthy Tehran market-data source; the existing TSETMC feed is currently failing and cannot drive trades.
4. Backtest strategies with local historical data, realistic fees/slippage, walk-forward tests, and paper trading.
5. Confirm current account route eligibility and order-ticket behavior without submitting an order.
6. Keep real order submission disabled until all checks pass and a separate explicit authorization for a tiny pilot is obtained.

No real order was submitted by this work.
