# Capital-Flow / Smart-Money Autotrader

## Trading thesis
The bot follows broad, observable liquidity rotation rather than trying to predict every ticker. It should hold cash or a verified low-risk parking instrument until capital flow, market breadth, price behaviour and instrument liquidity align. It reduces or exits only when distribution and price/market evidence persist. Frequency is not a target; positive net expectancy after commissions, slippage and drawdown is.

"Smart money" is a measurable proxy, not an identity claim. TSETMC real/legal buyer-seller aggregates can indicate the behaviour of larger participants, but do not identify a named fund, broker, person or beneficial owner. A legal net buy alone is not proof of institutional accumulation.

## Live data design
1. Fetch the full TSETMC market-watch snapshot with the five-level public order book.
2. Reject a snapshot unless its event clock is fresh (maximum 240 seconds) and rows are current-session eligible.
3. Build the eligible universe across equities, gold funds, fixed-income instruments/funds, other funds, commodities and energy.
4. Stratify by asset class and select the highest-turnover cross-section. Current default per-snapshot caps are: 60 equities, 15 gold funds, 10 fixed-income instruments, 10 fixed-income funds, 5 other funds, 5 commodity instruments and 5 energy instruments. A cap is a maximum, not a promise that every class will have enough eligible instruments.
5. For each selected instrument, request the current-day TSETMC ClientType/GetClientType/{insCode}/1/0 snapshot. The bulk ClientTypeAll endpoint is research-only because it may represent the last trading day; it is not used by the live capital-flow engine.
6. Join only by exact instrument code. Record request success, join coverage and selected-turnover coverage per asset class. If the total sample is too small, the request success rate is below 60%, joined flow coverage is below 60%, or a class covers less than 40% of its eligible turnover, mark the corresponding output insufficient and do not infer a direction from it.
7. Analyse each instrument using real and legal net volume, investor counts and per-capita buyer/seller power, turnover, estimated VWAP, price confirmation and visible order-book imbalance.

The deployed Cloudflare public-market collector now refreshes the Tehran market-watch snapshot every five minutes. This is a data-sampling cadence, not a trade cadence. The `mofid/session_supervisor.py` authenticated-browser prototype remains in the repository, but no current default-branch workflow schedules it as a continuous session; current-day ClientType flow must therefore not be described as continuously operational until that runner is deliberately reactivated and validated. The intended operating style is event-driven and low-turnover, not tick-by-tick trading.

## Flow calculations and limitations
- If TSETMC supplies exact Rial values, use them. Otherwise estimate each side's Rial-equivalent net flow as net share volume multiplied by the instrument VWAP. Estimated values are never presented as exact cash flow. The legal side is the institutional-behaviour proxy; the real side is a cross-check, not an additive component.
- For each asset class, aggregate sampled turnover, legal net flow as the institutional proxy, real net flow as the counterparty confirmation, each side's net-flow/turnover ratio, the share of instruments with positive/negative legal flow, and accumulation/distribution observations. Real and legal net flows are counterpart sides and are never added together to claim net market cash.
- Classify a group as institutional inflow/outflow only when legal net flow and real counterflow have opposite, corroborating signs, at least three eligible instruments are present, and at least 40% of that class's fresh eligible turnover is covered. Otherwise its state is MIXED, NEUTRAL or INSUFFICIENT_COVERAGE.
- A class direction becomes sustained only after at least two of the last three complete, fresh snapshots. Stale data resets the persistence state. The market-wide state is considered dominant only when at least two asset classes show sustained inflow or outflow; otherwise it remains mixed/unconfirmed.
- A current inflow/outflow in one class is not a recommendation by itself. Price/VWAP confirmation, liquidity, symbol mapping, broker quote and portfolio risk gates remain mandatory.
- The sample is a cross-section, not a census of every instrument's client-type data. A 40% turnover-coverage floor limits but does not eliminate sampling bias. The reports expose coverage so a weak sample cannot masquerade as a market-wide conclusion.

## Candidate routing
TSETMC tickers are connected to the Mofid catalogue by exact normalized Persian ticker name only. No fuzzy matching is allowed. A candidate is routable only when one unique, active Mofid catalogue row supplies its ISIN. Missing, inactive or ambiguous names are excluded.

## Entry gates
- Current market session is confirmed open for the exact instrument/market and the symbol is active.
- Market-watch and current-day per-instrument flow observations are fresh and the minimum sample/coverage gates pass.
- The asset class has sustained inflow (two of the last three snapshots) or is part of a separately validated strategy; one positive snapshot cannot trigger entry.
- Instrument-level accumulation is sustained, with positive flow, price/VWAP confirmation and sufficient turnover.
- The broker symbol is uniquely mapped and active.
- Current Mofid quote, daily price band, lot limits and symbol-specific commission are available.
- Account buying power, existing positions and open orders are read from the broker.
- Order quantity is sized against a 0.5% equity risk budget and a 15% uncommitted cash reserve.
- Single-position cap 35%, gross exposure cap 70%, daily-loss stop 1.5%, peak drawdown stop 20%.
- The final order is above the broker's minimum notional.
- Same-symbol/same-side open or uncertain orders block a duplicate submission.

If any mandatory item is missing, the outcome is NO TRADE.

## Exit gates
- Sustained distribution in the held instrument; not merely one legal sell snapshot.
- Sustained outflow from the asset class may trigger a portfolio-level risk review, but it does not by itself authorise selling every holding.
- Price invalidation / protective stop derived from a verified price-history measure.
- Instrument suspension, loss of liquidity or an unverified broker holding/available quantity.
- Reduce risk first if account-level loss circuit breakers trigger.

A sell may not exceed verified free holdings after subtracting open sell orders. The broker's portfolio field asset is not assumed to be the sellable quantity until it is reconciled with the visible portfolio table or an explicit sellable-quantity field.

## Session reports
The live session appends only non-sensitive, market-wide and asset-class aggregates to reports/capital-flow-session.jsonl. The session workflow uploads that file as a 90-day GitHub Actions artifact when one exists. It does not write private account balances, holdings, bearer tokens or raw market rows into this report.

## Order execution
The Mofid MTS adapter supports read-only preflight for cash, portfolio and order list, builds buy/sell payloads, and has a one-shot submit/reconcile path. It does not retry an uncertain create. A successful HTTP/OMS response is not a fill: the order id must appear in the broker's order list; fills must then be read from executed quantities/trades. A confirmed order is not yet a completed trade.

## Current live-trading lock
LIVE_ORDERS_ENABLED remains false. The current-day flow sampler and market-wide rotation tracker are implemented and covered by unit tests, but a market-open run is still required to establish:
- that the per-instrument current-day endpoint returns the expected schema and same-session values from the actual GitHub runner;
- stable live request/join success and adequate turnover coverage across asset classes;
- repeatable two-of-three rotation and instrument-level distribution/accumulation signals;
- exact active Mofid ISIN mapping coverage;
- visible portfolio table vs /assetmodule/api/performance sellable-quantity reconciliation;
- account buying-power field reconciliation against the Mofid UI;
- current quote / commission / price-band correctness;
- credible out-of-sample and paper-trading performance after costs and slippage;
- one separately approved, controlled, minimal-risk order submission with independent order-list and fill reconciliation.

Do not bypass any of these gates to force a trade. No position is better than an unverified, duplicated or stale-data-driven order.
