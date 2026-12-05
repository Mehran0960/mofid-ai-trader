# Security policy

This repository is public. Do not commit credentials, session cookies, bearer tokens, account identifiers, portfolio exports, screenshots, or broker responses.

## Current workflow

The login probe:
- uses credentials only from GitHub Actions Secrets;
- makes at most one login attempt;
- does not place, edit, or cancel orders;
- does not save browser state, cookies, tokens, screenshots, or page HTML;
- never prints credential values or page contents;
- stops when the login flow requires an additional user challenge or lands on an unexpected domain.

## Secret handling

Required repository secrets:
- `USERNAME`
- `Password`

Secrets are passed only to the probe step as environment variables. Do not expose them to workflows triggered by untrusted pull requests. Do not add third-party actions to the workflow without reviewing and pinning them.

## Before enabling any live trading

Live order submission must remain disabled until all of the following are true:
1. Read-only authentication and account-state retrieval are verified.
2. Symbol, side, quantity, price, and total order value are validated independently before submission.
3. Duplicate-order protection, daily loss limits, position limits, and a kill switch are implemented and tested.
4. Broker responses are checked against the actual open-orders list.
5. The account owner explicitly approves the live-trading stage.

The fact that withdrawals are restricted to the account owner's bank accounts does not prevent unauthorized sales, unsuitable purchases, or losses.
