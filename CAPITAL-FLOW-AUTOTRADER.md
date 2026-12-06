# Capital-Flow / Smart-Money Autotrader

## Trading thesis
The bot does not need to trade every session. It should hold cash or a low-risk parking instrument until there is sustained, cross-checked evidence that capital is accumulating in a liquid, tradable asset. It should reduce or exit when that evidence reverses. Frequency is not a target; positive net expectancy after fees, slippage and drawdown is the target.

## Evidence used
1. Bulk TSETMC market watch joined to ClientTypeAll by instrument code.
2. Real and legal buyer/seller net traded volume and investor counts.
3. Estimated net money = net volume × that instrument's market VWAP when exact Rial values are absent. Such values are estimates, never exact flows.
4. Five-level public bid/ask book imbalance and price relative to VWAP.
5. Price confirmation, turnover and market-wide freshness.
6. Asset-class aggregates to spot rotation across equities, gold/silver funds, fixed-income instruments, funds and commodities.

A legal net buy alone is not "smart money". The engine needs multiple independent confirmations. A signal becomes sustained only after at least two of the last three complete, fresh snapshots; stale or incomplete snapshots reset the evidence. A symbol that fails liquidity or data-quality filters cannot keep an earlier accumulation confirmation.

## Candidate routing
TSETMC tickers are connected to the Mofid catalogue by exact normalized Persian ticker name only. No fuzzy matching is allowed. A candidate is routable only when one unique, active Mofid catalogue row supplies its ISIN. Missing, inactive or ambiguous names are excluded.

## Entry gates
- Current market session is confirmed open for the exact instrument/market.
- TSETMC market and investor-flow snapshots are both fresh (latest event time no more than 240 seconds old).
- Sustained accumulation is present, with positive flow and price/VWAP confirmation.
- The broker symbol is uniquely mapped and active.
- Current Mofid quote, daily price band, lot limits and symbol-specific commission are available.
- Account buying power, existing positions and open orders are read from the broker.
- Order quantity is sized against a 0.5% equity risk budget and a 15% uncommitted cash reserve.
- Single-position cap 35%, gross exposure cap 70%, daily-loss stop 1.5%, peak drawdown stop 20%.
- The final order is above the broker's minimum notional.
- Same-symbol/same-side open or uncertain orders block a duplicate submission.

If any mandatory item is missing, the outcome is NO TRADE.

## Exit gates
- Sustained distribution in the held instrument (not merely one legal sell snapshot).
- Price invalidation / protective stop derived from a verified price-history measure.
- Instrument suspension, loss of liquidity or an unverified broker holding/available quantity.
- Reduce risk first if account-level loss circuit breakers trigger.

A sell may not exceed verified free holdings after subtracting open sell orders. The broker's portfolio field asset is not assumed to be the sellable quantity until it is reconciled with the visible portfolio table or an explicit sellable-quantity field.

## Order execution
The Mofid MTS adapter supports read-only preflight for cash, portfolio and order list, builds buy/sell payloads, and has a one-shot submit/reconcile path. It does not retry an uncertain create. A successful HTTP/OMS response is not a fill: the order id must appear in the broker's order list; fills must then be read from executed quantities/trades. A confirmed order is not yet a completed trade.

## Current live-trading lock
LIVE_ORDERS_ENABLED remains false. The smart-money feed and order adapter are implemented, but actual automatic execution is not yet approved by the program because these live checks still need a market-open run:
- fresh daytime market-watch / ClientTypeAll join,
- exact active Mofid ISIN mapping coverage,
- visible portfolio table vs /assetmodule/api/performance asset quantity reconciliation,
- account buying-power field reconciliation against the Mofid UI,
- current quote / commission / price-band correctness,
- one test submission and independent order-list/fill reconciliation in a controlled, minimal-risk run.

Do not bypass any of these gates to force a trade. No position is better than an unverified or duplicated order.
