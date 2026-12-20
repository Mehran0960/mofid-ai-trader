# Security policy

This repository is public. Do not commit credentials, session cookies, bearer tokens, account identifiers, portfolio exports, screenshots, or broker responses.

## Current workflows

### Tehran session monitor
- Starts one disposable Chrome session during the configured Tehran trading window.
- Makes at most one login attempt and does not bypass OTP or security challenges.
- Checks only the EasyTrader main menu and broker clock after login.
- Does not read balances, positions, personal account identifiers, or orders.
- Reads only the public market-data monitor health endpoint every minute; the Cloudflare Cron owns snapshot collection.
- Logs coarse status only; no quotes, account data, page text, screenshots, cookies, or tokens.
- Closes the browser context at the end of the session window.

### Private account snapshot
- Performs one normal UI login with the configured broker credentials.
- Captures the Bearer token only in memory and requests only the read-only account-money endpoint plus the private relay.
- Requests a GitHub Actions OIDC token with a dedicated audience; no long-lived Cloudflare API key or extra shared secret is stored in the repository.
- The private Cloudflare Worker verifies the GitHub issuer, RS256 signature, audience, repository, main ref, exact workflow reference, event type, expiry and one-time JTI.
- The Worker accepts allowlisted numeric balance fields, a whitelist of order fields and a small set of non-sensitive UI navigation hints. It writes to a separate private D1 database and exposes no public read endpoint.
- The snapshot is deleted immediately after it is read through the Cloudflare account connector. The one-time OIDC JTI remains only for its short replay-protection window.
- Public Actions logs contain only the snapshot identifier, field count and success/failure status; no monetary value, token or account page content.
- This workflow is read-only and cannot place, edit or cancel an order.

### Cloudflare market monitor
- Stores public market-watch snapshots and coarse monitor status in a dedicated D1 database.
- Rejects data unless the event date matches the current Tehran date and the latest event is within the configured freshness window.
- Has no broker authentication and no order-submission route.
- The public health/latest/history endpoints expose public market data only.

### UI login check
- Uses credentials only from GitHub Actions Secrets.
- Makes at most one login attempt.
- Uses the EasyTrader browser interface only; it does not call broker API endpoints.
- Does not place, edit, or cancel orders.
- Does not save browser state, cookies, tokens, screenshots, or page HTML.
- Never prints credential values, account data, or page contents.
- Stops when the login flow requires an additional user challenge or unexpected page.

The browser context is temporary and is closed at the end of each run.

### Safety engine and market-data probe
- Runs local tests for the Tehran session gate, risk engine and tick-history aggregation.
- Makes a single read-only request to a community-documented public TSETMC market-watch endpoint.
- Logs only provider status, row count, and retrieval time.
- Does not log symbol-level quotes, personal data, account information, or broker responses.
- Does not place, edit, or cancel orders.

Raw market-watch data is held in memory only for the duration of the probe and is not written to artifacts or files.

## Secret handling

Required GitHub Environment secrets for Mofid account workflows:
- Environment: `mofid-readonly`
- `MOFID_USERNAME`
- `MOFID_PASSWORD`

The read-only account snapshot and session supervisor jobs must reference `environment: mofid-readonly`, run only from `main` via `workflow_dispatch`, and verify that the actor is the repository owner before reading secrets. Do not retain duplicate broker credentials as repository-wide secrets after the Environment secrets are configured.

The future live-order workflow must use a separate `mofid-live` Environment with its own owner approval gate and separately scoped `MOFID_USERNAME` / `MOFID_PASSWORD` secrets. It must not reuse the read-only Environment as an implicit live-order authorization.

GitHub Environment secrets are available only to jobs referencing that Environment, and only after its configured protection rules pass. Public repository viewers cannot read secret values, but trusted workflow code that receives them can use them. Therefore:
- do not expose secrets to workflows triggered by untrusted pull requests, forks, pushes or comments;
- do not merge unreviewed code into the default branch;
- do not add untrusted or unpinned third-party actions/scripts to credential-bearing jobs;
- never print environment variables, page text, cookies, tokens, portfolio rows, order rows or balances to the Actions log.

Actions logs in a public repository are publicly viewable. Keep all user-specific outputs out of them.

## Experimental strategy

The signal module is an experimental research baseline; its transaction costs and risk limits are applied before a candidate may enter Paper Trading. It emits candidate labels only and is not connected to any order route. Do not treat a candidate as investment advice or as proof of positive expectancy. Require data-quality checks, realistic transaction-cost modeling, out-of-sample validation, and paper trading.

## Order execution lock

The risk engine is paper-only. `allow_live_orders` defaults to false. There is no live order adapter in this repository. Do not add a live adapter until:
1. Read-only account-state and order-list retrieval are independently verified.
2. Buying power, open positions, pending orders, partial fills, and available cash are reconciled safely.
3. Symbol, side, quantity, price tick, price band, minimum/maximum quantity, and total order value are validated before submission.
4. Duplicate-order protection, daily loss limits, position limits, drawdown limits, and an independent kill switch are implemented and tested.
5. Every submitted order is checked against the broker's actual order list and partial fills are reconciled.
6. The account owner explicitly approves the live-trading stage.

The clock gate is not proof that the exchange is open: broker market state and instrument status must also be confirmed. The time gate intentionally blocks entries during the opening/closing buffer and pre-opening session.

The fact that withdrawals are restricted to the account owner's bank accounts does not prevent unauthorized sales, unsuitable purchases, or losses.
