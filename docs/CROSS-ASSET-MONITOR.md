# Cross-Asset Monitoring

## Deployment

- Worker: `mofid-cross-asset-watch`
- Existing schedule: `*/15 * * * *` (every 15 minutes, UTC)
- No additional Cron Trigger is used for macro-calendar refresh. The same Worker refreshes the official calendar at most every six hours.
- D1: `mofid-equity-shadow`; Workers AI binding: `AI`.
- Canonical deploy source: `cloudflare/mofid-cross-asset-watch/`. The `cloudflare/workers/mofid-cross-asset-watch/` copy is a source mirror and must remain identical.

## Cross-asset prices

The monitor polls these Yahoo Finance chart symbols:

- Gold and silver futures: `GC=F`, `SI=F`
- WTI and Brent crude: `CL=F`, `BZ=F`
- Copper: `HG=F`
- US Dollar Index: `DX-Y.NYB`
- S&P 500 and Nasdaq 100: `^GSPC`, `^NDX`
- VIX and US 10-year yield: `^VIX`, `^TNX`
- EUR/USD, USD/JPY, USD/CNY: `EURUSD=X`, `USDJPY=X`, `USDCNY=X`
- Nikkei 225 and Bitcoin: `^N225`, `BTC-USD`

**Quote-source limitation:** the Yahoo Finance chart endpoint is unofficial and is not an exchange-grade executable quote feed. Every quote retains its status and timestamp. A `CLOSED_LAST_QUOTE` or stale quote is context only and must not be interpreted as a live tradable price.

## News feed coverage

The worker checks 10 feeds every 15 minutes, subject to successful source responses:

- Federal Reserve monetary-policy press releases: `https://www.federalreserve.gov/feeds/press_monetary.xml`
- BLS latest release feed: `https://www.bls.gov/feed/bls_latest.rss`
- EIA press releases and Today in Energy: `https://www.eia.gov/rss/press_rss.xml`, `https://www.eia.gov/rss/todayinenergy.xml`
- ECB press and statistical feeds: `https://www.ecb.europa.eu/rss/press.html`, `https://www.ecb.europa.eu/rss/statpress.html`
- Aggregated global macro, commodity, geopolitical and Iranian-economy discovery feeds.

Official feeds are marked by their source IDs. Google News is discovery/aggregation, not primary evidence. The parser supports RSS and Atom entries, retains publisher, publication time, capture time, source URL and feed ID, and deduplicates identical article URLs before storage.

## Official macro calendar

The Worker refreshes four first-party calendars, with a six-hour D1 cooldown:

1. BLS release calendar ICS: `https://www.bls.gov/schedule/news_release/bls.ics`. It can supply date-only or timed events, including the source time zone.
2. Federal Reserve FOMC calendar: `https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm` supplies a fallback meeting date.
3. Federal Reserve Board calendar: the current month page under `https://www.federalreserve.gov/newsevents/` can supply timed FOMC decision/statement and press-conference events. Those are converted from Eastern Time to UTC; the date-only meeting fallback is suppressed when the Board calendar provides a precise decision event.
4. BEA release schedule: `https://www.bea.gov/news/schedule`. The current schedule provides Eastern Time publication slots; the parser converts those to UTC using the `America/New_York` zone.

Calendar rows are persisted in `global_macro_calendar`; sync health and last success are persisted in `global_calendar_sync_state`. The read-only endpoint is `/calendar?limit=50`; `/health` reports calendar count and sync state.

## Evidence and AI assessment rules

- The AI analysis runs no more often than once every 30 minutes and uses up to 16 recent headline records plus timestamped cross-asset context.
- Model events must reference actual headline IDs. Invalid or fabricated IDs are discarded.
- Two articles from the same publisher do not count as independent corroboration. A single-source story remains `SINGLE_SOURCE_UNCONFIRMED`.
- A single official primary-source record can establish that the institution issued an announcement, but it does not establish how the market will react. Its asset impacts remain `UNCERTAIN`.
- Directional impact fields are admitted only when at least two distinct publishers corroborate the event. Even then they are hypotheses, not market confirmation.
- No numeric probability or model-confidence score is emitted. Calibration is `NOT_CALIBRATED`; the market response and the Iran transmission path still need separate confirmation.
- News-derived regime is `UNCONFIRMED`. The deterministic price-derived cross-asset context remains a separate analytical layer.
- Every output is forced to `NO_AUTOMATED_TRADE`.

The release-surprise helper calculates only the arithmetic difference between an actual value and a supplied consensus. Consensus data is not yet sourced/ingested as a production feed, so no release-surprise direction is inferred when either side is missing.

## Execution status and gates

No live or offline broker order is submitted by this Worker.

Before any Mofid order can be considered, the system still needs:

1. A working and timestamp-validated Iranian market-data source for the destination instrument.
2. A confirmed authenticated Mofid session and read-only account snapshot (buying power, holdings and open orders).
3. A deterministic rule engine that maps independently corroborated events and price confirmation to a specific eligible fund/instrument.
4. Pre-trade risk checks, exposure and liquidity limits, duplicate-order protection and reconciliation.
5. A separately enabled, tested Mofid UI order route. The current dry-run gateway remains explicitly locked to `DRY_RUN`.

The global monitor must never infer a Tehran ETF order directly from a headline or a stale global quote.


## Shared downstream research contract

The same hub now exposes `GET /trading-context` for both the Mofid and Tabdeal decision engines. It combines the latest monitored global prices, 20-day research regime, source-grounded news assessments, official macro calendar, and explicit freshness/coverage diagnostics into one versioned JSON response.

