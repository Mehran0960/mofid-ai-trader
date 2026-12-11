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


## Event-impact intelligence (shared macro layer)

Political, military, regulatory, monetary, fiscal, trade, sanctions, energy, natural-disaster and major corporate events are first-class research inputs. The event engine must estimate conditional market impact, not merely classify headlines as positive or negative.

### Event record

Persist a normalized, versioned event record containing:
- unique event ID; event type/subtype; entities, countries and affected sectors/assets;
- first-known, publication, event-occurrence and ingestion timestamps (kept distinct);
- source provenance, source reliability, corroboration count and freshness;
- status: rumour, scheduled, developing, confirmed, denied, resolved or superseded;
- novelty/surprise versus consensus and what was already priced in;
- scenario tree with probability ranges and explicit uncertainty, never false precision;
- expected transmission channels, candidate instruments, direction hypotheses and horizons;
- observed pre/post-event market moves, benchmark-relative abnormal returns and volatility;
- confidence, conflicting evidence, causal caveats and expiry/review time.

Deduplicate syndicated copies and updates of the same event. Preserve revisions; never let a later article leak into an earlier historical decision.

### Impact workflow

1. Detect and corroborate the event from multiple independent, time-stamped sources where possible.
2. Resolve whether it is new information, a scheduled event, a rumour or confirmation of an already priced-in outcome.
3. Build a causal transmission map: event -> policy/security/supply-chain/financial conditions -> affected markets -> candidate instruments.
4. Generate competing scenarios (including no material change and adverse reversal), with conditional—not unconditional—direction hypotheses.
5. Measure abnormal returns and volatility over predeclared windows against suitable benchmarks; separate immediate shock, follow-through and reversal.
6. Compare the event with historical analogues, while recording why the analogue may not transfer.
7. Check confounders (rates, dollar, central-bank decisions, other wars, inventory, earnings, liquidity and concurrent headlines).
8. Convert to a trading candidate only if the reaction is not already exhausted, expected net edge survives costs, and independent price/flow confirmation exists.
9. Monitor follow-up developments and invalidate the thesis when assumptions change.

### Example: change of Israeli prime minister (10 December 2026)

Treat the replacement of Benjamin Netanyahu by Gadi Eisenkot as a confirmed political transition, not a generic sentiment headline. Relevant channels include expected regional escalation/de-escalation, sanctions and diplomatic relations, shipping/energy infrastructure risk, Israel country risk and fiscal/security policy. Candidate observation set: Brent/WTI, gold, USD/ILS and Israeli equities/bonds, broad risk proxies, plus locally accessible gold/FX/crypto instruments only as indirect proxies.

Do not assume a universal direction: lower perceived escalation risk can reduce the oil/geopolitical risk premium and safe-haven demand, while coalition fragility, ongoing conflicts or renewed escalation can reverse that move. Measure surprise against the pre-event expectation and compare actual returns/volatility with controls. A same-day oil move must not be attributed to this event alone when other catalysts are active.

### Event signal policy

- Event engine outputs WATCH, RISK_ALERT, SCENARIO_UPDATE or RESEARCH_CANDIDATE; it does not issue orders.
- A RISK_ALERT may tighten risk limits or suppress new entries only through pre-approved deterministic risk policy; it must not autonomously increase leverage or exposure.
- Directional entry requires independent market confirmation and net-of-cost validation.
- Macro/LLM summaries are explanatory metadata, never the sole source of a trade decision.
- If evidence is contradictory, event is already priced in, or attribution is weak, output NO_ACTION with reasons.
