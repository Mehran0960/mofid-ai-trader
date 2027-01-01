# Mofid order-execution readiness

Last reviewed: 9 December 2026.

## Current state

The repository has guarded one-shot order-submission helpers, but it does not yet have a callable live-order workflow. The normal MTS HTTP submission path is intentionally locked. The visible online helper can click once and verify a newly visible order, but there is no verified cancellation adapter or an operational release workflow wired to it.

The offline helper also requires a verified release context, a fresh active-order baseline and reconciliation. The generic offline conditional-order route is not yet verified. Existing project research only treats the IPO offline flow as confirmed; it does not assume that ordinary funds support a generic offline order lifecycle. Offline cancellation and pre-open revalidation are not implemented as verified broker actions.

Therefore both live order channels remain disabled. A successful Python test or a populated order form is not a broker order.

## Offline-ticket findings and remaining live blockers (9 December 2026)

A broker-authenticated, read-only probe on 8 December 2026 confirmed that both the ordinary BUY and SELL tickets expose a distinct `آفلاین` tab for a regular instrument. The probe switched each tab only for inspection and intercepted/blocked every non-GET request; this proves the tab exists, **not** that an order was submitted.

The same probe received HTTP 200 from `GET /algo/api/offline/order/active`. Its response had an `orderItemDto` list containing one row at that time, with fields including `draftId`, `draftState`, `symbolIsin`, `side`, `price`, `volume`, and `volumeDone`. No row identity or order values were written to the public log. The ordinary active-order list returned zero rows. The offline-list observation is historical and must not be treated as today's baseline; a fresh private read is required before any submission.

The offline submit adapter was corrected so it selects the exact broker symbol, switches to the offline tab **before** entering price and quantity, re-checks active mode and broker min/max bounds, and then allows only one submit click followed by unique new-draft reconciliation. Its tests use a mocked broker page; they do not prove a live submit or cancellation.

**Live offline submission remains blocked.** No verified offline cancel action/route, no verified handling of partial fills/cancellation races, and no operational pre-open revalidation workflow exist. The policy therefore continues to reject live offline submission until those three controls are independently confirmed. No new broker order was created by this update.

## Safe next step: manual read-only preflight

The workflow **Mofid read-only private account snapshot** can now be manually dispatched outside the normal 12:05–12:20 Tehran snapshot window. The exception is explicitly restricted to `workflow_dispatch` and `MOFID_MANUAL_READONLY_PREFLIGHT=true`.

It logs in through the normal EasyTrader web UI and performs read-only checks: account money, portfolio/table structure, online order list, broker symbol catalogue, buy/sell ticket controls, offline-order GET endpoints, and static frontend route hints. It stores the private snapshot through the existing private Cloudflare Worker. It does not create, amend, or cancel any broker order. Pushes and scheduled runs do not receive the manual override.

## User action

1. Open the repository on GitHub and select **Actions**.
2. Select **Mofid read-only private account snapshot**.
3. Choose **Run workflow** on branch `main`.
4. Wait for the run to complete, then share its GitHub Actions run URL or run ID in ChatGPT. Do not copy or disclose broker credentials.

## Required evidence before enabling a live order

- A fresh successful broker login and account snapshot.
- Exact broker catalogue identity, ISIN, price band, lot limits, fee and current quote for the requested fund.
- A verified online order-book schema and safe cancellation lifecycle, including protection against partial fills.
- For offline orders, verified generic fund support, read-back reconciliation, cancellation and pre-open revalidation.
- A live-only workflow that requires a deliberate release and performs a single click with idempotency and broker-side reconciliation.

No real order should be attempted until these checks pass.

## Cost-free runtime and operational state

Reviewed: 9 December 2026.

- The repository is public, so standard GitHub-hosted runner minutes do not consume the private-repository Actions quota. Individual jobs remain subject to GitHub's maximum job duration and scheduled-workflow delivery delays.
- GitHub schedules have been offset from the top of the hour to reduce contention. The Tehran TSETMC ingestion runs every 15 minutes; the authenticated read-only Mofid session supervisor runs in two non-overlapping session windows and remains read-only.
- Cloudflare Workers Free limits still apply. The account currently uses two Cron schedules for Mofid: the cross-asset watch every 15 minutes, and the Mofid market monitor every 15 minutes during the Tehran morning/extended session. The monitor retains its once-per-day read-only browser login check around 12:15 Tehran.
- The FundAI feed's scheduled trigger was disabled because its last 123 recorded runs were blocked by `API_KEY_NOT_CONFIGURED`. No data or Worker code was deleted. Re-enable its schedule only after a supported key is configured without adding unwanted recurring cost.
- Cloudflare Browser Rendering remains a quota-limited resource. The latest verified login used about 6.7 seconds and ended at `AUTHENTICATED_READ_ONLY`; this confirms login only, not account-data access or order permission.
- Market-data ingestion is currently degraded: the broker quote D1 table has zero rows. The last GitHub TSETMC ingestion attempt failed with `MarketDataUnavailable`; the Cloudflare market monitor has repeatedly recorded upstream HTTP 530 / Web Gateway timeouts. Do not treat the market watchlist as live or trade-ready until fresh rows are actually stored.
- The global cross-asset feed is writing records, but this does not repair the missing local broker/TSETMC quote feed.
- Live online and generic offline order creation remain disabled. The MTS HTTP live submit path is locked, and visible UI submit helpers have not yet been wired into an operational one-shot, broker-reconciled release workflow. The ordinary-fund offline route, cancellation, and pre-open revalidation remain unverified.

