# Automatic Mofid Order System v2

Status: IMPLEMENTATION BRANCH / LIVE RELEASE NOT ENABLED

## Goal

Provide one automatic-order path driven by versioned, user-defined filters.
The new path is isolated from the retired online/offline submit entrypoints.
AI/strategy code supplies candidates; deterministic profile and risk code
decides whether they qualify; a broker UI adapter is the only order-write
boundary.

## New modules

- `mofid/auto_order_profile.py`: strict versioned profile schema and AND-based
  numeric filter evaluation. Unknown keys, unsupported metrics, missing
  metrics, stale timestamps, ambiguous ISINs and empty enabled filters fail
  closed.
- `mofid/auto_order_planner.py`: selects online/offline according to explicit
  profile policy and broker capability; computes quantity from a fixed count
  or a cash budget; applies price-band, tick, lot, min-notional, cash-reserve,
  open-order and daily-order checks. For `broker_prefilled`, it accepts only a
  price freshly read from the visible broker ticket.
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

Only offline BUY submission is implemented in this first adapter. Online orders,
offline sells, cancellation, amendment and partial-fill lifecycle automation
remain separate adapters and must not silently fall back to another route.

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

This branch supplies the profile engine, deterministic planner and UI
submission boundary with mocked regression tests. It does **not** yet connect a
production supervisor to a live, successfully authenticated account, nor does
it implement the durable begin-submission endpoint required by the executor's
callback. The current Worker ledger still permits only prepared/local terminal
transitions. The workflow added here runs tests only; it cannot place orders.

Before enabling automatic order writes:
1. Implement and test atomic ledger `beginSubmission` and broker-result
   transitions behind a time-limited arm/kill-switch control.
2. Run a fresh login-only test using the current EasyTrader UI; stop on OTP,
   CAPTCHA or any unexpected challenge.
3. Prove a current private account snapshot, exact broker ISIN, fresh broker
   prefilled price, available cash and the active offline-order baseline.
4. Reconcile the offline form and accepted draft against a fresh broker read.
5. Connect a scheduled supervisor only after a real account-level end-to-end
   rehearsal and the user's filter profile have been reviewed.

A green unit test proves program behavior with mocks; it does not prove that
Mofid accepts a live order.
