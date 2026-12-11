# Independent external-signal consensus (Mofid adapter)

This module implements the same JSON contract as the Tabdeal external-signal research engine so both execution venues can later consume the same authorized source observations.

## Intake boundary
The module accepts normalized records only. It does not collect Telegram, X, websites, private groups, browser sessions or paid feeds. An upstream adapter must already have the rights to capture, process, retain and research the source data.

Every normalized signal must include an `independenceGroupId`. Different channels or pages operated by one analyst/publisher must share the same group ID. Unknown publisher identity is not treated as an independent vote.

## Consensus policy
- Cluster separately by market, instrument, quote unit, product type and timeframe.
- Reject stale, expired, malformed and low-confidence signals.
- Count at most one vote per independence group.
- Exclude any source group that issues both LONG and SHORT calls in the same cluster.
- Default research threshold: at least three independent groups and support ratio at least 0.67.
- Do not mix spot and derivatives.

## Performance policy
Source reputation is not inferred from followers, views, likes, claimed win rates or paid subscription status. Each source must be scored prospectively from first-seen timestamps using missed/expired entries and net realized R after the relevant fees, spread, slippage and (for derivatives) funding/borrow costs.

Consensus is a discovery feature only. It does not affect the native Mofid candidate rank, Paper eligibility, account state or order authority until the source lane demonstrates robust out-of-sample and forward-Paper results.
