# Overnight smart-flow and cross-asset research

## Why the market does not need to be open

The live ClientType/GetClientType/{insCode}/1/0 route is a same-day snapshot and can be empty outside market hours. TSETMC also exposes historical client-type data by instrument and trade date through:

- /api/ClientType/GetClientTypeHistory/{insCode}/{DEven}
- /api/ClientType/GetClientTypeHistory/{insCode}

The first route can be queried after a completed session. The bot should use the last completed Tehran session, not zeros returned by the live snapshot after the close. Historical records are not necessarily intraday updates; their timestamps and trade dates must be checked.

## Three separate evidence layers

1. **Global drivers:** precious metals, energy, base metals, agriculture, global equity risk appetite, dollar index, global yields and freight where relevant.
2. **Iran transmission:** free-market USD/IRR, official/export settlement rates, domestic input prices, energy tariffs, interest-rate auctions, export restrictions, pricing directives, supply interruptions and policy announcements.
3. **Tehran confirmation:** daily real/legal flow history, local turnover, price relative to VWAP and NAV, fund premium/discount, sector breadth and the next-session order book.

A global move is an input, not an instruction. For a gold fund, the first approximation is not simply "gold up = buy tomorrow". The effective local driver is a combination of USD gold, the relevant USD/IRR rate, local coin/gold basis, fund NAV and the market price premium/discount. An adverse move in the currency or a contraction in the local premium can offset the global gold move.

## Cross-asset model

mofid/intermarket.py currently provides a candidate global symbol catalogue, sector-driver hypotheses, lagged beta/correlation estimation and a transparent research-bias calculation. Candidate global symbols are mapped to a Yahoo Finance chart interface that is unofficial and may change, be delayed, rate-limit or become inaccessible. It has not yet been validated from the GitHub runner. It must never silently replace missing data with cached or stale prices.

The fitted relationship for each driver is re-estimated on rolling historical windows. The model tests zero-, one-, two- and three-session lags using only global prices known before the Tehran session. The model must select lags using a development/validation period and report a separate untouched test period. Correlation is time-varying; it is not causal proof. Driver sets that do not demonstrate stable out-of-sample improvement are removed.

The output is a directional bias and estimated contribution, not a probability. Probability output is prohibited until a calibration stage has been validated out of sample (for example, Brier score/reliability bins). No driver-only score can create an order.

## Coverage map to validate

- Gold/silver funds: global spot/futures price, USD/IRR, local coin/gold premium, fund NAV and premium/discount.
- Petrochemicals/refineries: benchmark product/crude prices, gas/feedstock costs, USD/IRR, export restrictions and domestic pricing formulas.
- Copper/aluminum/steel/mining: global benchmark prices, ore inputs, energy costs, USD/IRR, export tariffs and domestic pricing.
- Agriculture/food: grains/oilseeds/sugar, imported-input currency, local price controls and crop/export policy. Producer and processor exposures may have opposite signs.
- Automotive/parts: USD/IRR, steel/copper/polymer costs, regulated sale prices, import policy and demand.
- Pharmaceuticals: imported active ingredients, USD/IRR, regulated drug prices, reimbursement and receivables.
- Cement/construction: gas/electricity tariffs, domestic construction demand, clinker/cement export pricing and logistics.
- Banks: domestic yield curve, credit growth/quality, FX exposure, regulatory policy and capital adequacy.
- Fixed-income funds/bonds: domestic yield curve, duration, credit spread, liquidity and distributions.
- Real-estate funds: domestic yields, rent/occupancy, construction costs, asset appraisals and liquidity.
- Technology/telecom: USD/IRR, imported hardware, domestic demand and regulation.
- Shipping/logistics: freight indices, bunker fuel, trade routes and restrictions.
- Commodity/energy/derivative instruments: a separate pricing, contract-expiry, margin and order-routing model. They are monitored separately until the cash-equity order path is independently verified.

The mapping is not a fixed coefficient table. Each issuer's audited statements, export share, input mix, debt, pricing regime and sector classification must determine its driver exposures. If the metadata or an essential local driver is missing, the cross-asset component stays unconfirmed rather than guessing.

