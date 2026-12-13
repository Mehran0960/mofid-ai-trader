# Tehran fund portfolio benchmark — research only

Created: 2026-12-13  
Branch: `research/tehran-fund-portfolio-benchmark`

## Purpose

This branch stores the 12-fund allocation supplied in the user's screenshot as a **shadow benchmark** against the Mofid strategy. It is not deployed, does not submit orders, and does not change any broker account or existing portfolio.

## Two portfolios to compare

- **Original screenshot allocation:** 12 holdings, weights total 100%.
- **Risk-control review variant:** removes the 5% Sanam position and moves those 5 percentage points to Pasargad, taking fixed-income from 15% to 20%. This is only a comparison candidate; it is not a proven optimal allocation or an instruction to trade.

The machine-readable weights are in `config/benchmarks/tehran-fund-portfolio-2026-12-13.json`.

## Why compare both

1. The FOF positions (Khosheh, Tameshk and Sanam) hold other funds, so the 12 line items are not 12 independent risk exposures.
2. Available portfolio disclosures show underlying equity, gold and leveraged-fund exposure inside the FOF layer. A full look-through by date is still incomplete.
3. At least some direct holdings have individually experienced one-year drawdowns above 20%; those individual drawdowns are not the drawdown of the blended portfolio.
4. A risk-control variant is therefore worth testing, but it must be compared on the same aligned daily NAV series and costs.

## Research findings and data limitations

- The original weights add to 100%.
- As of reports around 1405/09/16–1405/09/22, the source pages report meaningful differences across funds: equity, gold, fixed-income, silver, energy/commodity, agriculture and real-estate exposure.
- Reported individual one-year maximum drawdowns include approximately -25.51% for Ayar, -38.56% for Firoozeh and -41.64% for Noghraan in the cited provider's NAV series. These must not be added or averaged to infer portfolio maximum drawdown.
- For Pasargad, a 1405/09/20 holdings snapshot showed approximately 44.82% bonds and 42.74% cash/bank deposits, with a small equity/commodity allocation; it is not pure cash.
- The latest Mofid read-only ingestion attempt on 2026-12-13 returned 3,126 TSETMC market-watch rows but zero rows marked for the current Tehran trading date. The ingest result was `NO_FRESH_MAPPED_QUOTES`, with zero eligible quotes and zero persistent history rows. The official TSE gateway probes from the GitHub runner returned network errors. Therefore a valid portfolio-vs-bot backtest is currently blocked by data quality.

## Required acceptance gate before ranking the portfolio against Mofid

- Daily adjusted NAV series for all holdings, with corporate actions and distributions accounted for.
- A common date range; no silent interpolation of missing fund observations.
- Two transparent simulations: buy-and-hold and periodic (quarterly) rebalancing.
- Costs: brokerage, exchange fees, spread, premium/discount to NAV, turnover and market impact.
- Same start capital and same dates for the portfolio and the Mofid paper strategy.
- Report cumulative and annualized net returns, maximum drawdown, volatility, Sharpe/Sortino, turnover and liquidity capacity.
- Out-of-sample period separated from any parameter/weight selection period.

## Safety boundary

`live_orders_enabled=false`. This benchmark is data and research only. It must not be used to authorize a real order or to silently change user holdings.
