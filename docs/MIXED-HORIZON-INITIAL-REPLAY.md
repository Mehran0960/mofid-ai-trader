# Initial broker-snapshot replay — 31 December 2026

Status: **exploratory only; not a profitability claim and not a live-trading release**.

## Data

The replay used the broker-native broker_market_snapshots store, not TSETMC-crosswalk rows:

- Four trading dates: 27–30 December 2026.
- 3,436 rows with positive best bid/ask and observed spread no greater than 1.0%.
- 90 distinct instruments across 206 sampled timestamp slots.
- Snapshots are sparse, with a median of 18 observations per instrument-day in the eligible sample. The observations are not a complete tick stream; extrema and fills between samples are unknown.

## Rule replay

The preliminary replay used a hypothetical 30,000,000 IRR account, 10,000,000 IRR target notional, 2.0% intraday threshold, 3.0% multi-session threshold, 5.0% adverse exit guard, 0.25% minimum net cycle edge, 15 bps slippage per side, buy fee 0.3712%, sell fee 0.8812%, spread ceiling 1.0%, 15% cash reserve, 35% single-position cap, 70% gross-exposure cap, and 5,000,000 IRR minimum online buy notional. Entries were priced at observed ask plus assumed slippage; exits at observed bid less assumed slippage.

Result: **zero entries, zero exits and zero completed paper trades**. No return, win rate, expectancy, or profit factor can be inferred from this sample.

A separate descriptive range check over 134 instrument-days with at least six observations found no sampled intraday high-low range reaching 2.0%; the largest observed range relative to the first sample was 1.5%. Sparse observations can miss intervening extremes, so this is not evidence that no market opportunities occurred.

## Interpretation

- Do not lower thresholds below plausible transaction costs just to manufacture trade activity.
- No live order is authorised by this report.
- Collect a denser, fresh same-session quote history and forward-paper-test multiple market regimes before considering promotion.
- Account state and broker order reconciliation remain separate execution gates. The active offline-order list currently contains one row without a confirmed cumulative fill quantity; it must block any new order for that ISIN until the broker reports a reconciled terminal state.