## Overnight workflow and order intent

After every completed Tehran session:

1. Read the last completed date and the daily price/turnover snapshot.
2. Sample liquid instruments by asset class; fetch that date's historical ClientType rows.
3. Update the rolling 3/5/20-session real/legal-flow history and class-level rotation.
4. Fetch only completed global daily bars and local macro inputs available before the next Tehran open.
5. Re-estimate relationships on the prescribed rolling window, score every mapped listed instrument, and write a ranked watchlist with data provenance and missing drivers.
6. Produce proposed limit prices, sizing, stop levels, expiry and cancellation conditions as **queued order intents**.

At the next Tehran session, a queued intent must be revalidated against fresh price bands, symbol status, opening gap, current order book, current cash/available holdings, existing orders, fees, lot limits and portfolio risk. An offline/conditional request may be registered outside market hours only where the broker's actual UI/API supports that exact request type. Registration is not an execution or fill.

The current Mofid order gateway remains session-gated and live-disabled. It must not be bypassed by treating a queued intent as a broker order. The public Mofid notice located during this research explicitly documents 24-hour offline IPO request submission; it does not establish that the same API supports arbitrary regular buy/sell orders. The user's observed regular offline-order workflow should be captured from the account UI and validated before automation.

## Promotion gates

- Validate historical ClientType endpoint schema, date semantics and coverage.
- Validate global quote source availability and provider timestamps from the actual scheduled runner.
- Build at least 60 aligned local sessions per relationship; prefer 120+.
- Use walk-forward and a truly untouched out-of-sample period; account for corporate actions, suspensions, price limits, no-fill days, fees and slippage.
- Compare the model to simple baselines (buy-and-hold, local trend-only, flow-only, and no-trade).
- Include all listed categories in discovery, but keep leverage, derivatives and instruments without verified order routing out of live execution.
- Only promote signals with positive net expectancy and acceptable drawdown across multiple market regimes.
- Live broker orders remain disabled until shareable sellable quantity, buying power, order persistence/expiry and fill reconciliation are all verified.

## Current implementation boundary

The repository now includes a scheduled `afterhours-flow-scan` workflow (18:15 Tehran, Saturday-Wednesday, after the regular fixed-income and gold sessions close). On schedule or manual dispatch it reads the last market-watch turnover snapshot, retrieves full per-instrument ClientType history with conservative request pacing, and emits a JSON/Markdown report artifact. Push-triggered runs execute tests only; they do not fan out market-data requests.

This first scheduled collection is still a source-validation stage. The first live run from the GitHub-hosted runner has not yet completed, and community endpoint notes warn that TSETMC's CDN may be geo-restricted outside Iran. A green unit-test run proves parser/logic correctness, not public-source availability. Do not call the after-hours monitor operational until the report shows adequate history-request coverage across the asset classes.

Operational update (7 December 2026): the scheduled cross-asset Worker has completed two consecutive successful 15/15-symbol runs, storing 30 quote snapshots and 2,008 daily bars across 4 instruments (502 bars each). This is still a narrow source-validation result, not a usable forecast feed: the driver universe is small and the news table remains empty. Iranian macro/local transmission series are still not fetched in production. `mofid/intermarket.py` remains research infrastructure, not a validated live forecast. The flow watchlist and cross-market bias are not yet integrated into the persistent paper ledger or a queued order-intent engine. The read-only Mofid quote Worker is public on `workers.dev`; it currently has no broker snapshots until a valid market-session runner sends the first batch. Its new native catalogue fallback collects broker quotes without TSETMC identity, but those rows remain excluded from historical crosswalks, smart-money joins and strategy signals.

Mofid's offline order capability observed in the user's account can be used as the intended registration mode, but the precise browser/API request contract, order validity, cancellation and fill reconciliation still need to be captured and tested. The existing broker gateway remains session-gated and `LIVE_ORDERS_ENABLED` remains off. No real or offline broker order is submitted by this workflow. The current-day live flow monitor remains unchanged.
