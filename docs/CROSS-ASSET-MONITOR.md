# Cross-asset market monitor

This Cloudflare Worker is a scheduled public-market research collector. It runs every 15 minutes and is not an autonomous broker or a guaranteed real-time market terminal.

## Coverage
- Gold and silver futures; WTI and Brent crude; copper
- US Dollar Index, EUR/USD, USD/JPY, USD/CNY
- S&P 500, Nasdaq 100, VIX, US 10-year yield, Nikkei 225
- Bitcoin
- Google News RSS searches for global macro, Iran economy/markets, and geopolitics

## AI-assisted news review
- RSS headlines and available snippets are analyzed approximately once per hour using Cloudflare Workers AI model `@cf/meta/llama-3.1-8b-instruct-fp8-fast`.
- The model sees only the stored headline/snippet and price-derived context. It must state evidence limits, mark ambiguous effects as uncertain, and cannot return a trade instruction.
- The analysis is research context, not a financial recommendation or order signal.
- On Workers Free, Cloudflare currently includes 10,000 Neurons/day; after that allowance is exceeded, inference calls fail until reset rather than incurring paid overage on the Free plan. See Cloudflare's current pricing page.

## Storage and endpoints
Data is stored in the research database `mofid-equity-shadow`:
- `global_market_snapshots`: 15-minute quotes with source timestamps and freshness status
- `global_daily_bars`: up to two years of daily history, refreshed gradually (two assets per scheduled run)
- `global_macro_news`: deduplicated headlines, snippets, publisher, timestamp and source URL
- `global_monitor_runs`: collection health and diagnostics
- `global_ai_analysis`: hourly AI news-review output and status

Public read-only endpoints:
- `/health`
- `/latest`
- `/news?limit=50`
- `/analysis`
- `/ai-analysis`

## Reliability and limitations
Yahoo Finance chart endpoints are unofficial public endpoints and are not an exchange-authoritative or guaranteed real-time feed. Each quote records its source timestamp; market-closed observations are labelled separately and stale prices are flagged. Google News RSS is used for discovery; this Worker does not claim to fetch or verify the full text of every article or economic report.

The local Tehran stock market is deliberately marked as not connected in the analysis response while TSETMC's Cloudflare egress path is failing. Fundai is not called until a server-side API key and a bounded credit budget are configured.

This monitor is research context only. It does not send broker orders. `liveOrdersEnabled=false` remains in effect.
