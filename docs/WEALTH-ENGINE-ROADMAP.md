# Wealth Engine — execution roadmap

**Owner objective:** build a durable, low-maintenance system that compounds capital and reduces dependence on physical work. The objective is risk-adjusted, repeatable net wealth creation—not activity, trade count, leverage, or impressive-looking dashboards.

**Architecture decision:** one shared, read-only market-intelligence and opportunity-research layer; separate venue-native data, account, risk, and execution adapters. Mofid and Tabdeal remain independent execution venues. No cross-venue price, balance, order, or permission may be assumed interchangeable.

**Safety baseline:** live order submission remains disabled. No transfer, leverage change, account mutation, or production schedule change is authorized by this roadmap. A green workflow or a candidate signal is not proof of profitability.

## 1. Shared opportunity record

Every candidate produced by any market adapter should be normalised into a versioned research record with, at minimum:

- `schema_version`, `candidate_id`, `observed_at_utc`, `venue`, `market`, `instrument_id`, `quote_currency`.
- `source_evidence[]`: source/publisher, source tier, original URL or native record ID, event time, capture time, freshness, corroboration group, and raw-evidence hash.
- `market_state`: session state, price timestamp, liquidity/turnover, spread, depth quality, volatility/regime and data-quality flags.
- `flow_evidence`: observed metric, unit, window, coverage, sample size, direction, and limitations. Never label an unverified proxy as confirmed institutional activity.
- `thesis`: direction, horizon, catalyst, supporting evidence, counter-evidence, invalidation condition, and explicit unknowns.
- `evaluation`: estimated gross edge, fees, spread, slippage, funding/borrow costs where applicable, net edge, holding-time estimate, and benchmark.
- `risk`: proposed risk budget, stop/invalidation logic, liquidity exit constraints, correlation/concentration impact, and reason to reject.
- `decision`: `WATCH`, `PAPER_ELIGIBLE`, `REJECT`, or `INSUFFICIENT_DATA`; never a broker order instruction.

The shared layer may rank research candidates. Only a venue adapter can determine whether its own instrument is tradable, whether its own account is entitled and funded, what its actual costs are, and whether an order could be safely executed.

## 2. Opportunity research pipeline

1. **Collect:** timestamped primary-source market data, economic releases, official announcements, credible news, and venue-native trades/order-book data.
2. **Validate:** reject stale, incomplete, duplicated, mis-timestamped, or poorly corroborated inputs. Preserve source lineage and units.
3. **Detect:** identify regime shifts, abnormal volume/turnover, breadth divergence, volatility expansion, liquidity rotation, and sustained flow proxies.
4. **Explain:** separate the observed event from interpretation and from the market's actual price response. Correlation is not causation.
5. **Rank:** compare net expected edge, evidence quality, freshness, liquidity, drawdown risk, correlation, capital lock-up time, and execution feasibility. A no-trade result is valid.
6. **Test:** use point-in-time historical data, realistic costs, walk-forward validation, an untouched final holdout, and forward paper trading.
7. **Review:** publish a concise evidence report with rejected candidates and failure reasons, not just selected winners.

## 3. Market-specific responsibilities

- **Mofid / Iran listed markets:** repair and independently verify fresh local market snapshots and current-session flow coverage first. Keep instrument eligibility, price limits, fees, settlement, account state, and order lifecycle inside the Mofid adapter.
- **Tabdeal / Spot and Professional-FAPI research:** verify rolling state restoration, market-data sequence/book semantics, quote-currency comparability (including the USDT/IRT bridge), account entitlements, funding/collateral and actual account costs. Public market coverage does not prove account permission or order readiness.
- **Cross-asset context:** use global rates, FX, precious metals, energy, equity indices, volatility and crypto as explanatory context. External reference prices/news must never be substituted for executable venue prices.
- **Additional asset classes:** add only when there is a reliable, lawful, affordable data source and a clearly specified custody, liquidity, access, and execution path. Do not expand coverage merely to make the dashboard look comprehensive.

## 4. Promotion gates

A candidate may move through these states only in order:

1. `WATCH`: evidence is interesting but may be incomplete.
2. `PAPER_ELIGIBLE`: fresh, sufficiently covered data; explicit thesis and invalidation; instrument liquidity and costs modelled.
3. `HISTORICALLY_VALIDATED`: walk-forward and untouched holdout results are positive net of conservative costs, with adequate sample size and no material leakage/survivorship flaw.
4. `FORWARD_PAPER_VALIDATED`: prospective paper results reproduce the edge across multiple market conditions and realistic fills.
5. `LIVE_REVIEW_REQUIRED`: strategy, venue adapter, account entitlements, order lifecycle (submit/ack/fill/partial fill/cancel/reject/reconcile), kill switch, and operational monitoring have each passed independent review.

Reaching a gate does not automatically enable the next one. Live trading requires a separate explicit owner decision after the evidence is presented. No leverage escalation is implied.

## 5. Required performance reporting

Report by venue, asset class, strategy family, and holding horizon:

- Net return after all costs versus cash and an appropriate benchmark.
- Expectancy, win/loss size, profit factor, turnover and holding-time distribution.
- Maximum drawdown, recovery duration, volatility and tail loss.
- Fill rate, rejected/partial/cancelled orders in paper simulation, spread and slippage assumptions.
- Signal coverage, stale-data rate, missingness, source diversity and false-positive/rejection reasons.
- Sample size and confidence/uncertainty. Do not present an uncalibrated score as a probability of profit.

Small capital makes fees, minimum order sizes, spread, and liquidity constraints especially important. Optimise for capital efficiency and survival, not headline percentage returns from tiny samples.

## 6. Prioritised execution backlog

### P0 — restore trustworthy evidence
- Diagnose and repair Mofid current-session snapshot freshness and TSETMC fallback behaviour; prove fresh row coverage during an actual open session.
- Confirm Tabdeal cross-run rolling-state restoration, depth-stream sequence semantics, bridge freshness, and account-specific cost assumptions.
- Compare both venues using the same timestamped diagnostic report: coverage, stale/missing data, candidate counts, net markouts, paper fills, and failure reasons.

### P1 — make the common research contract real
- Implement and test the versioned shared opportunity record above.
- Add contract tests and schema-version compatibility checks to both repositories.
- Preserve venue-native raw evidence and ledgers; normalisation must not erase source records.

### P2 — measure whether any edge exists
- Run point-in-time, walk-forward, cost-aware research by strategy family and horizon.
- Keep a final holdout untouched until one candidate family is selected.
- Forward-test selected candidates in paper mode; report zero candidates honestly rather than weakening filters.

### P3 — controlled expansion
- Add new markets only after data, legal access, liquidity, custody, and cost checks.
- Review live execution readiness separately for each venue; default remains no live orders.

## 7. Immediate operating rules

- Do not disable, merge, or move existing Cron/Workers as a shortcut. First map actual deployed schedules and resource usage.
- Avoid duplicate global polling across repositories; consumers should reuse the shared read-only service.
- Do not add paid APIs, a VPS, or Make.com without an explicit cost/benefit case and owner approval.
- Never put credentials, account snapshots, private balances, or tokens in public repository files, issues, logs, or artifacts.
- Record each operational change with date, evidence, commit/run reference, and rollback path.
