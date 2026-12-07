# Real Order Readiness — Mofid

Status: DESIGN / LIVE LOCKED
Branch: feat/real-order-readiness
Scope: all eligible listed instruments on Tehran Stock Exchange and Iran Fara Bourse, subject to broker route support and instrument-level checks.

## 1. Non-negotiable release gate

No real order may be sent until BOTH conditions are true:

1. Mofid provides written confirmation that the selected automation channel is permitted for this retail account:
   - preferably an official, documented order-entry API with published authentication, request schemas, rate limits, order lifecycle and support policy;
   - otherwise written permission explicitly covering EasyTrader browser/UI automation and/or the exact integration method Mofid approves.
2. The account owner has enabled a separate deployment-time live-trading switch after reviewing the approved method and tested risk policy.

A public/community reverse-engineered endpoint, captured browser traffic, an undocumented MTS route, or possession of login credentials is NOT an official API and is NOT evidence of permission. Do not treat any such route as approved.

Until both gates pass, all execution paths must remain dry-run/paper only. Do not set `live_enabled=True`, do not add a live secret, and do not dispatch a live order workflow.

## 2. Instrument scope and eligibility

The universe is not a hard-coded ticker list. Build a fresh instrument catalogue from an approved broker source and classify each instrument by market, board, asset class, order route and trading state.

A symbol is eligible only when all checks pass:
- unique exact symbol-to-ISIN mapping from the broker catalogue;
- instrument is active, tradable and not suspended/prohibited;
- supported by the approved order channel and supported order ticket;
- current quote and instrument state are fresh;
- price is inside the current daily price band and conforms to the instrument tick size;
- quantity satisfies the current lot/minimum/maximum rules;
- minimum order notional and current commission/fees are confirmed;
- buy power / sellable holdings and existing open orders are reconciled.

Unknown, ambiguous, stale, unsupported, suspended, halted, or unclassified instruments fail closed. “All symbols” means all symbols that pass these checks, not bypassing them.

Target universe: every instrument type that the account is legally permitted to trade on TSE and Iran Fara Bourse. Do not silently narrow the research universe to ordinary shares. Build a capability matrix and a dedicated order/risk adapter for each supported class (ordinary shares, ETFs/funds, rights, debt/fixed-income instruments, commodity/derivative instruments, IPO/auction flows and any other listed class present in the broker catalogue). A class becomes order-eligible only after Mofid confirms that the approved channel supports it and its price, lot, settlement, risk and lifecycle rules are implemented and tested. Unsupported classes remain visible in research but blocked from execution; no adapter may guess or reuse another class's rules. Margin, leverage, short selling and withdrawals remain disabled by default and require separate explicit authorization and risk design.

## 3. Execution architecture

Strategy and AI components produce an immutable OrderIntent only. They never call the broker.

Pipeline:
1. Market/session supervisor gathers Tehran and cross-asset context.
2. Universe service refreshes the broker symbol catalogue and eligibility state.
3. Strategy creates a signed/hashed OrderIntent with rationale, source timestamps and expiry.
4. Deterministic pre-trade risk engine validates session, quote freshness, symbol state, side, ISIN, tick, price band, lot, fees, cash/holdings, concentration, exposure, loss and drawdown limits.
5. Approval/policy gate checks broker permission and live deployment switches.
6. Broker adapter sends at most one create request.
7. Order reconciler reads the broker order book and confirms accepted/rejected/partial/filled/cancelled/unknown state.
8. Immutable audit record stores intent ID, broker order ID (if any), timestamps, decision codes and sanitized outcome. Never store bearer tokens or raw account payloads.

Adapters are isolated:
- OfficialApiAdapter: preferred; implement only from Mofid-published documentation or written technical specification.
- ApprovedUiAdapter: fallback only after written Mofid permission; browser UI automation must use visible supported controls and stop on unexpected screens/challenges.
- No undocumented private HTTP endpoint may be promoted as an “official API”.

