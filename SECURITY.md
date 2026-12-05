# Security policy

This repository is public. Do not commit credentials, session cookies, bearer tokens, account identifiers, portfolio exports, screenshots, or broker responses.

## Current workflows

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
- Runs local tests for the Tehran session gate and risk engine.
- Makes a single read-only request to a community-documented public TSETMC market-watch endpoint.
- Logs only provider status, row count, and retrieval time.
- Does not log symbol-level quotes, personal data, account information, or broker responses.
- Does not place, edit, or cancel orders.

Raw market-watch data is held in memory only for the duration of the probe and is not written to artifacts or files.

## Secret handling

Required GitHub Actions secrets for the login check:
- `USERNAME`
- `Password`

Secrets are passed only to the login-probe step as environment variables. Public repository viewers cannot read configured secret values, but every trusted workflow step that receives them can use them. Therefore:
- do not expose secrets to workflows triggered by untrusted pull requests;
- do not merge unreviewed code into the default branch;
- do not add third-party actions or scripts that can access credentials;
- never print environment variables, page text, cookies, tokens, portfolio rows, or order rows to the Actions log.

Actions logs in a public repository are publicly viewable. Keep all user-specific outputs out of them.

## Experimental strategy

The signal module is an unvalidated research baseline. It emits candidate labels only and is not connected to any order route. Do not treat a candidate as investment advice or as proof of positive expectancy. Require data-quality checks, realistic transaction-cost modeling, out-of-sample validation, and paper trading.

## Order execution lock

The risk engine is paper-only. `allow_live_orders` defaults to false. There is no live order adapter in this repository. Do not add a live adapter until:
1. Mofid has confirmed in writing that the intended automation method is permitted for this account and has clarified any required algorithmic-trading approval/tagging.
2. UI login and read-only account-state retrieval are independently verified.
3. Symbol, side, quantity, price, price-step, price-band, and total order value are validated before submission.
4. Duplicate-order protection, daily loss limits, position limits, drawdown limits, and an independent kill switch are implemented and tested.
5. Every submitted order is checked against the broker's actual order list and partial fills are reconciled.
6. The account owner explicitly approves the live-trading stage.

The clock gate is not proof that the exchange is open: broker market state and instrument status must also be confirmed. The time gate intentionally blocks entries during the opening/closing buffer and pre-opening session.

The fact that withdrawals are restricted to the account owner's bank accounts does not prevent unauthorized sales, unsuitable purchases, or losses.
