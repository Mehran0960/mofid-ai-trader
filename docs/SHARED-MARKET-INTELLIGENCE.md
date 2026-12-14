# Shared market intelligence architecture

**Canonical shared service:** `mofid-cross-asset-watch` (Cloudflare Worker, source in this repository).  
**Consumers:** Mofid research/Paper scanner and Tabdeal Spot/FAPI research runtimes.  
**Reviewed:** 10 December 2026.

## One research brain, two execution adapters

These repositories implement the same trading-research problem. The market-intelligence layer is shared; venue-specific execution is not.

The shared layer owns:

- Cross-asset market context: precious metals, energy, industrial metals, FX, rates, global equity indices, volatility and crypto reference prices.
- Domestic and international economic/financial headlines, with source tier, publisher, publication time and URL retained.
- Official macro calendars and upcoming releases.
- Corroboration-aware historical event studies and optional AI-assisted summaries.
- Data freshness, publisher diversity, source health and a machine-readable read-only context contract.

Venue adapters remain separate:

- **Mofid:** Tehran market catalogue, TSETMC/Mofid quotes and breadth, local investor-flow research, listed-instrument eligibility, account state, fees, orders and broker reconciliation.
- **Tabdeal:** local Spot and Professional/FAPI market data, order-book and trade-tape quality, quote-unit accounting, account entitlements, funding/collateral and exchange order lifecycle.

A signal discovered from an external asset or headline is never treated as an executable Mofid or Tabdeal price. The target venue must independently confirm its own current market, liquidity, account, costs and risk limits.

## Read-only contract

Consumers call `GET /trading-context` (Tabdeal uses an internal Cloudflare service binding; Mofid uses the public read-only endpoint). The contract includes the capture time, core freshness checks, global regime as research context, headlines, calendar events, source health, optional event interpretation, and a descriptive historical event study.

The context carries an explicit no-authority contract:

- `buy_sell_instruction = null`
- `order_authorized = false`
- `live_orders_enabled = false`
- `probability = null`

It is not a strategy, broker command, calibrated probability or portfolio allocation.

## Readiness policy

The AI interpretation layer is supplemental. A malformed, stale or unavailable model response must be reported as unavailable, but it must not suppress otherwise fresh primary-source news, valid market quotes, the economic calendar or the observed global market regime.

Core readiness requires fresh:
- supervisor/collection run,
- market quotes with sufficient fresh coverage,
- recent news,
- economic-calendar synchronization,
- multiple independent primary publishers.

AI quality remains separately visible as `quality_checks.ai` and `analysis_status`. When AI is unavailable, the context may be ready for research annotation, but interpreted events remain empty. Consumers must not invent an event summary or upgrade uncertainty into a direction.

Aggregated news publishers improve discovery but are not a hard dependency when independent official sources are fresh. Direct publisher feeds are preferred to avoid single-aggregator outages. Source tiers are preserved: a news publisher does not become an official primary economic source merely because it is reliable.

## Failure behaviour and cost controls

- Consumers time-bound the request and fail soft for reporting; they never block venue-local safety controls or manufacture a signal.
- A stale or incomplete core context yields `DEGRADED` and `UNCONFIRMED`.
- AI failure is isolated from core quote/news/calendar readiness.
- Historical event-study statistics remain descriptive until sample-size, point-in-time and out-of-sample requirements are satisfied.
- No new paid API, VPS, Make.com service or external exchange account is required by this integration.
- Keep scheduled collection bounded; avoid duplicating the same global news/price polling in both repositories.

## Operational checklist

1. Confirm `/health` shows recent shared snapshots and source-health counts.
2. Confirm `/trading-context` is recent, core quality checks are true and the authority fields remain disabled.
3. Confirm Mofid daily reports include the shared-context status without changing Mofid-local signal eligibility.
4. Confirm Tabdeal's existing service-binding reader exposes the same context and separately reports AI status.
5. Keep every live-order switch disabled until its own strategy, account and complete order lifecycle gates pass.


## Mofid-only research endpoint

The shared Worker also exposes `GET /mofid-research`, a separate D1-backed research response. It contains Mofid's completed multi-session ClientType flow summaries/watchlists and the daily Mofid candidate report. This payload is intentionally kept outside `/trading-context`: Tabdeal consumes only global/macro evidence, not Tehran equity/fund observations or Mofid-specific candidate labels.

The Mofid reports are published as public research-only JSON files and synced on the existing full Worker collection cycle. Sync is timestamp-validated and idempotent by scan ID. The endpoint always reports `research_only=true`, `affects_trade_direction=false`, `order_authorized=false`, and `live_orders_enabled=false`. Missing, stale, malformed or unsupported reports are rejected rather than promoted into a trading signal.

Mofid's daily opportunity scan is scheduled for 19:00 Tehran, after the 18:45 after-hours historical flow report. This sequencing is intended to make completed flow evidence available to the following session's research review; it does not change any strategy score or paper-eligibility gate.