## 4. Safety defaults

- Live trading OFF by default in code, workflow and deployment.
- No blanket all-action authority: execution is limited to this written policy.
- Default to long-only, cash-funded orders. Every non-cash or derivative class requires a dedicated adapter, settlement/risk model and separate approval; leverage, credit, short selling and withdrawals stay disabled by default.
- Limit orders only in the pilot.
- Per-order, daily notional, per-symbol concentration, total exposure, open-order count, daily loss and peak drawdown caps are mandatory.
- Reserve a configurable minimum cash percentage; no order may consume reserved liquidity.
- Stop new entries on stale data, broker/API schema drift, account-state mismatch, unknown order state, clock/session mismatch, repeated errors or kill-switch activation.
- Never retry a create request after timeout/ambiguous response. Reconcile first; unknown remains blocked.
- Duplicate protection uses a persistent idempotency key and broker open/today order reconciliation.
- Selling is limited to verified available holdings less open sell quantity.
- Cancellation/modification are separate capabilities and require their own permission and tested lifecycle handling.
- Kill switch is independent of strategy and immediately blocks new orders.

## 5. Pilot stages

A. Read-only: login, catalogue, quotes, buying power, holdings and order book schema checks; no order writes.
B. Dry-run: generate order intents and payloads, validate risk gates, persist simulated decisions.
C. Broker-approved integration test: only against an official sandbox/test account if Mofid supplies one.
D. Tiny live pilot: only after written approval, a separate explicit enablement, all tests green, and account owner confirms the pilot limits.
E. Gradual expansion: increase limits only after reconciled order lifecycle and operational review.

No stage automatically advances to the next.

## 6. Required Mofid written answers

Request a written response from Mofid support covering:
1. Is there a documented API for retail customers to create, amend and cancel regular orders on TSE/Fara Bourse?
2. If yes, provide official documentation, authentication method, environment/base URL, schemas, rate limits, allowed instrument classes and support/SLA.
3. If no, does Mofid explicitly permit automated EasyTrader browser/UI operation for this account?
4. Is direct use of any browser-observed MTS HTTP endpoint prohibited, unsupported, or permitted? Ask Mofid to identify the approved integration path rather than relying on reverse engineering.
5. Is there a sandbox, test account or safe test procedure?
6. What are the rules for session expiry, OTP/2FA, order throttling, duplicate orders, modification, cancellation and partial fills?

Keep the written response in a private location; do not commit account-specific correspondence or credentials to this public repository.

## 7. Current repository assessment

- `mofid/order_execution.py` already contains order validation, payload construction, order-list reconciliation and a one-shot gateway. Its live flag defaults to false. This is not proof of broker approval.
- The current gateway references the browser-observed `api-mts.orbis.easytrader.ir` MTS route. Treat it as undocumented/unapproved until Mofid confirms otherwise in writing.
- `mofid/order_form_probe.py` inspects buy/sell ticket controls without clicking final submit.
- `mofid/market_routing.py` deliberately blocks fuzzy/ambiguous symbol mappings.
- Existing session workflows are read-only / paper-oriented. Do not add a live scheduled job to the current session supervisor.
- Current public market-data and account snapshot workflows are not an order authorization channel.

## 8. Acceptance criteria before any live release

- Written Mofid authorization attached to private release record.
- Approved integration contract and versioned adapter.
- Tests for every risk gate, tick/lot/price-band rule, all instrument classes in scope, and stale/unknown data.
- Tests for duplicate prevention, timeout ambiguity, rejected order, delayed order visibility, partial fill, full fill, cancel, amend and reconciliation.
- End-to-end test proving no order is submitted when any single gate is false.
- Secret scanning and log redaction tests; no tokens, credentials, personal account identifiers or balances in public logs.
- Manual kill-switch drill and recovery runbook.
- Dry-run/paper evidence and explicit account-owner sign-off.
