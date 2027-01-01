# Automatic Mofid Order System v2

Status: IMPLEMENTATION BRANCH / LIVE RELEASE NOT ENABLED

## Goal

Provide one automatic-order path driven by versioned, user-defined filters.
The new path is isolated from the retired online/offline submit entrypoints.
AI/strategy code supplies candidates; deterministic profile and risk code
decides whether they qualify; a broker UI adapter is the only order-write
boundary.

## New modules

- `mofid/auto_order_broker_snapshot.py`: disposable EasyTrader browser session,
  current UI login verification, in-memory bearer capture, and read-only exact
  instrument, fresh quote, T+0 buying-power, online-order-book and offline-draft
  readers. It stores no browser tokens and fails closed on unknown order rows.
- `mofid/auto_order_profile.py`: strict versioned profile schema and AND-based
  numeric filter evaluation. Unknown keys, unsupported metrics, missing
  metrics, stale timestamps, ambiguous ISINs and empty enabled filters fail
  closed.
- `mofid/auto_order_planner.py`: selects online/offline according to explicit
  profile policy and broker capability; computes quantity from a fixed count
  or a cash budget; applies price-band, tick, lot, min-notional, cash-reserve,
  open-order and daily-order checks. For `broker_prefilled`, it accepts only a
  price freshly read from the visible broker ticket.
- `mofid/order_ledger_callbacks.py`: maps the UI adapter's pre-click reservation
  and post-click reconciliation callbacks to the durable order ledger. A duplicate
  or non-`SUBMITTING` response cannot authorize a click.
- `mofid/auto_order_online_executor.py`: visible-UI online BUY/SELL adapter.
  It confirms the explicit Online tab, verifies price and quantity in the live
  ticket, checks the visible pre-submit gate, clicks once, and reconciles a
  unique new order ID from the visible order table.
- `mofid/auto_order_ui_executor.py`: new UI-only offline BUY adapter. It reads
  the prefilled broker price, switches to the offline ticket, fills quantity
  without changing price, requires a durable `SUBMITTING` reservation, clicks
  the visible submit control exactly once, and confirms a unique new draft ID
  through a read-only order-list check. It never uses an HTTP order-write
  endpoint. A timeout or uncertain response becomes `UNKNOWN`; there is no
  retry.

## Safety and execution scope

The new executor requires all of the following before the final click:
- live execution explicitly enabled;
- the independent kill switch off;
- the active profile version matches the intent;
- broker login and the offline order route are verified;
- a durable, atomic transition from `PREPARED_NOT_SUBMITTED` to
  `SUBMITTING` succeeds;
- the visible ticket symbol, mode, prefilled price and quantity match the plan;
- the current offline-order baseline is complete and has no conflicting active
  buy for the same ISIN.

The initial adapters cover online BUY/SELL and offline BUY. Offline SELL,
cancellation, amendment and partial-fill lifecycle automation remain separate
capabilities and must not silently fall back to another route. The online and offline adapters can use the live session's read-only
`MofidBrokerSession.revalidate(plan)` method for a fresh pre-submit check.
The current production workflow still performs login preflight only; the
candidate-to-order supervisor is not yet scheduled or enabled.

## Profile shape

Profiles are immutable versions stored in the dedicated order ledger. The
following is an example of a **disabled draft only**, not a recommendation or
active strategy:

```json
{
  "schema_version": 1,
  "enabled": false,
  "market_classes": ["gold_silver"],
  "include_isins": [],
  "exclude_isins": [],
  "sides": ["BUY"],
  "channel_policy": "auto",
  "price_policy": "broker_prefilled",
  "explicit_limit_price_rial": null,
  "sizing": {"mode": "cash_budget_toman", "value": 200000},
  "filters": [
    {"metric": "score", "operator": "gte", "value": 70},
    {"metric": "spread_pct", "operator": "lte", "value": 1.0}
  ],
  "risk": {
    "max_order_value_toman": 200000,
    "max_orders_per_day": 1,
    "max_open_orders": 1,
    "max_open_orders_per_symbol": 1,
    "cash_reserve_pct": 15,
    "quote_max_age_seconds": 30,
    "fee_buffer_pct": 1.0
  }
}
```

All configured filters are conjunctive (AND). A missing or non-numeric metric
fails the candidate. A profile cannot be activated with no filters. The limits
above illustrate the shape only; they are not user-approved settings.

## Current integration gaps

This branch supplies the profile engine, deterministic planner, UI submission
boundary and an atomic ledger lifecycle API. The Worker now contains a
time-limited 10-minute arm/disarm control, atomic
`PREPARED_NOT_SUBMITTED -> SUBMITTING` reservation, and broker-result
reconciliation routes. The arm is still OFF by default and the Worker changes
are not deployed from this branch. The current runner workflow performs only a
fresh login preflight; it does not place orders.

Before enabling automatic order writes:
1. Merge and deploy the tested ledger API changes while preserving the OFF
   default and verifying migration of the existing Durable Object database.
2. Run the new login-only workflow; stop on OTP, CAPTCHA or any unexpected
   challenge rather than attempting to bypass it.
3. Prove a current private account snapshot, exact broker ISIN, fresh broker
   prefilled price, available cash and the active offline-order baseline.
4. Test ledger reservation and the offline ticket against a real broker session,
   with a tiny manually supervised order only after the account-level review.
5. Connect a scheduled supervisor only after fresh market candidates, the
   user's filter profile, lifecycle reconciliation and risk limits are verified.

A green unit test proves program behavior with mocks; it does not prove that
Mofid accepts a live order.


## Ledger controls added in this branch

The ledger API adds the following authenticated routes:
- `POST /v1/execution/arm`: exact confirmation phrase, active enabled profile,
  no unresolved SUBMITTING/UNKNOWN order, and a hard-coded 10-minute expiry.
- `POST /v1/execution/disarm`: immediately disables writes and reactivates the
  global kill switch; the action is audit-logged.
- `POST /v1/intents/begin-submission`: atomically checks the arm, profile,
  expiry and idempotency key before moving a prepared intent to SUBMITTING.
- `POST /v1/intents/broker-result`: records only valid lifecycle transitions
  and stores the reconciled broker draft/order ID.

The Durable Object alarm automatically disarms the system after the arm expires.
The route code is in the PR branch only; it is not live until reviewed, merged,
and deployed. No account order was placed by adding these routes.
