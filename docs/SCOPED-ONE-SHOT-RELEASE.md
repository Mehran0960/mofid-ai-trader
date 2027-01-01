# Scoped Mofid one-shot release and route coverage

## Why the global kill switch stays on

The existing `/v1/execution/arm` operation changes the shared account control
row: it sets `live_submission_enabled=1` and `global_kill_switch_active=0`
for the active automatic filter profile for ten minutes. The scheduled
`mofid-automatic-order-runner.yml` runs repeatedly during its configured
Tehran windows. Disarming the switch globally is therefore not equivalent to
authorizing one manually requested order.

This release adds an independent one-shot authorization record. It does not
write to `system_control`, does not arm an automatic profile, and explicitly
requires the global kill switch to remain active during both authorization
and the transition to submission.

## Isolated ledger authorization

The feature branch adds these owner-dispatched, OIDC-protected Worker routes:

- `POST /v1/one-shot/authorize`: validates and stores one exact BUY request,
  including exact broker ISIN, channel, broker-prefilled price, quantity,
  evidence digest, idempotency key and expiry.
- `POST /v1/one-shot/begin`: atomically changes the matching unexpired grant
  from `AUTHORIZED` to `SUBMITTING`; the fingerprint and idempotency key
  must match.
- `POST /v1/one-shot/result`: stores the broker-reconciled status and broker
  order/draft identifier. Uncertain results cannot be retried blindly.

Only one unresolved one-shot is permitted at a time. An acknowledged, open,
partially filled or unknown order remains blocking until an independently
reconciled terminal state is recorded. Authorization expires after at most
five minutes. Event history is append-only.

The feature branch is not production: the Worker has not been deployed and
these routes are not live yet. The branch does not switch off the existing
kill switch.

## Channel capability matrix

| Channel | Visible UI evidence | Current implementation status |
|---|---|---|
| Online / عادی | The ordinary tab, exact symbol ticket and broker-filled price field can be inspected. | The online UI executor already provides a one-click BUY/SELL mechanism and broker order-book reconciliation. The adapter now has a mode to preserve a broker-prefilled price. A scoped live one-shot runner has not been safely wired end-to-end in this branch. SELL remains blocked by the current account revalidation adapter because free-to-sell holdings after settlement/open orders are not independently verified. |
| Offline / آفلاین | The offline tab is visible and a helper can select it and read the broker-prefilled price without changing it. The active offline-order list is read-only and has a known schema from earlier broker observation. | The generic offline UI executor supports BUY, one click and draft-ID reconciliation. Offline SELL is not supported. The complete generic lifecycle (cancel, partial-fill race handling and pre-open revalidation) is not yet verified for ordinary funds and other asset classes. |
| Smart / هوشمند | The UI control label is recognized by the read-only ticket diagnostics. | No live Smart Order submission adapter is enabled. A policy validator covers the documented Mofid constraints, but this is not broker-side submission or order reconciliation. |

The broker's three visible labels do not imply that all products and order
types support all three routes. Eligibility is resolved per exact active
broker catalogue entry, account permission, order ticket, asset class and
current market/session. Unknown, unsupported or ambiguous routes must remain
blocked.

## Broker-prefilled price

Online and offline UI preparation can preserve the value Mofid placed in the
price field. The system must read that value from the actual selected ticket,
validate it against Mofid's current allowed price band and tick size, and
re-read it immediately before the final action. It must not substitute a
last price, reference quote or locally calculated price.

## Smart Orders are a different product

Mofid's native Smart Order is not a standard limit-order tab with a different
label. It delegates execution to Mofid's algorithm and has separate
value/session/market eligibility and a distinct lifecycle. The published guide
states that the Smart Order agreement must be accepted, the order value must
be 50 million to 20 billion toman, no submission is allowed in pre-open or
price queues, only one order per symbol and side may be active at a time, and
options and IPOs during the first ten days after reopening are excluded. Its
FAQ confirms support for TSE/IFB shares and listed investment funds, including
gold funds and base-market symbols:
https://learning.emofid.com/how-to-place-a-smart-order-in-easytrader/

The policy module applies these documented eligibility checks. A live smart
order adapter, edit/stop lifecycle and broker-side reconciliation are still
required before that route can be released.

## Release blockers

This branch is an engineering change, not a live-order release. Before any
workflow can submit a broker order, the owner-only one-shot workflow, its
request parser and order runner must be implemented and covered by tests;
the Worker must be deployed; the live account session must prove exact
catalogue identity, route support, current broker-prefilled price, price/lot
limits, cash and both order books; the final click must be followed by exactly
one unique broker order/draft reconciliation. No network error or unknown
outcome may trigger an automatic retry.

No Cloudflare D1 quota, unofficial HTTP write endpoint, public quote feed or
successful unit test substitutes for those live broker checks.
