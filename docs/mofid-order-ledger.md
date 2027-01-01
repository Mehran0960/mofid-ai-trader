# Mofid unified order ledger

## Purpose and current capability

This is a dedicated persistence and control-plane service for a future automatic Mofid order-entry system. It is separate from the Mofid market-data Workers and from the Dayan and Filo projects.

The Worker is deployed as `mofid-order-ledger` and uses a SQLite-backed Durable Object. Cloudflare's D1 database quota was already at the account limit, so no existing D1 database was repurposed or deleted.

**This service does not place, cancel, amend, or query broker orders.** It has no broker credentials or broker transport. The common Python pre-trade engine remains side-effect-free, and its passing result is only `PREPARED_NOT_SUBMITTED`. The control record starts with `live_submission_enabled=0` and `global_kill_switch_active=1`; there is no API route to change those values.

## Components

- `mofid/unified_order_engine.py`: common online/offline validation gateway. It requires fresh timestamped evidence, instrument identity, channel support, price/lot constraints, cash or holdings, risk approval, duplicate checks and kill switch.
- `mofid/order_ledger_rules.mjs`: shared order-state model, intent validation and filter-profile validation.
- `mofid/order_ledger_client.py`: Python control-plane client.\n- `mofid/order_ledger_bridge.py`: the safe one-way bridge from a passing `ExecutionPlan` and typed `ExecutionEvidence` to a stored ledger intent. It sends a digest of the evidence, not the cash/holding details themselves. In GitHub Actions it requests a short-lived OIDC token at runtime; it stores no permanent API token.
- `cloudflare/mofid-order-ledger/index.mjs`: authenticated Worker API and one SQLite-backed Durable Object. It serializes reservations and state changes for one Mofid account.
- `tests/order_ledger_rules.test.mjs` and `tests/test_order_ledger_client.py` / `tests/test_order_ledger_bridge.py`: deterministic unit tests.

## Authentication

All routes except `GET /health` require a signed GitHub Actions OIDC JWT. The Worker verifies the RS256 signature against GitHub's published JWKS and enforces the expected issuer, audience, repository and immutable repository/owner IDs, `main` ref, workflow file and `workflow_dispatch` event. A token from a different repository, branch or workflow is rejected. The allowed event types are `push` to `main` and `workflow_dispatch` from `main`; the only push-triggered job with OIDC permission performs a read-only status call.

The smoke workflow is `.github/workflows/mofid-order-ledger-check.yml`. Its status-check job receives only `id-token: write`; no Cloudflare API key, broker password or static shared secret is added to GitHub. On main pushes it calls only `GET /v1/status`; manual dispatch can also check status.

## API

Base URL: `https://mofid-order-ledger.m-hoseyni-6966.workers.dev`

- `GET /health`: minimal unauthenticated service health.
- `GET /v1/status`: kill-switch state, active filter version and counts of ledger intents.
- `GET /v1/profiles`: stored filter drafts and active profile.
- `POST /v1/profiles/draft`: store an immutable versioned draft. Credential-like keys (password, secret, token, cookie, authorization, API key, credential) are rejected.
- `POST /v1/profiles/activate`: explicitly activate a filter profile using `confirm: true`. This changes only the filter set; it does not enable broker writes.
- `POST /v1/intents/reserve`: reserve a pre-trade-approved intent as `PREPARED_NOT_SUBMITTED`. Requires the active profile and a SHA-256 evidence reference. It never submits to Mofid.
- `GET /v1/intents/{intent_id}`: inspect the stored intent and append-only event history.
- `POST /v1/intents/transition`: currently permits only safe local transitions to `BLOCKED` or `EXPIRED`. Broker lifecycle transitions are rejected while live execution is locked.

## Consistency and duplicate prevention

All online and offline candidates use the same ledger and the same Durable Object instance. SQLite transactions protect the idempotency key check and insert as one atomic operation. A unique constraint prevents reusing an idempotency key for different intent content. A partial unique index prevents two active intents for one ISIN across online/offline channels. Audit events are append-only and guarded against update/delete.

Statuses are deliberately explicit: prepared, submitting, acknowledged, unknown, open, partially filled, filled, rejected, cancel-pending, cancelled, expired, blocked and failed-safe. The current release can create only prepared entries and close them locally as blocked/expired. Any future ambiguous broker response must reconcile as `UNKNOWN` and must never be blindly retried.

## Deployment and verification

The Worker uses a new `MofidOrderLedger` Durable Object class with SQLite storage. It was uploaded to the dedicated script `mofid-order-ledger` and its workers.dev subdomain was enabled; no existing Worker, D1 database, Filo resource or Dayan resource was modified.

The external health URL is `https://mofid-order-ledger.m-hoseyni-6966.workers.dev/health`. Local network DNS access from the deployment environment was unavailable during the first probe, the public health endpoint has now returned HTTP 200 with the expected `LEDGER_ONLY` response. The `Mofid order-ledger verification` workflow on `main` performs the authenticated `GET /v1/status` check with a short-lived GitHub OIDC token.

## What remains before automatic order entry

1. Finalize the actual user-defined filter schema and strategy logic. No profile is active until specified and activated.
2. Connect broker read-only adapters and prove real-time account/order reconciliation. A recent browser login attempt previously failed to confirm login, so this is not yet demonstrated.
3. Build and test separate online and offline UI transport adapters behind the same gateway. Mofid's API is not assumed to be officially supported.
4. Agree execution policy: when online/offline is selected; limit-price source, freshness and expiry; order validity; partial fills; cancel/replace; retries; daily capital/risk limits; and operator approvals.
5. Run dry-run and reconciliation tests on real broker snapshots, then review and explicitly authorize any live adapter separately.

Until those items are complete, do not interpret a stored intent as an order, trade, execution or fill. No live submission path is available in this release.


## Isolated one-shot release (feature branch only)

A feature branch named `feat/scoped-one-shot-order-release` adds separate
`/v1/one-shot/authorize`, `/v1/one-shot/begin` and
`/v1/one-shot/result` routes. They persist a single exact request with a
short expiry, a broker-prefilled price policy, an idempotency key and a
fingerprint. The begin transition is atomic; result events are append-only.
An acknowledged/open/partially-filled/unknown one-shot remains blocking until
a terminal broker status is reconciled.

These routes do not update `system_control`. Both authorization and begin
explicitly require `live_submission_enabled=0` and
`global_kill_switch_active=1`; this keeps the automatic profile runner
disarmed while a separately authorized one-shot may proceed. They are
restricted by the Worker OIDC identity allowlist to an owner-triggered manual
workflow reference.

**Not deployed:** these Worker changes exist only on
`feat/scoped-one-shot-order-release`. No new one-shot workflow or complete
runner has been released, and no broker order can be created through this
feature branch yet. Do not treat an `AUTHORIZED` ledger row as a broker order.
