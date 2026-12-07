# Cross-asset market monitor

This Cloudflare Worker collects public international market context every 15 minutes.

## Coverage
- Gold and silver futures; WTI and Brent crude; copper
- US Dollar Index, EUR/USD, USD/JPY, USD/CNY
- S&P 500, Nasdaq 100, VIX, US 10-year yield, Nikkei 225
- Bitcoin
- Google News RSS searches for global macro, Iran economy/markets, and geopolitics

## Storage and endpoints
Data is stored in the public research database `mofid-equity-shadow`:
- `global_market_snapshots`: 15-minute quotes with source timestamps and freshness status
- `global_daily_bars`: 2-year daily history, refreshed gradually (two assets per scheduled run)
- `global_macro_news`: deduplicated headlines and source links
- `global_monitor_runs`: run health and collection diagnostics

Public endpoints:
- `/health`
- `/latest`
- `/history?symbol=GC%3DF&limit=120`
- `/news?limit=50`
- `/analysis`
- `/run-now` (rate-limited to one manual run per five minutes)

## Reliability and limitations
Yahoo Finance chart endpoints are unofficial public endpoints and are not an exchange-authoritative or guaranteed real-time feed. Each quote records its source timestamp; market-closed observations are labelled separately and stale prices are flagged. News collection records headline, publisher, timestamp and URL only; it does not claim to verify the whole article.

The local Tehran stock market is deliberately marked as not connected in the analysis response while TSETMC's Cloudflare egress path is failing. Fundai is not called until a server-side API key and a bounded credit budget are configured.

This monitor is research context only. It does not send broker orders. `liveOrdersEnabled=false` remains in effect.
