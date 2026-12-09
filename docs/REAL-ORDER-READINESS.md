# Real Order Readiness — Mofid

Status: DESIGN / LIVE LOCKED
Branch: feat/real-order-readiness
Scope: all eligible listed instruments on Tehran Stock Exchange and Iran Fara Bourse, subject to broker route support and instrument-level checks.

## 1. Non-negotiable release gate

The project owner reports that Mofid permits customer-operated trading robots without a separate special permit, provided exchange rules are followed. The engineering plan therefore proceeds UI-first and does not wait for a generic public API.

Before live execution, still verify the account's current Mofid terms/feature status and the exact supported UI route. Mofid's public materials contain distinctions between its native Smart Order feature and generic algorithmic activity; those distinctions and the regulatory controls are captured in section 6.

The account owner must separately enable a deployment-time live-trading switch after reviewing the exact execution behavior and tested risk policy. A public/community reverse-engineered endpoint, captured browser traffic, undocumented MTS route, or possession of login credentials is NOT an official API.

Until the visible-UI adapter, account/route checks, rule gates, reconciliation tests and live switch pass release tests, all execution paths remain dry-run/paper only. Do not set `live_enabled=True`, add a live secret, or dispatch a live order workflow.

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
5. Policy gate checks account status, permitted route, regulatory limits and live deployment switches.
6. Visible EasyTrader UI adapter prepares and submits at most one order through the supported order form.
7. UI/order reconciler verifies accepted/rejected/partial/filled/cancelled/unknown status from the broker-visible order list; ambiguous outcomes block all retries.
8. Immutable audit record stores intent ID, broker order ID (if any), timestamps, decision codes and sanitized outcome. Never store bearer tokens or raw account payloads.

Execution channel is UI-first:
- EasyTraderUiAdapter: primary custom-bot route; use visible, supported browser controls (symbol search, ticket, price/quantity fields, submit control, order list). Stop on unexpected screens, challenges, missing controls or any uncertainty.
- OfficialApiAdapter: use only if Mofid later publishes a supported API with its documentation and contract.
- No undocumented private HTTP endpoint may be used for production order submission or described as an “official API”.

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
C. UI integration rehearsal: browser-only dry-run with real account login, populate fields and verify the draft, but do not click final submit.
D. Tiny live pilot: only after every rule gate and reconciliation test passes, the account/route status is checked, a separate live switch is enabled and the account owner has confirmed the pilot limits.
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

The owner-provided Mofid guidance is the working premise; do not block UI-first implementation waiting for a bespoke permission letter. Engineering checks still required:
1. Inspect the active account's visible EasyTrader agreement/feature notices and record which order functionality is enabled.
2. Verify visible order-ticket support for each instrument class to be included in the live universe.
3. Verify current session windows, order limits, tick/lot rules, order list behavior, partial fills, cancel/modify workflow and any on-screen warnings.
4. If the account's current UI/contract contradicts the owner's guidance or shows an additional agreement requirement, stop that route and reconcile the discrepancy before live use.

Do not attempt to bypass OTP/2FA or security challenges. Keep any account-specific support response or contract in a private location; do not commit credentials or personal account records to this public repository.

## 8. Current repository assessment

- `mofid/order_execution.py` contains deterministic pre-trade checks and payload construction. Its legacy MTS HTTP live-submit path has now been hard-locked even when its old `live_enabled` flag is true.
- The current gateway references browser-observed private MTS routes (`api-mts.orbis.easytrader.ir`). These are not documented official APIs and must not be used by the live path.
- `mofid/order_form_probe.py` identifies visible buy/sell ticket controls. `mofid/ui_order_execution.py` now selects the exact symbol, populates price/quantity and verifies the visible form, but deliberately does not click final submit. This is the first UI integration stage, not a live execution adapter yet.
- Mofid's public Smart Order feature is a separate native feature: its published instructions say the customer must accept the “Algorithmic Trading (Smart Orders)” agreement, with order size between 50 million and 20 billion toman, at most one simultaneous buy and one sell per symbol, and support for TSE/Fara shares and listed funds. This feature is not the same thing as our custom ordinary-order UI automation. A low-capital pilot cannot meet its published minimum order value. Source: https://learning.emofid.com/how-to-place-a-smart-order-in-easytrader/
- Mofid's learning page on transaction violations, published 20 May 2026, says algorithmic orders require permission and warns against repeated order creation/deletion/modification. Treat this as a conflicting/current public rule that must be reconciled with the owner's reported support guidance before live release. Source: https://learning.emofid.com/transaction-violations/
- `mofid/order_form_probe.py` inspects buy/sell ticket controls without clicking final submit.
- `mofid/ui_order_execution.py` selects an exact symbol and populates/validates price and quantity in the visible UI. It deliberately does not click final submit.
- `mofid/ui_order_reconciliation.py` opens only a visible order-list navigation item, parses the order table in memory and fails closed on unknown status, side, schema, duplicate ID or unmapped ticker. It never clicks modify/cancel.
- `mofid/market_routing.py` blocks fuzzy/ambiguous symbol mappings and requires same-day, fresh TSETMC event time before adding a symbol to the quote universe.
- `mofid/broker_market_feed.py` uploads allowlisted public quotes using a fresh, one-time GitHub OIDC token.
- Cloudflare Worker `mofid-broker-market-feed` accepts OIDC-authenticated quote batches, stores per-symbol event freshness in D1, and exposes read-only `/health`, `/latest`, `/universe` and `/history` endpoints. It contains no account or order route.
- The Tehran session runner now maps up to 300 high-turnover TSETMC symbols to unique active Mofid ISINs, rotates 100 quotes per minute and uploads only rows whose source event is still within the 240-second freshness limit. The current strategy watchlist remains explicitly heuristic and not backtest-validated.
- The daily scanner and historical research use the persisted same-session broker crosswalk only to discover current ticker/ISIN mappings; performance inputs still come from dated TSETMC daily/tick histories.
- The broker quote D1 table is currently empty pending the first successful in-session run of the revised main-branch workflow. The Cloudflare Worker and D1 schema are deployed; live ingestion is not yet demonstrated.
- Existing session workflows remain read-only / paper-oriented. No live order submit workflow is enabled.
- Current public market-data and account snapshot workflows are not an order authorization channel.

