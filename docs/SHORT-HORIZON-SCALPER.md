# Short-horizon portfolio scalper (paper phase)

This is a research-only signal policy. It does not place, amend, or cancel broker orders.

## Initial operating defaults
- Evaluate each instrument on a 15-minute observation cadence; never force a trade just because a scan ran.
- Buy only a confirmed rebound after a short pullback while the broader four-hour trend remains positive.
- Sell one third of an existing position after the estimated round-trip cost plus a minimum net edge; paper-stop on a 2.5% adverse move.
- Initial paper ticket: 2,000,000 rial (200,000 toman), subject to available cash and whole-unit rounding.
- Per-symbol cooldown: 45 minutes; maximum two paper entries per instrument per session.
- Exclude fixed-income and unknown instruments from frequent trading.
- Reject stale quotes, wide spreads, insufficient history, and missing baselines.

## Non-negotiable deployment gates
1. The persisted broker quote feed must be fresh and reliably ingesting. Current known blockers are feed-ingest HTTP 403 and upstream TSETMC HTTP 530.
2. Run the policy in paper mode and retain quote, intent, simulated-fill, fee, and equity history.
3. Compare net results against buy-and-hold and a no-trade baseline over multiple market regimes.
4. Only after out-of-sample results are positive after realistic fees/slippage should execution integration be reconsidered.
5. Real order submission remains disabled. No broker order is authorized by this module.

The 15-minute cadence is a starting point, not an instruction to trade every 15 minutes. A 5-minute scan would amplify noise and should not be used until reliable tick-level history and spread-aware fills are available.
