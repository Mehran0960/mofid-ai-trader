# Mofid Bourse View public-data diagnostic

**Status:** isolated diagnostic only; not a production market-data source.

## Why this exists

The primary Mofid read-only ingestion currently uses TSETMC. Recent runs from the GitHub-hosted runner returned HTTP 530/timeouts or an empty response, while the local quote tables remained empty. Community-maintained endpoint notes also report geo-restrictions for TSETMC access from outside Iran. This diagnostic tests whether selected public fields exposed by the Mofid Bourse View website are reachable from the same runner.

## Scope

The probe calls only public, read-only website endpoints:

- `/epoch` for the server clock reference;
- `/stockTickers` for a market catalogue sample;
- `/symbolLatest` for a bounded sample of at most five ISINs;
- `/stocksQuotes` for a single detailed quote sample.

It uses no Mofid login, account credential, OTP, private account endpoint, broker order endpoint or secret. It does not write to D1, Cloudflare Workers, the primary ingest cache, or the Paper portfolio. The workflow retains only a short-lived diagnostic artifact; console output includes counts and field names, never actual prices or account data.

## Important limits

The Bourse View gateway is an undocumented website backend, not a documented broker trading API. Its response schema, availability, market coverage, timestamp meaning, quote units and rate limits may change without notice. A successful HTTP 200 response is not proof of fresh market data.

The probe therefore always sets:

- `research_only = true`
- `freshness_verified = false`
- `order_authorized = false`
- `live_orders_enabled = false`

Even when a timestamp field is present, its timezone, trading-date calendar and event semantics must be independently validated. This diagnostic is not imported by the primary Mofid ingest or signal scanner.

## Promotion requirements

Do not use this source as a primary or fallback input to opportunity ranking or order qualification unless a separate reviewed change proves all of the following:

1. Stable symbol/ISIN mapping and full-market coverage for the intended instrument universe.
2. Exact quote scale and currency units, verified against an independent source.
3. Timestamp timezone, market date, event semantics and a measured freshness distribution during open-market sessions.
4. Data continuity, HTTP error/rate behaviour and a bounded request budget.
5. Sufficient fields for downstream use; order-book depth and real/legal investor flow must not be inferred from last-price rows.
6. Reproducible tests and prospective comparison against trusted TSETMC observations.

Until then, failed or missing probe data is informational only and must not interrupt TSETMC monitoring, Paper research, or the regular Mofid workflow.

## External implementation reference

A community-maintained implementation documents the public website gateway and its dynamic request header: https://github.com/sepehr071/iran-brokers-mcp. It is an independent, unofficial reference only. This project does not copy or vendor that implementation.

## First observed runner result — 2026-12-13

The first post-merge probe ran as GitHub Actions run [49095332651](https://github.com/Mehran0960/mofid-ai-trader/actions/runs/49095332651). Unit tests passed and the diagnostic workflow completed, but the initial `/epoch` request returned `NETWORK_OR_TIMEOUT`; no ticker catalogue or quote rows were fetched. The report remained `DEGRADED`, with `freshness_verified=false` and `order_authorized=false`.

**Decision:** do not integrate Bourse View into the primary ingest or opportunity scanner. This runner cannot presently reach the gateway, and even a reachable response would still need timestamp, quote-unit, symbol-coverage and prospective accuracy validation. The diagnostic remains isolated and has no trading effect.