- `status=RESEARCH_CONTEXT_READY` means the central observations pass their freshness and coverage checks for research use only. `DEGRADED` means one or more required inputs are stale, missing, or failed.
- AI event impacts remain hypotheses. Only validated source-grounded event assessments are included; corroboration does not turn them into market confirmation.
- Probabilities remain null and calibration remains `NOT_CALIBRATED`.
- The endpoint always returns `buy_sell_instruction=null`, `order_authorized=false`, and `live_orders_enabled=false`. It is a shared information feed, not an order gateway.
- Each downstream engine must map the relevant macro drivers to its own instruments, and independently verify asset-specific price/volume/flow, liquidity, fees/funding, portfolio exposure, and execution gates. A global risk-on/risk-off label or one news headline must never create a trade.
- The hub continues to use its existing 15-minute Cron. Downstream readers reuse the current Mofid/Tabdeal collection cycles; no new Cron is required.

The Mofid scanner may attach this context to its paper watch report without changing candidate scores until a separately validated out-of-sample study proves incremental value. The Tabdeal FAPI monitor may attach the same context beside crypto trade-flow observations; it cannot use news context as a standalone long/short trigger.


### Fresh live-quote gate

A full row count is not enough to call the market snapshot fresh: rows labelled `CLOSED_LAST_QUOTE` are not equivalent to live quotes. The shared `/trading-context` endpoint now requires at least **3 of the 15 monitored instruments** to have fresh quotes, as well as at least 70% total symbol coverage and a recent snapshot. If all prices are merely last-known closed-market quotes, the context is `DEGRADED` and the global regime is not promoted to an actionable research bias. This remains a research gate; it does not authorize orders.


## Mofid-only research snapshot bridge

A separate read-only feed now imports the Mofid repository's published research reports into the shared D1 database on the existing full-collection cycle (15-minute cadence). It is deliberately **not** folded into the shared `/trading-context` response, so Tabdeal cannot inherit Iran-equity-specific flow labels or candidates.

- Source files: `data/latest-afterhours-flow-scan.json` and `data/latest-daily-opportunity-scan.json` in the Mofid repository.
- D1 tables: `mofid_flow_scan_runs`, `mofid_flow_asset_class_summary`, `mofid_flow_instrument_observations`, `mofid_daily_scan_runs`, and `mofid_daily_scan_candidates`.
- Read-only endpoint: `GET /mofid-research`.
- The bridge validates source timestamps, instrument identifiers, asset classes, sample bounds and explicit no-order flags. Repeated report IDs are idempotent.
- Daily candidate annotations and historical legal-person flow remain research evidence. They do not change signal scores, Paper eligibility, the macro regime or execution permissions.
- All seeded instrument observations have `order_candidate=false`; the endpoint always returns `research_only=true`, `affects_trade_direction=false`, `order_authorized=false`, and `live_orders_enabled=false`.

The first D1 seed for 2026-12-14 is verified. The Mofid daily opportunity workflow is scheduled for 19:00 Tehran, after the 18:45 historical flow scan, so the next-session review can use both completed reports. A new scheduled Worker cycle is still required to verify automatic post-deployment ingestion end-to-end.


### Scheduled ingestion verification — 2026-12-14

- The after-hours flow report with 110 selected instruments and 110 successful history requests was published to `data/latest-afterhours-flow-scan.json`. The 110-row report has an explicit data-quality marker for seven `INSUFFICIENT_HISTORY` instruments; they must remain visible as incomplete observations, not be interpreted as flow signals.
- The 19:00 Tehran daily scan was published and synced successfully to D1 during the first post-deployment full Worker cycle. It produced two research-only `momentum_20` candidates and zero Paper-eligible candidates.
- That same Worker cycle rejected the flow report because the importer initially treated absent flow aggregates on `INSUFFICIENT_HISTORY` rows as malformed. Version **45** now accepts these explicitly marked incomplete rows, stores missing financial fields as SQL NULL, and derives the flow trade date from complete observations. This keeps incomplete rows auditable without creating numeric values or signals.
- The next full 15-minute Worker cycle must confirm `flow.status=SYNCED`; do not call recurring flow ingestion proven until D1 contains the full 110-row scan ID. The first daily sync is proven; the first flow sync awaits the next cycle.


### Flow-sync validation and cadence — 2026-12-14

- Mofid's latest after-hours report contains 110 selected instruments and 110 successful historical ClientType requests (100% request success within the selected sample, not the whole eligible market). Seven selected instruments are tagged `INSUFFICIENT_HISTORY`; they remain visible with no invented flow aggregates and do not become accumulation/distribution signals.
- The first full Worker cycle synced the latest daily opportunity report (2 research candidates, zero Paper-eligible candidates) but rejected the 110-row flow report because seven explicitly incomplete rows lacked numeric aggregates. Worker version **45** corrected the flow validator and stores absent aggregates as SQL NULL; version **46** corrected status aggregation so a partial sync cannot be mislabeled as fully synced.
- The next full collection cycle at **20:30 UTC on 2026-12-14** returned `flow.status=SYNCED` for the latest 110-observation report and `daily.status=UNCHANGED`. D1 now verifies 2 flow runs, 14 asset-class summaries, 151 instrument observations, 2 daily runs and 4 candidate rows. The latest endpoint remains research-only with all order-authority flags false.
- The after-hours scanner runs at 18:45 Tehran; daily opportunity review runs at 19:00 Tehran. Workflow-file-only edits no longer trigger market-data scans, preventing unnecessary TSETMC request bursts.
