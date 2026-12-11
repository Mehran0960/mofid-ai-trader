# Research data sources and operating rules

Last reviewed: 2026-12-11

This registry separates primary observations from third-party interpretation. A source being available or reputable does not make its output a trade signal.

## 1. Primary macroeconomic and policy sources

The shared macro Worker polls these publisher-controlled feeds:

| Publisher | Feeds | Intended evidence |
|---|---|---|
| Federal Reserve | Monetary policy releases | US policy decisions, statements and official releases |
| U.S. Bureau of Labor Statistics | Latest releases RSS | Inflation, labour-market and wage releases |
| U.S. Energy Information Administration | Press releases and Today in Energy | Energy supply, demand, inventories and prices |
| European Central Bank | Press and statistical releases | Euro-area policy and official statistics |
| Bank for International Settlements | Press releases and statistics feed | Financial stability, banking and cross-border credit |
| Bank of Japan | What's New RSS | Japanese policy decisions and official releases |
| Central Bank of the Islamic Republic of Iran | Persian news RSS | Domestic monetary and regulatory announcements |

There are ten primary feed endpoints but seven distinct publishers: EIA, ECB and BIS each supply two feeds. They must not be counted as independent publishers in any corroboration or consensus calculation.

## 2. Secondary news context

The Worker also ingests CNBC Markets, MarketWatch, Financial Times, IRNA Economy, Al Jazeera and BBC Business. These are secondary reporting/context sources, not substitutes for primary releases. Headlines are deduplicated by URL and time-filtered; publishers are not treated as independent merely because they syndicate the same report.

## 3. Cross-asset price references

Fifteen macro series are currently requested from the Yahoo Finance chart endpoint (gold, silver, WTI, Brent, copper, USD index, S&P 500, Nasdaq 100, VIX, US 10Y yield, EUR/USD, USD/JPY, USD/CNY, Nikkei 225 and BTC/USD).

**Important limitation:** this is an unofficial public endpoint, not an exchange or regulator feed. It is suitable as a cross-check/research reference only. The Worker timestamps each observation and classifies it by freshness/market state. A quote marked fresh is not thereby an executable price.

## 4. Crypto derivatives market-structure benchmark

The Worker uses Gate.io API v4 public USDT perpetual-futures endpoints (no account authentication and no order endpoints) for BTC_USDT, ETH_USDT, SOL_USDT and ADA_USDT. The primary REST host is `https://api.gateio.ws`; the official alternative futures host is `https://fx-api.gateio.ws`.

- Active contract list: current mark price, index price, funding rate and next funding time.
- Contract statistics: open interest in contracts and USD, timestamped historical observations, long/short taker ratio, and long/short taker size.
- Open-interest change is calculated only when two timestamped observations have comparable intervals; missing or stale statistics stay null.

The source adapter checks timestamps independently for each metric, rejects future/stale values, and marks symbols partial when required observations are missing. Gate.io is one venue's view of derivatives positioning, not a market-wide measure and not a directional signal. It is exposed at `/crypto-derivatives`.

Every scheduled run is archived by UTC day in KV, with a 90-day TTL and bounded daily record count. Research history is read from `/crypto-derivatives/history?days=7` (maximum 30 days per request). Records are observations as first collected; they must not be backfilled with later values or treated as if they were available earlier.

## 5. Optional providers not connected

These are candidates for a later, permissioned expansion, not active feeds today:

- **CoinGecko Demo API:** an aggregated spot/reference-price cross-check. Its public Demo tier has usage limits and requires an API key; do not claim it is connected unless a key is securely configured and the endpoint has passed health tests.
- **CoinGlass API v4:** cross-exchange futures open interest, funding, liquidations and long/short statistics. Requires an API key; some commercial use requires a paid plan. Cost and license approval are required before enabling it.
- **CryptoQuant:** on-chain and exchange-flow metrics. Treat as a paid/licensed provider unless current plan terms establish otherwise.

No API keys are stored in source code or requested in chat. Any future key must be stored as a Worker secret/GitHub Actions secret and never committed.

## 6. Social and analyst signal feeds

The repositories contain an independent-source consensus engine, but no analyst/Telegram/X signal publishers are currently connected. Private-group scraping, access-control bypass and unauthorized retention are out of scope. An external publisher must have a documented right to automated retrieval, model processing, storage and historical evaluation before ingestion.

Consensus rules:
- One vote per genuinely independent publisher group, not per channel or repost.
- Deduplicate cross-posts and syndicated copies.
- Exclude stale, expired, malformed and low-confidence signals.
- Exclude a publisher group that contradicts itself on the same instrument/timeframe.
- A consensus is research-only until independently evaluated prospectively.

## 7. Promotion and evaluation standard

No new source or feature receives trade authority from its reputation, popularity or a plausible story. Record the first-seen timestamp, venue, instrument, quote currency, product type, timeframe and the first actually executable price. Evaluate chronological holdouts and forward observations after spread, fees, slippage, funding/borrowing, rejected/unfilled orders and liquidation/margin constraints. Keep native strategy, external-source-only and combined strategy results separate. Do not select or weight sources using the same sample used to report performance.

The current data collector is a research input, not a profitable trading system. `decision_authority.order_authorized` and `live_orders_enabled` remain false. Live promotion requires an independently reproducible positive net-of-cost edge, drawdown controls, and verified venue/account execution checks.