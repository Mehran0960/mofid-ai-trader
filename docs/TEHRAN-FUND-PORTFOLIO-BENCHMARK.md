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
2. Available portfolio disclosures show that the FOF layer owns other equity, gold, commodity and fund units. Its look-through changes by reporting month and is not fully reconstructed for one common date.
3. At least some direct holdings have individually experienced one-year drawdowns above 20%; those individual drawdowns are not the drawdown of the blended portfolio. The user's risk-control target is a maximum portfolio drawdown of 20%; this is a hard evaluation threshold, not a guarantee or a promise that this portfolio can satisfy it.
4. A risk-control variant is therefore worth testing, but it must be compared on the same aligned daily adjusted total-return price series and costs.

## Research findings and data limitations

- The original weights add to 100%.
- As of reports around 1405/09/16–1405/09/22, the source pages report meaningful differences across funds: equity, gold, fixed-income, silver, energy/commodity, agriculture and real-estate exposure.
- Reported individual one-year maximum drawdowns include approximately -25.51% for Ayar, -38.56% for Firoozeh and -41.64% for Noghraan in the cited provider's NAV series. These must not be added or averaged to infer portfolio maximum drawdown.
- For Pasargad, a 1405/09/20 holdings snapshot showed approximately 44.82% bonds and 42.74% cash/bank deposits, with a small equity/commodity allocation; it is not pure cash.
- An earlier Mofid read-only attempt on 2026-12-13 returned about 3,126 TSETMC market-watch rows but zero rows marked for the current Tehran trading date. A later retry is recorded in the Latest Mofid data gate section below. The official TSE gateway probes from the GitHub runner returned network errors. Therefore a valid portfolio-vs-bot backtest is currently blocked by data quality.

## Required acceptance gate before ranking the portfolio against Mofid

- Daily adjusted total-return price series for all holdings (listed ETFs: adjusted traded close; non-traded units: adjusted NAV), with corporate actions and distributions accounted for.
- A common date range; no silent interpolation of missing fund observations.
- Two transparent simulations: buy-and-hold and periodic (quarterly) rebalancing.
- Costs: brokerage, exchange fees, spread, premium/discount to NAV, turnover and market impact.
- Same start capital and same dates for the portfolio and the Mofid paper strategy.
- Report cumulative and annualized net returns, maximum drawdown, volatility, Sharpe/Sortino, turnover and liquidity capacity.
- Out-of-sample period separated from any parameter/weight selection period.

## Source register used for this review

These are the public pages read for the fund descriptions, reported returns, NAV/premium and portfolio disclosures. The observation dates differ by source; they are not one synchronized close.

