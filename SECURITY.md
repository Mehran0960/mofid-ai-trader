# Security policy

This repository is public. Do not commit credentials, session cookies, bearer tokens, account identifiers, portfolio exports, screenshots, or broker responses.

## Current workflow

The UI login check:
- uses credentials only from GitHub Actions Secrets;
- makes at most one login attempt;
- uses the EasyTrader browser interface only; it does not call broker API endpoints;
- does not place, edit, or cancel orders;
- does not save browser state, cookies, tokens, screenshots, or page HTML;
- never prints credential values, account data, or page contents;
- stops when the login flow requires an additional user challenge or unexpected page.

The browser context is temporary and is closed at the end of each run.

## Secret handling

Required repository secrets:
- `USERNAME`
- `Password`

Secrets are passed only to the login-probe step as environment variables. Public repository viewers cannot read the configured secret values, but every trusted workflow step that receives them can use them. Therefore:
- do not expose secrets to workflows triggered by untrusted pull requests;
- do not merge unreviewed code into the default branch;
- do not add third-party actions or scripts that can access credentials;
- never print environment variables, page text, cookies, tokens, portfolio rows, or order rows to the Actions log.

Actions logs in a public repository are publicly viewable. Keep all user-specific outputs out of them.

## Before enabling live trading

Live order submission must remain disabled until all of the following are true:
1. UI login and read-only account-state retrieval are independently verified.
2. Symbol, side, quantity, price, and total order value are validated before submission.
3. Duplicate-order protection, daily loss limits, position limits, and a kill switch are implemented and tested.
4. Every submitted order is checked against the broker's actual order list.
5. The account owner explicitly approves the live-trading stage.

The fact that withdrawals are restricted to the account owner's bank accounts does not prevent unauthorized sales, unsuitable purchases, or losses.