### Current free schedule allocation

| Service | Schedule | Purpose |
|---|---|---|
| `mofid-cross-asset-watch` | Every 15 minutes | Global cross-asset monitoring |
| `mofid-market-monitor` | Every 15 minutes, Tehran morning/extended session | TSETMC fallback and daily read-only login check |
| GitHub `mofid-account-snapshot` | 12:13 Tehran, Saturday–Wednesday | Read-only account snapshot inside the allowed window |
| `mofid-fundai-market-feed` | Disabled | Waiting for a configured data-provider key |

No new paid service, VPS, Make.com subscription, or Replit subscription is required for the current monitoring architecture. Free-tier request, browser, and job-duration quotas still apply; the system cannot promise uninterrupted 24/7 execution from free services.


## Scoped one-shot and three visible broker modes (reviewed 1 January 2027)

The feature branch `feat/scoped-one-shot-order-release` now has an isolated
ledger authorization design that does not switch off the global kill switch.
Unlike `/v1/execution/arm`, which permits the active automatic filter profile
for ten minutes, the one-shot ledger routes hold one exact, short-lived
request with a fingerprint and idempotency key. The Worker requires the
global switch to remain active during one-shot authorization and begin.

The branch also extends online order-form preparation to preserve Mofid's own
prefilled price, adds a common online/offline prefilled-price reader, and
introduces a pure validator for documented Smart Order eligibility. These are
not a live release: the Worker changes are not deployed; the one-shot request
runner and owner-only manual workflow are not complete; and no one-shot broker
order was submitted.

Route status must not be overstated:

- Online / `عادی`: a visible online UI executor and broker order-book
  reconciliation exist. The new prefilled-price-preservation path has tests.
  A fully wired isolated live one-shot workflow is still missing.
- Offline / `آفلاین`: the UI exposes the mode and the code can read Mofid's
  prefilled price. The generic offline BUY executor can click once and
  reconcile a unique draft ID. Offline SELL, cancellation, partial-fill race
  handling and pre-open revalidation remain unverified for ordinary funds.
- Smart / `هوشمند`: policy checks are implemented, but no live smart-order
  submission/stop/reconciliation adapter is released. Mofid's native Smart
  Order has separate requirements and is not interchangeable with an
  ordinary online/offline limit order.

All three visible controls are subject to per-instrument/account route
verification. A UI label alone does not prove that the selected asset or
account is authorized for that channel. No global kill-switch change was
made; no broker order was placed by this branch work.


## Current automation-control design (1 January 2027)

A default-OFF persistent scheduler flag has been added on the PR branch.
Manual owner dispatch of the existing **Mofid automatic order runner**
workflow can enable or disable it with an explicit confirmation. Enabling
records the persistent state only; it does not submit an order or arm the
broker. Each subsequent scheduled supervisor cycle must re-validate the
active profile and renew a ten-minute execution lease. The global kill
switch/disarm operation and profile activation clear the persistent flag.

The quote collector is scheduled every five minutes during broad Tehran
session windows and enforces the actual per-asset session calendar in code.
The health monitor runs every fifteen minutes. This is best-effort scheduling
with GitHub Actions and Cloudflare free-tier constraints, not a guaranteed
always-on SLA.

The market-feed Worker now has a D1-independent liveness endpoint and a
bounded hot-cache read model with 48 recent five-minute observations per
instrument; archive rows are written on fifteen-minute slots. This is intended
to avoid repeated full-archive reads and reduce unnecessary archive writes.

The feature remains **branch-only**. The production ledger still had no active
filter profile at last verification, the global kill switch remained ON, and
live submission remained OFF. Continuous automation is not enabled. Offline
and online automatic BUY paths exist in the supervisor, but SELL remains
blocked until free-to-sell quantity is independently verified. Existing
broker orders are not canceled by a scheduler disable action.
