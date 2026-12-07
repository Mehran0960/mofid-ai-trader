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
- Default to long-only, cash-funded orders. Every non-standard or derivative class requires a dedicated adapter, settlement/risk model and separate approval; leverage, credit, short selling and withdrawals stay disabled by default.
- Enforce the published algorithmic-trading constraints applicable to the approved route: limit orders only; no high-frequency order flow; no hidden/two-part orders; at least one second between creating and amending/cancelling an order; no algorithmic order submission during pre-opening or market opening; algorithm identity/tagging and broker-side monitoring must be supported where the route is classified as algorithmic. Confirm current session windows per instrument and regulator notice.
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

## 6. Mofid rule reconciliation and execution-channel notes

The project owner reports that Mofid permits users to operate custom trading robots without a separate special permit as long as exchange rules are respected. Use this as the current project assumption for the planned UI-first implementation, but preserve the distinctions below:

- Mofid's native Smart Order feature requires a separate electronic agreement according to its public guide; it is not a generic external bot permission.
- Mofid's May 20, 2026 learning page states algorithmic orders require permission. It also describes prohibited order patterns. If this statement covers the proposed custom robot, the applicable permission may be an account-level agreement or broker-side enablement rather than a bespoke written letter. Verify actual account status before live.
- The regulatory algorithm requirements document (version 4.0, hosted copy of the official text) includes limit-only orders, no HFT, no hidden/two-part orders, at least one second between create/modify/delete, algorithm IDs and tags, no pre-opening/opening submission, and broker monitoring/contract controls. Do not implement any order behavior that violates these controls.

Sources to keep under review:
- Mofid Smart Order guide: https://learning.emofid.com/how-to-place-a-smart-order-in-easytrader/
- Mofid trading violations guide (published 20 May 2026): https://learning.emofid.com/transaction-violations/
- Algorithmic trading requirements v4.0 (text copy): https://fliphtml5.com/hthcw/zliw/

## 7. Remaining Mofid technical checks

Request a written response from Mofid support covering:
1. Is there a documented API for retail customers to create, amend and cancel regular orders on TSE/Fara Bourse?
2. If yes, provide official documentation, authentication method, environment/base URL, schemas, rate limits, allowed instrument classes and support/SLA.
3. If no, does Mofid explicitly permit automated EasyTrader browser/UI operation for this account?
4. Is direct use of any browser-observed MTS HTTP endpoint prohibited, unsupported, or permitted? Ask Mofid to identify the approved integration path rather than relying on reverse engineering.
5. Is there a sandbox, test account or safe test procedure?
6. What are the rules for session expiry, OTP/2FA, order throttling, duplicate orders, modification, cancellation and partial fills?

Keep the written response in a private location; do not commit account-specific correspondence or credentials to this public repository.

## 8. Current repository assessment

- `mofid/order_execution.py` already contains order validation, payload construction, order-list reconciliation and a one-shot gateway. Its live flag defaults to false. This is not proof of broker approval.
- The current gateway references browser-observed private MTS routes (`api-mts.orbis.easytrader.ir`). These are not documented official APIs and must not be used by the live path.
- The current visible UI probe already identifies EasyTrader buy/sell ticket controls without clicking final submit. Extend this visible-control path into a separately tested UI adapter; do not convert the private MTS gateway into the production execution channel.
- Mofid's public Smart Order feature is a separate native feature: its published instructions say the customer must accept the “Algorithmic Trading (Smart Orders)” agreement, with order size between 50 million and 20 billion toman, at most one simultaneous buy and one sell per symbol, and support for TSE/Fara shares and listed funds. This feature is not the same thing as our custom ordinary-order UI automation. A low-capital pilot cannot meet its published minimum order value. Source: https://learning.emofid.com/how-to-place-a-smart-order-in-easytrader/
- Mofid's learning page on transaction violations, published 20 May 2026, says algorithmic orders require permission and warns against repeated order creation/deletion/modification. Treat this as a conflicting/current public rule that must be reconciled with the owner's reported support guidance before live release. Source: https://learning.emofid.com/transaction-violations/
- `mofid/order_form_probe.py` inspects buy/sell ticket controls without clicking final submit.
- `mofid/market_routing.py` deliberately blocks fuzzy/ambiguous symbol mappings.
- Existing session workflows are read-only / paper-oriented. Do not add a live scheduled job to the current session supervisor.
- Current public market-data and account snapshot workflows are not an order authorization channel.

## 9. Acceptance criteria before any live release

- Reconcile the owner's reported Mofid permission with the account's actual agreements/feature flags and the current published Mofid rules.
- Versioned visible-UI adapter using supported page controls only; no undocumented HTTP order submission.
- Tests for every risk gate, tick/lot/price-band rule, all instrument classes in scope, and stale/unknown data.
- Tests for duplicate prevention, timeout ambiguity, rejected order, delayed order visibility, partial fill, full fill, cancel, amend and reconciliation.
- End-to-end test proving no order is submitted when any single gate is false.
- Secret scanning and log redaction tests; no tokens, credentials, personal account identifiers or balances in public logs.
- Manual kill-switch drill and recovery runbook.
- Dry-run/paper evidence and explicit account-owner sign-off.
