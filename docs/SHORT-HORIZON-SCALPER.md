# Session-aware short-horizon portfolio scalper (paper phase)

This is a research-only policy. It emits BUY/SELL/WAIT intents and never submits, amends, or cancels broker orders.

## Correct time model
- TSE/IFB equities normally trade 09:00–12:30 Tehran time (3.5 hours). A four-hour intraday trend does not exist inside one regular equity session.
- Intraday pullbacks and recovery are measured only against observations carrying the same `session_id` (normally the Tehran trading date).
- The broader direction is supplied separately as `completed_sessions_trend_pct`, computed from fully completed daily closes (for example, latest completed close versus the close five completed trading sessions earlier). Never use the still-forming current daily candle.
- A session boundary resets the intraday sample window. Yesterday's last price is not treated as a four-hour continuation into today's open.

## Initial paper-only defaults
- Scan cadence: 15 minutes. A scan does not force a trade.
- Entry: at least five current-session observations, a one-hour pullback of at least 0.60%, two consecutive non-declining observations, positive completed-session trend, and acceptable spread.
- Paper exit: sell one third after estimated costs plus at least 0.70% net edge; paper stop at 2.50% adverse movement.
- Ticket cap: 2,000,000 rial (200,000 toman) in paper mode; 45-minute per-symbol cooldown and at most two paper entries per symbol per session.
- Fixed-income funds and unknown instrument classes are excluded from frequent scalping.
- Quote staleness, wide spreads, missing current-session history, missing completed-session trend, and missing recovery confirmation all lead to WAIT.

## Important implementation notes
The 200,000-toman paper ticket is not a promise that a broker will accept a live ticket. The existing equity cost model records a 5,000,000-rial (500,000-toman) minimum online buy size; a later live implementation must use the broker's actual instrument-specific minimums and fees. Costs also vary by instrument class, so the current 1.30% round-trip estimate is an intentionally provisional research default, not an execution quote.

## Deployment gates
1. Restore reliable, fresh, persisted quote ingestion. The last known blockers were broker-feed HTTP 403 and upstream TSETMC HTTP 530.
2. Persist intraday quotes with Tehran session identity, completed daily bars, fee assumptions, paper intents, simulated fills and marked equity.
3. Backtest without look-ahead bias and compare net results with buy-and-hold and a no-trade baseline across multiple regimes.
4. Only consider a guarded live adapter after out-of-sample results are positive after realistic fees/slippage and the broker's order/cancel/reconciliation lifecycle is verified.

Real order submission remains disabled.
