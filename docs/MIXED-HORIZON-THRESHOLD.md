# Mofid mixed-horizon threshold engine

Status: **decision engine only — no broker writes**.

## Purpose

This module implements a deliberately simple mixed-horizon rule for the Mofid cash-market adapter. It checks an intraday threshold first and automatically falls back to a multi-session threshold when the reference fill/observation belongs to an earlier Tehran trading date. It is not a forecast, does not claim a positive trading edge, and is not connected to the live UI submit helper.

## Initial parameters

- Target new order notional: 10,000,000 IRR (1,000,000 toman).
- Maximum single-symbol exposure: 35% of verified account equity.
- Maximum total exposure: 70% of verified account equity.
- Keep at least 15% of verified equity as a liquidity reserve.
- Intraday trigger: at least 2.0% from the persisted anchor.
- Multi-session trigger: at least 3.0% from the persisted anchor.
- Minimum net cycle edge: 0.25% after the current configured fee, slippage and observed spread assumptions.
- Maximum observed spread: 1.0%; unknown or wider spread blocks a signal.
- Maximum quote age: 120 seconds.
- Exit guard: a 5.0% adverse move from the broker-confirmed average buy cost basis can signal an exit. A stop signal does not guarantee a fill or a protected exit price.
- Existing online buy minimum in the current Mofid adapter: 5,000,000 IRR (500,000 toman). A signal below the broker's symbol minimum or account-derived cap is rejected.

At the main-branch cost assumptions (buy fee 0.3712%, sell fee 0.8812%, 15 bps slippage per side), the estimated round-trip cost before spread is about 1.57%. The required price move is therefore raised above the configured 2%/3% threshold whenever fees, slippage, spread and the required minimum net edge imply a higher threshold. Actual fills may be worse. These are conservative starting settings for testing, not validated optimal parameters.

## Mandatory inputs

The caller must supply a fresh broker-native quote with exact ISIN, last price, price band, tick, quantity limits, minimum order notional and spread. It must also supply verified holdings, sellable quantity, buying power, account equity, current symbol value, current total exposure and the combined online/offline order state. Missing or contradictory values return WAIT.

A BUY is considered only when the verified holding in that instrument is zero; the engine does not average down or pyramid an existing position. A SELL requires a broker-confirmed sellable quantity. Any active or unclassified broker order blocks the instrument.

For an open holding, the exit anchor is the separately tracked **broker-confirmed average buy cost basis**, not the most recent sell price. A partial sell must preserve the remaining position cost basis; a fully reconciled exit clears it and seeds the next entry reference from the confirmed average sell fill. A terminal sell therefore requires a verified remaining holding quantity. A generated signal, populated ticket, order limit price, or unconfirmed click never updates either anchor. Partial fills retain a pending order lock. A new signal is blocked until the same broker order reaches a reconciled terminal state. Ambiguous submissions must never be retried blindly.

## Execution boundary

The module returns only WAIT, SEED_REFERENCE, BUY, or SELL. It does not authenticate, submit, amend or cancel orders. Any future integration must pass the existing deterministic mofid/order_execution.py risk checks and the visible-UI one-shot submission/reconciliation path; it must not use undocumented private HTTP order routes. Online and generic offline live submission remain disabled until the broker route, account permission, order lifecycle, partial fills, cancellation and reconciliation are verified.

Current production data health is a separate prerequisite. The Mofid quote database must contain fresh same-session quote rows and a complete account-state snapshot before any signal can be considered. A healthy unit-test run or a historical snapshot is not proof of live-data health.
