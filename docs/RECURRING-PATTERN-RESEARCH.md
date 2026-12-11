# Recurring Pattern Research Engine

Status: research-only design; this document does not authorize order execution.

## Objective

Find repeatable, economically tradable market behaviours across the Mofid and Tabdeal venues. The engine must discover candidates, measure whether they persist out of sample, and reject patterns that disappear after realistic costs. It is not a chart-pattern naming system and must never turn a discovered coincidence directly into an order.

## Existing capabilities to reuse

- Mofid: regime classification, intermarket context, smart-money / capital-flow analysis, historical flow research, opportunity scans and backtesting.
- Tabdeal: strategy-family tournament, multi-timeframe candle history, market-intelligence / signal-intelligence, FAPI depth and flow observations, and paper ledgers.
- Keep venue adapters separate. Share definitions and evaluation rules, not assumptions about fees, sessions, order books, funding or execution.

## Pattern families

1. **Price/volatility:** volatility compression then expansion; range breakout and retest; failed breakout; trend pullback/reclaim; volatility-adjusted mean reversion.
2. **Volume/order flow:** abnormal volume with price response; absorption (flow imbalance without price progress); persistent bid/ask imbalance; large-participant accumulation/distribution. Mofid estimated legal/real flows must remain labelled estimates.
3. **Cross-market lead/lag:** lead/lag between BTC, ETH, dollar, gold, global risk proxies and locally traded funds/instruments. Estimate lag from timestamped observations; do not hard-code a causal relationship.
4. **Regime-conditioned behaviour:** repeat the same pattern separately in trend, range, high/low volatility, risk-on/off and event windows.
5. **Calendar/event response:** recurring session/time effects and post-event responses, only where timestamps and event calendars are reliable.
6. **Derivatives-specific (Tabdeal Professional):** funding/basis extremes, open-interest changes, liquidation/forced-flow proxies and crowding. Model leverage, maintenance margin, funding and liquidation explicitly; spot rules are not transferable.

## Normalized observation contract

Each observation should carry:
- venue, market, instrument, product type, side and timeframe;
- event time, ingestion time, source and source freshness;
- completed-bar / snapshot identifiers and data-quality flags;
- normalized features and pattern version;
- regime and event context known at that timestamp;
- estimated fee, spread, slippage, funding and market-impact assumptions.

Never use a feature that was not available at the decision timestamp. Incomplete candles, stale books, missing trade tape, uncertain timestamps and estimated flow values must be explicitly flagged and may disqualify a sample.

## Discovery and validation protocol

1. Define a small, versioned hypothesis before mining. Record the expected mechanism, entry trigger, invalidation, holding horizon and target universe.
2. Build features only from point-in-time data. Use completed candles for bar-based signals; use order-book/trade data only with verified timestamps and sequence/recovery semantics.
3. Search a constrained parameter grid. Avoid unconstrained pattern mining across thousands of variants.
4. Split chronologically. Use walk-forward evaluation with purging/embargo around overlapping labels; reserve a final untouched holdout. Never randomly shuffle time-series observations.
5. Correct for multiple testing (for example, false-discovery-rate control) and report how many hypotheses were tried, including rejected ones.
6. Evaluate by instrument and regime, not just pooled results. Require robustness across time windows and, where possible, instruments/venues.
7. Calculate net results after venue-specific fees, spread, slippage, impact, funding, borrow/financing and realistic fill assumptions. Stress costs and delayed entry.
8. Compare against simple baselines and a no-trade benchmark. Include turnover, trade count, expectancy, profit factor, Sharpe/Sortino where meaningful, max drawdown, tail loss, exposure, capacity and stability.
9. Promote only after paper forward testing reproduces the result. A research score or pattern confidence is not a calibrated probability of profit.

## Promotion gates

- **Discovered:** descriptive recurrence only; no trading authority.
- **Research-qualified:** enough independent samples, point-in-time integrity, corrected statistical significance, positive net expectancy in walk-forward and untouched holdout, and no single regime/window dominates.
- **Paper-qualified:** realistic simulated fills and costs; stable forward paper results across a predeclared minimum sample and market regimes.
- **Execution-eligible:** separate venue/product approval, verified fees and account constraints, reliable order lifecycle/reconciliation, risk limits and kill switch. Professional leveraged products require liquidation and funding tests.
- Any material data, fee, strategy or venue change resets the relevant validation.

No fixed minimum sample count is universally valid. Set it before testing based on trade frequency, dependence and statistical power; do not lower it to force a pass.

## Required research output

For every candidate pattern publish:
- hypothesis/version, universe and sample dates;
- total variants tested and corrected significance;
- sample size, independent episodes and regime breakdown;
- gross and net expectancy with cost sensitivity;
- walk-forward and untouched holdout results;
- drawdown/tail risk, turnover and fill assumptions;
- data-quality exclusions and known failure modes;
- status and explicit reasons for rejection or promotion.

## Integration plan

- **Tabdeal:** reuse the strategy-family tournament and historical candle pipeline for bar patterns; connect FAPI flow/depth only after freshness and recovery semantics are verified. Add a separate Professional lane with funding, margin and liquidation economics. Do not route discovery output to live execution.
- **Mofid:** extend the existing regime/intermarket/smart-money research pipeline; keep estimated flow measures distinct from observed trade prints. Evaluate equities and ETFs separately by trading session and liquidity.
- **Shared layer:** align pattern IDs, feature definitions, evaluation reports and versioning. Keep raw venue data, fee schedules, execution adapters and ledgers venue-specific.

## Non-goals and safety

- No AI-generated pattern claims without reproducible numeric evidence.
- No look-ahead, survivorship, stale-data or selection bias.
- No live order, leverage or capital changes from a discovery result.
- No claim of guaranteed, stable or continuous profit. The objective is to reject weak ideas early and retain only evidence-backed candidates.
