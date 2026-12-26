# Public-repository execution boundary

Status: OWNER-AUTHORIZED, CONTROLLED EXECUTION DESIGN — LIVE TRADING STILL LOCKED UNTIL RELEASE CHECKS PASS

The repository remains public by explicit owner choice. A public repository is allowed to host trusted GitHub Actions workflows that access broker credentials through GitHub Actions **environment secrets**, but this permission is narrow and must never be interpreted as permission to expose credentials or order controls to arbitrary public workflows.

## Owner-authorized exception

The repository owner explicitly authorizes a controlled Mofid account-access and order-execution path from this public repository, subject to all controls below. This replaces the previous blanket prohibition on using public-repository Actions for authenticated Mofid operations.

Allowed in principle:
- A read-only account-preflight workflow, manually dispatched from the protected `main` branch.
- A separate, one-shot live-order workflow, manually dispatched from the protected `main` branch and gated by a protected GitHub Environment.
- Broker credentials supplied to only the exact trusted job that needs them, using environment-scoped secrets.
- A private Cloudflare relay/database for minimized account snapshots and sanitized execution audit records, authenticated with GitHub OIDC and strict repository/workflow/ref/event/audience/expiry/JTI checks.
- Broker order submission through the tested visible EasyTrader UI adapter; do not use undocumented private HTTP order-write endpoints as a production API.

Credential boundary: Never add Mofid username, password, OTP seeds, session cookies or API keys to Git, issues, pull requests, public artifacts or logs. Untrusted public workflows must not receive broker secrets. Public workflows must not perform broker order submission or cancellation.

Not allowed:
- Committing usernames, passwords, OTP seeds, cookies, bearer tokens, API keys, account identifiers, raw account snapshots or order payloads into Git, issues, pull requests, public artifacts or logs.
- Making broker credentials available to `push`, `pull_request`, `pull_request_target`, fork, issue-comment, discussion, release, tag, or scheduled workflows.
- Letting a public unauthenticated Worker endpoint accept broker login details or order commands.
- Allowing a general-purpose public command queue or scheduled poller to turn public artifacts into broker actions.
- Passing broker secrets to third-party Actions, unpinned actions, untrusted scripts, or dependencies that have not been reviewed.

## Required GitHub configuration

Create two GitHub Environments in repository Settings → Environments:

1. `mofid-readonly` — for read-only account preflight only.
2. `mofid-live` — for the one-shot order execution job only.

For both environments:
- Restrict deployment branches to `main` only.
- Store `MOFID_USERNAME` and `MOFID_PASSWORD` as environment secrets, not repository-wide secrets.
- Do not expose these secrets to any job that does not need broker login.

For `mofid-live`:
- Require a deployment reviewer (the repository owner).
- Keep self-review enabled only as needed for the single-owner workflow; the owner must explicitly approve each live deployment.
- Keep secrets unavailable until the environment protection rule has been approved.
- Require the workflow to verify `github.event_name == 'workflow_dispatch'`, `github.ref == 'refs/heads/main'`, the expected workflow identity, and the authorized actor before any broker login or write.
- Use job-level `environment: mofid-live`. A workflow_dispatch trigger alone is not a substitute for an environment approval.
- Keep workflow permissions least-privilege. Use `id-token: write` only for the job that needs OIDC; do not grant broad repository write access to the broker execution job.

GitHub environment secrets are available only to jobs that reference that environment, and only after its protection rules pass. The environment/reviewer rules are therefore part of the execution boundary, not optional documentation.

## Credential and data handling

- Keep credentials in GitHub Environment Secrets and pass them to the smallest possible step as environment variables.
- Never print environment variables, browser page contents, cookies, bearer tokens, portfolio rows, order rows, order IDs, balances or raw broker responses to Actions logs.
- Never upload account snapshots, screenshots, browser state, cookies, raw API responses or order payloads as public artifacts.
- Send only an allowlisted, minimized projection to a private Cloudflare D1 database. Keep it private and delete transient snapshots after retrieval.
- Use GitHub OIDC for Cloudflare authentication wherever supported instead of a long-lived Cloudflare API token.
- Pin third-party Actions to reviewed commit SHAs; pin Python packages and avoid downloading executable scripts at runtime from mutable URLs.
- A trusted workflow must use only reviewed code from `main`; no untrusted pull request code may be checked out or executed in a job that can access broker secrets.

## Order execution boundary

The owner-authorized exception permits us to build a live execution path in this public repository, but it does not switch live trading on automatically.

Before a live order workflow is enabled:
1. Confirm a fresh authenticated account snapshot and broker session.
2. Reconcile available cash, sellable holdings, open online orders and active offline drafts.
3. Confirm exact symbol-to-ISIN mapping, instrument status, supported order channel, current price band, tick size, lot/minimum/maximum quantity, minimum notional and commission.
4. Use limit orders only and respect all current broker, exchange and regulator restrictions.
5. Apply risk limits, position/exposure caps, daily loss and drawdown stops, order-count limits, liquidity reserve and an independent kill switch.
6. Implement durable idempotency and one-click submission. After a timeout or ambiguous result, reconcile with the broker before any further action; never blindly retry.
7. Verify the resulting broker order from the broker-visible order list, including rejected, open, partial, filled, cancelled and unknown states.
8. For offline orders, independently verify the ordinary-fund offline route, cancellation, partial-fill handling and pre-open revalidation. A decision to cancel is not a broker cancellation.
9. Keep live execution disabled until these checks pass and the owner approves the protected `mofid-live` deployment.

The existing read-only account snapshot and public market-data workers do not themselves authorize or submit orders. A green test, visible prepared form or successful login is not proof that a live order was accepted.

## D1 intent and audit data

Research intents may remain non-executable. Any live execution command must be a short-lived, authenticated, uniquely identified instruction handled by the protected live job; do not promote an arbitrary public artifact or database row into a broker order.

Allowed research statuses: `CREATED`, `VALIDATED`, `REJECTED`, `EXPIRED`, `SIMULATED`.

Sanitized audit events may record intent ID, workflow/run ID, timestamps, decision codes and broker outcome category. Keep account identity, broker order IDs and any account-specific detail in private storage only.

## Operational rule

The repository owner has explicitly approved the controlled public-repository Actions exception described above. Implement it narrowly, keep all untrusted workflows unable to access broker credentials, and fail closed whenever an identity, account state, quote, order state, route, risk control or reconciliation result is uncertain.

No credential or public command endpoint may be exposed merely to make execution easier.