- [Bourseeye: fund market overview and category/benchmark context](https://bourseeye.com/funds) — update around 1405/09/21.
- [Bourseeye: Pasargad](https://bourseeye.com/funds/988) — holdings/NAV report 1405/09/20.
- [Bourseeye: Ayar](https://bourseeye.com/funds/1521) — NAV and risk summary around 1405/09/16.
- [Bourseeye: Atlas](https://bourseeye.com/funds/1516) — NAV, returns and premium around 1405/09/17.
- [Bourseeye: Agas](https://bourseeye.com/funds/1213) — NAV around 1405/09/18.
- [Bourseeye: Firoozeh index fund](https://bourseeye.com/funds/1259) — NAV, risk and return summary around 1405/09/17.
- [Bourseeye: Noghran silver fund](https://bourseeye.com/funds/1290) — NAV, 1-month/3-month returns and 1-year risk statistics around 1405/09/17.
- [Fundbase: Khosheh](https://app.fundbase.ir/funds/خوشه) — FOF classification, underlying holdings and returns around 1405/09/18.
- [Fundbase: Tameshk](https://app.fundbase.ir/funds/تمشک) — FOF classification and returns around 1405/09/18; its underlying allocation is cross-checked against the manager's public portfolio disclosure.
- [Fundbase: Sanam](https://app.fundbase.ir/funds/صنم) — portfolio statement through 1405/08 and returns observed around 1405/09/22.
- [Fundbase: Synergy](https://app.fundbase.ir/funds/سینرژی) — commodity-backed energy exposure and return snapshot around 1405/09/18.
- [Fundbase: Nahal](https://app.fundbase.ir/funds/نهال) — commodity classification, agricultural/metals exposure and returns around 1405/09/18.
- [Algobaaz: Emarat Dey](https://algobaaz.com/symbols/عمارت%20دی) — NAV/premium and trading summary around 1405/09/11.

## Interpretation notes

- The most recent observed date is not identical for every holding. Do not combine these heterogeneous snapshots into a claimed portfolio return.
- Individual-fund maximum drawdown is not the portfolio's maximum drawdown. It depends on aligned daily returns, covariance, rebalance policy and cost assumptions.
- FOF holdings can change monthly. Any look-through exposure calculation must be dated and should use the same reporting month for every FOF.

## Corrected look-through and category review

The image's labels are not complete classifications of the underlying risks:

- **FOF concentration is 25%** of the original portfolio: Khosheh 10%, Tameshk 10%, Sanam 5%. These are not three independent asset classes.
- Khosheh's disclosed Aban 1405 holdings include units of Di Saham, Sahnal, Hamian, Atash and Jam Tala. The exact look-through weights must be taken from the same dated monthly statement before calculating exposure.
- Tameshk's Aban 1405 statement lists Zeytoon 10.80%, Mahour 8.15%, Tadavom 6.18%, Kambyab 5.96%, Ayar 4.32% and Jam Tala 4.15% among its major holdings. At a 10% portfolio weight, the reported 4.32% Tameshk holding in Ayar corresponds to about 0.432 percentage points of indirect Ayar exposure at that statement date.
- Sanam's Aban 1405 top positions include Bidar about 21.5%, Jahesh above 15%, Hamtaraz about 12.3%, Shetab above 11.4%, Palayesh above 11% and Dara Yekom near 11%. This makes its FOF sleeve relatively concentrated; do not assume that its high past return is a stable risk-adjusted result.
- **Nahal is not agriculture-only.** Its Mehr 1405 disclosed mix was saffron 55.23%, copper 17.7%, silver 11.7%, gold 9.32%, zinc 1.81% and rebar 1.07%.
- **Synergy is energy/petroleum commodity exposure**, with disclosed examples including NaftKPD around 34.74% and NaftAPD around 14.33%, plus electricity/gas-related certificates. It should not be described as a generic broad commodity fund.
- Emarat Dey's available short-period return in this review is from Fundai and is an adjusted traded-price return, not the same NAV-return measure used by Fundbase for other funds. Fundai's public terms permit citing its data but prohibit automated/bulk scraping. The one-page figure is therefore kept as a sourced observation only, not a bulk data pipeline.

## Return-snapshot correction

The individual fund figures are stored in `data/benchmarks/tehran-fund-snapshot-2026-12-13.json`. They are deliberately labelled `INDIVIDUAL_FUND_SNAPSHOT_ONLY_NOT_A_PORTFOLIO_BACKTEST`.

The rolling-return windows were captured on different dates (roughly 1405/09/18 to 1405/09/22). Emarat Dey is also on a different provider and price-return basis. The weighted arithmetic contributions in the JSON are **diagnostics only**. They are not a synchronized, realized portfolio return, and they must not be used to say that this portfolio beat Mofid, an index or a competing allocation.

## Backtest implementation and run instructions

The portfolio acceptance target is **maximum drawdown no worse than -20%**. Any variant exceeding that threshold is marked as failing the user's risk constraint even if its raw return is higher. Do not select or promote a variant solely for return if it breaches this limit.

The read-only engine is `research/fund_portfolio_backtest.py`; its tests are in `tests/test_fund_portfolio_backtest.py`.

Required portfolio adjusted-price file:
`data/benchmarks/iran_fund_adjusted_prices_daily.csv`

Required columns:
`date,symbol,adjusted_total_return_per_unit` (adjusted traded close for listed funds; adjusted NAV/total-return price for non-traded funds). Each series must retain a recorded source and valuation basis.

Requirements:
- At least 252 common daily observations across every positive-weight fund.
- Adjusted total-return price per unit: distributions and unit splits already reflected; listed ETF prices and non-traded NAV must not be mixed without a clearly declared and justified basis.
- All required funds must share the same verified date grid; no forward-fill or synthetic values.
- No common-date gap greater than the configured maximum (default 5 calendar days).
- Both original and risk-control allocations are tested with buy-and-hold and quarterly rebalancing.
- Costs are charged on portfolio entry and traded notional during rebalancing.

Example command after a valid adjusted-price file exists:

```bash
python research/fund_portfolio_backtest.py \
  --prices-csv data/benchmarks/iran_fund_adjusted_prices_daily.csv \
  --output reports/tehran-fund-portfolio-backtest.json \
  --cost-bps 30 \
  --max-gap-days 5 \
  --min-observations 252
```

The example cost of 30 bps is a scenario input, not a verified fee estimate. Run a cost-sensitivity set (for example 0, 30 and 60 bps) only after replacing these illustrative scenarios with the actual brokerage, exchange, spread, premium/discount and market-impact schedule applicable to each fund.

For a direct comparison, supply `--comparison-csv` with the same columns and one or more aligned series, such as a total-return index, fixed-income or gold-fund composite, or Mofid paper net-equity curve. The comparison series must already be adjusted and on the same dates; Mofid's account/order snapshot is not a substitute for a daily strategy equity curve.

## Fundai data acquisition (manual and credit-guarded)

The repository now includes `research/fundai_fund_price_ingest.py` and a manual-only workflow `.github/workflows/fundai-fund-price-import.yml`.

- It requests `GET /companies/{symbol}/prices/?adjusted=true` and uses `close_rial`. Fundai documents this adjustment as accounting for capital increases and cash dividends.
- The resulting series is **adjusted traded closing price, not historical NAV**. For listed ETF holdings this is the more relevant executable-return proxy; premiums/discounts, spread and fees are then handled separately in the backtest cost model.
- The API key is read from the GitHub Actions secret `FUNDAI_API_KEY`; it is never accepted as a command-line argument, printed, or written to files.
- The workflow is `workflow_dispatch` only. It never runs automatically on push or on a schedule.
- Default run: 10 rows per fund, intended as a low-cost symbol/coverage smoke test. The script reads `/me/` first (free), estimates worst-case credits and checks the account balance before price requests.
- Current Fundai documentation lists adjusted prices at 2 credits per 10 trading days. For 12 funds and 252 rows each, the estimate is 624 credits; a 300-row request is about 720 credits. New accounts are documented to receive 100 starter credits. Above that starter grant, the script refuses to make price requests unless the manual workflow input `confirm_credit_spend` is checked.
- The importer requires all 12 symbols to resolve and the requested number of common dates before writing the CSV. It writes an audit manifest with per-symbol row counts and credits charged.

To use it, first add a Fundai API key as the repository Actions secret `FUNDAI_API_KEY`. Run the smoke test with the default 10-row limit. Only after checking the returned symbol coverage and your Fundai balance should you manually request a longer history and explicitly confirm any paid-credit use. The assistant does not buy credits or handle API keys.

This API provides adjusted market prices, not an archived NAV series. A separate Fipiran MCP provider advertises daily NAV history up to 60 points, but it is third-party, requires an API key and a connection from an Iranian IP; that short history by itself does not satisfy the 252-observation gate.

## Latest Mofid data gate — 2026-12-13

A read-only retry at 09:14 Tehran received 3,668 TSETMC rows, but produced zero eligible fresh mapped quotes:
- 2,483 rows failed the event-time freshness check.
- 291 rows were unsupported by the current asset-class mapping.
- 189 rows were outside/unknown market hours.
- 705 rows lacked valid last/close prices.
- Eligible open-market rows: 0.
- The broker market-feed D1 table still had zero rows and zero instruments.
- The official TSE gateway probes (MarketDate, ETF, Debt and Cash) returned network errors from the GitHub runner.

The read-only run succeeded technically but ended with `NO_FRESH_MAPPED_QUOTES` and `NO_HISTORY`. It generated no watchlist candidates and left live orders disabled. A successful Actions status must not be mistaken for successful ingestion or profitable signal generation.

## Automated tests

The dedicated workflow `Tehran fund portfolio benchmark tests` compiles the engine, runs its unit tests, and checks both weight totals and the disabled execution guard. It runs only on the research branch (and PRs to main); it does not deploy or place trades.

## Safety boundary

`live_orders_enabled=false`. This benchmark is data and research only. It must not be used to authorize a real order or to silently change user holdings.
