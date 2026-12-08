# Cloudflare Browser Run — Mofid Runtime Status

Last checked: 2026-12-08

## Verified in the connected Cloudflare account

- The existing Cloudflare account connection is working; no new account was created.
- Browser Run custom scripts successfully ran using the Playwright runner.
- The broker's own login page loaded at the exact domain `https://login.emofid.com/Login` (HTTP 200).
- The page exposed the expected username and password controls and a login button. No credentials were entered, no form was submitted, and no account data or cookies were read or stored.
- The account-state Worker remains separate from public GitHub execution and has no Mofid credentials bound to it.
- A separate D1 database named `mofid-dry-run-control` was created with EU jurisdiction. It stores only dry-run intent metadata and sanitized audit events.

## Browser Run budget and operating model

Cloudflare's published Workers Free limits currently include:
- 10 minutes of Browser Run time per UTC day;
- up to 3 concurrent Browser Sessions;
- one new Browser Session every 20 seconds;
- 60-second default browser inactivity timeout (extendable up to 10 minutes);
- Quick Actions rate-limited to one request every 10 seconds.

Browser Run is therefore not suitable for continuously polling the broker or running a browser all day. The system should collect public market data using ordinary Workers and broker-independent feeds, perform strategy/risk analysis without a browser, and invoke Browser Run only for occasional account/UI checks or a single approved UI action. The 10-minute free allowance may be adequate for low-frequency use, but this must be measured from actual authenticated read-only sessions before it is treated as sufficient.

Workers Paid currently includes 10 browser hours per month, with additional browser time billed separately. Do not upgrade until actual consumption is measured and there is a demonstrated need.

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

## Remaining gates

1. Measure browser consumption and session stability using a broker-authorized read-only session.
2. Confirm current account route eligibility and order-ticket behavior without submitting an order.
3. Put Mofid credentials only into a separately controlled Cloudflare Worker secret store, after the account owner sets them there. Never put them into GitHub Actions, repository files, public workflows, or source code.
4. Implement request authentication, strict allowlists, an idempotency ledger, one-shot UI handling, and broker-side reconciliation.
5. Keep real order submission disabled until all checks are passed and the account owner separately authorizes a tiny pilot.

No real order was submitted by this work.
