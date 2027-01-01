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

## Portfolio threshold policy now encoded

`mofid/portfolio_threshold_strategy.py` now encodes the agreed signal
definition: only an instrument confirmed to be held in the Mofid portfolio is
eligible; a move at or below -2% against the previous completed trading
session's close returns BUY, a move at or above +2% returns SELL, and all
values inside the band return HOLD. The target order value returned by the
policy is 200,000 toman. This is a pure signal policy, not a live execution
profile. The live quote pipeline has not yet been wired to provide a verified
current price and previous-session close for every held instrument.

## Offline one-shot BUY preparation

`mofid/one_shot_order_runner.py` now contains the guarded preflight and
submission orchestration for a single offline BUY: exact portfolio membership,
closed market, broker-confirmed offline route, verified online and offline
order books, no unresolved same-symbol order, broker-prefilled price within
the current band and tick, budget capped at 200,000 toman, minimum lot and
notional checks, cash reserve, one-shot ledger grant, one click, and unique
draft reconciliation. The worker/client also include a read-only
`GET /v1/one-shot/{request_id}` readback for the ledger status and event history.

This is not yet a callable production workflow. The owner-only manual workflow
was not added; the code and Worker routes remain branch-only until release and
deployment. No order has been submitted by these changes.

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


## Persistent automatic runner and 24-hour monitoring (1 January 2027)

The branch now adds a separate, default-OFF persistent automation flag in
\`system_control\`. It is independent of the ten-minute broker execution lease:

- \`continuous_automation_enabled\` defaults to 0 on new Durable Objects and
  is added with a default of 0 when an existing production object is migrated.
- \`POST /v1/automation/enable\` requires the exact active profile reference,
  a valid enabled BUY-capable profile, a manual owner-dispatched GitHub OIDC
  identity, and the explicit confirmation phrase. Enabling this flag does not
  arm live submission and does not create an order.
- On a later scheduled run, the existing supervisor re-validates the active
  profile and requests a new ten-minute execution lease. The Worker grants
  that lease only while persistent automation is enabled and no ambiguous
  order state or unresolved one-shot order exists.
- \`POST /v1/automation/disable\` disables the persistent flag, clears the live
  lease, turns live submission OFF and restores the global kill switch. It
  does not cancel any order already accepted by Mofid.
- The ordinary disarm operation and any profile activation also clear the
  persistent flag. The scheduled job therefore cannot silently re-arm after
  an explicit stop or after the filter profile changes.

Use the existing GitHub Actions workflow **Mofid automatic order runner**.
Its manual-dispatch action is \`enable\` or \`disable\`; enabling also requires
the exact profile ID/version and the confirmation phrase
\`ENABLE_CONTINUOUS_MOFID_AUTOMATION\`. Disabling requires
\`DISABLE_CONTINUOUS_MOFID_AUTOMATION\`. The action only changes the control
flag; the next scheduled cycle performs the normal profile, market-window,
broker-session, price, cash, order-book and reconciliation checks.

This is best-effort 24-hour monitoring and scheduled orchestration, not a
dedicated always-on trading server. GitHub Actions schedule delivery and
Cloudflare/GitHub free-tier quotas can be delayed or exhausted. The health
monitor runs every 15 minutes; the quote collector is scheduled every five
minutes inside broad UTC windows and then applies the exact Tehran market
calendar in Python. Order submission remains restricted to the approved
online/offline windows. No strict uptime SLA can be promised.

The feed Worker now separates its bounded hot read model from its archive:
one hot row per ISIN retains 48 recent five-minute samples; the opportunity
reader fetches only the hot table. The full archive is sampled at fifteen-minute
slots to avoid duplicating a complete archive batch on every five-minute
cycle. Liveness \`/health\` no longer queries D1, while \`/ready\` performs a
bounded hot-cache readiness check.

**Production remains disabled until merge/deploy and profile validation.**
At the last production read the account ledger had no active filter profile,
live submission was OFF, and the global kill switch was ON. The continuous
flag was absent on the old deployed Worker and therefore defaults OFF after
migration. No production flag was changed and no broker order was submitted.

## Remaining release blockers

This branch is still not a live-order release. The persistent automation
control and owner-only manual enable/disable path are now implemented in the
branch, but the Worker and workflow have not been merged/deployed to production.
The isolated one-shot broker-submit workflow remains unimplemented. More importantly, the two-sided portfolio rule is not yet
connected to a live, verified source for previous-session close and current
prices across all held instruments.

Automated SELL remains disabled: the broker snapshot currently identifies
total custody but does not independently verify free-to-sell quantity after
settlement and open sell orders. The currently encoded minimum for a partial
SELL is 500,000 toman, above the requested 200,000-toman target. Do not treat
total custody as sellable, and do not bypass the broker minimum. The native
Smart Order adapter and its edit/stop/reconciliation lifecycle also remain
unreleased.

No workflow or broker order was run. Before enabling live execution, all of
these blockers need evidence-based resolution; a successful unit test or a
one-shot grant alone does not establish a production-ready order route.

No Cloudflare D1 quota, unofficial HTTP write endpoint, public quote feed or
successful unit test substitutes for those live broker checks.