## 9. Acceptance criteria before any live release

- Account's active UI/contract route checked against the owner's reported Mofid guidance and published rules.
- Versioned visible-UI adapter using supported page controls only; no undocumented HTTP order submission.
- Tests for every risk gate, tick/lot/price-band rule, all instrument classes in scope, and stale/unknown data.
- Tests for duplicate prevention, timeout ambiguity, rejected order, delayed order visibility, partial fill, full fill, cancel, amend and reconciliation.
- End-to-end test proving no order is submitted when any single gate is false.
- Secret scanning and log redaction tests; no tokens, credentials, personal account identifiers or balances in public logs.
- Manual kill-switch drill and recovery runbook.
- Dry-run/paper evidence and explicit account-owner sign-off.


## 10. سه فرصت برتر و سفارش آفلاین منقضی‌شونده

- گزارش روزانه حداکثر سه مورد را فقط از میان نامزدهای `paper_eligible` و با رژیم `BULL` یا `NEUTRAL`، تاریخچهٔ کافی، بازده هدف خالص مثبت و نسبت سود به زیان حداقل ۱٫۲۵ مرتب می‌کند. فهرست می‌تواند خالی یا کوچک‌تر از سه باشد؛ تعداد معامله هدف عملیاتی نیست.
- رتبه‌بندی با `target_net_pct × min(R:R, 5)` انجام می‌شود و صرفاً معیار اولویت است، نه احتمال برد، پیش‌بینی کالیبره‌شده یا مجوز سفارش.
- `mofid/offline_order_review.py` یک موتور تصمیم خالص و بدون اثر جانبی است. پیش از بازگشایی، سفارش فعال در صورت پایان اعتبار، بی‌اعتبارشدن فرضیه، ازبین‌رفتن لبهٔ خالص، کهنگی قیمت یا خروج قیمت از باند، به `CANCEL_BEFORE_OPEN` علامت می‌خورد. وضعیت نامعلوم، پرشدن جزئی، دادهٔ ناقص یا رسیدن زمان بازگشایی به `RECONCILE_REQUIRED` می‌رود تا از لغو سفارش انجام‌شده جلوگیری شود.
- تصمیم `CANCEL_BEFORE_OPEN` به معنی لغو واقعی نیست. آداپتر UI برای لغو و تطبیق نهایی با دفتر سفارش هنوز پیاده‌سازی/تأیید نشده است. در نتیجه policy انتشار زنده برای کانال آفلاین، تا ثبت اثبات جداگانهٔ `offline_cancel_adapter_verified` و `preopen_revalidation_verified` را رد می‌کند.
- سقف ریسک با Paper و آماده‌سازی سفارش یکسان شد: ۰٫۵٪ ریسک هر معامله، ۱٫۵٪ زیان روزانه، ۲۰٪ افت کل، ذخیرهٔ نقد ۱۵٪، حداکثر اندازهٔ موقعیت ۳۵٪، مواجههٔ کل ۷۰٪، دو موقعیت هم‌زمان و دو خرید جدید در روز. خروج/فروش برای کاهش ریسک با سقف خرید جدید متوقف نمی‌شود.
- این تغییرات صرفاً shortlist، سیاست پیش‌گشایش و تست‌های ایمنی را اضافه می‌کنند. آن‌ها قفل معاملهٔ واقعی را باز نمی‌کنند و جایگزین آزمون خارج از نمونه، اتصال حساب و تأیید چرخهٔ سفارش/لغو نیستند.


## 11. Persistent intraday history for opportunity scanning

- The public Worker endpoint `/opportunity-history` returns up to 300 ISINs and 40 samples per instrument over six hours, using only public quote data.
- `mofid/opportunity_scan.py` replays the time series by capture timestamp into the 1h/2h/4h engine; baselines survive Actions runner restarts. Scan runs after Tehran market ingestion and emits a seven-day JSON artifact.
- Minimum sample, breadth and quote-freshness checks are preserved. Missing, stale, out-of-session or thin data produces an empty shortlist.
- Candidates remain `NOT_BACKTEST_VALIDATED` and `execution_authorized=false`; this report cannot place orders or enable live execution.
