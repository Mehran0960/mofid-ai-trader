# Cross-Asset Monitoring

## Deployment

- Worker: `mofid-cross-asset-watch`
- Existing schedule: `*/15 * * * *` (every 15 minutes, UTC)
- No additional Cron Trigger was added. The Cloudflare account is already at its Free-plan limit of five Cron Triggers.
- The Worker continues to use the existing D1 database `mofid-equity-shadow` and Workers AI binding.

## Coverage

### Market series

The monitor currently polls the following Yahoo Finance chart symbols:

- Gold and silver futures: `GC=F`, `SI=F`
- WTI and Brent crude: `CL=F`, `BZ=F`
- Copper: `HG=F`
- US Dollar Index: `DX-Y.NYB`
- S&P 500 and Nasdaq 100: `^GSPC`, `^NDX`
- VIX and US 10-year yield: `^VIX`, `^TNX`
- EUR/USD, USD/JPY, USD/CNY: `EURUSD=X`, `USDJPY=X`, `USDCNY=X`
- Nikkei 225 and Bitcoin: `^N225`, `BTC-USD`

**Quote-source limitation:** the current quote endpoint is Yahoo Finance's unofficial public chart endpoint, not a guaranteed exchange-grade feed. Every quote retains its status and timestamp. A `CLOSED_LAST_QUOTE` or stale quote is context only and must not be interpreted as a live tradable price.

### News and events

RSS sources are refreshed at a 15-minute cadence:

- Federal Reserve monetary-policy press releases: `https://www.federalreserve.gov/feeds/press_monetary.xml`
- BLS latest economic releases: `https://www.bls.gov/feed/bls_latest.rss`
- Aggregated global monetary-policy and inflation headlines
- Commodity headlines covering gold, silver, oil and energy
- Geopolitical headlines covering Iran, Israel, sanctions, shipping corridors, Ukraine and Taiwan
- Persian-language Iranian economy, currency, gold-fund and market headlines

Articles are retained with their publisher, publication time and source URL. Duplicate article URLs are ignored by the existing D1 key.

## Analysis

- The AI analysis runs at most once every 30 minutes, subject to new available headlines and Workers AI quota.
- It receives no more than eight concise headlines plus selected cross-asset market context.
- Output is parsed and validated against a compact schema. Persisted event records are linked back to the original headline and URL. If the model response is malformed, a rules-only fallback records headline categories with all market impacts marked UNCERTAIN; it cannot set a market regime or a trade direction.
- Unsupported effects must remain `UNCERTAIN`; old/closed market quotes are not live evidence.
- The analysis forcibly sets `action: NO_AUTOMATED_TRADE`. It is research context, not an execution signal.

## Execution status and gates

No live or offline broker order is submitted by this Worker.

Before any Mofid order can be considered, the system still needs:

1. A working and timestamp-validated Iranian market-data source for the destination instrument.
2. A confirmed authenticated Mofid session and read-only account snapshot (buying power, holdings and open orders).
3. A deterministic rule engine that maps independently corroborated events and price confirmation to a specific eligible fund/instrument.
4. Pre-trade risk checks, exposure and liquidity limits, duplicate-order protection and reconciliation.
5. A separately enabled, tested Mofid UI order route. The current dry-run gateway remains explicitly locked to `DRY_RUN`.

The global monitor must never infer a Tehran ETF order directly from a headline or a stale global quote.
