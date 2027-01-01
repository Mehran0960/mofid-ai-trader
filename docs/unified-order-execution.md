# Unified Mofid order execution

## One front door

All future online and offline orders must enter through `mofid.unified_order_engine.evaluate_order_intent`. There must not be a second channel-specific strategy, approval path, or independent order scheduler.

The engine currently performs deterministic, side-effect-free pre-trade validation only. It never logs in, sends a network request, opens a ticket, clicks a submit button, creates a broker order, cancels an order, or changes the account.

## Flow

1. A strategy emits one immutable `OrderIntent` (symbol/ISIN, side, channel, limit price, quantity, idempotency key and expiry).
2. A read-only adapter collects timestamped `ExecutionEvidence` from Mofid and market sources.
3. The common engine validates identity, authentication, session/channel availability, quote freshness, price band/tick, lot bounds, minimum notional, cash/holdings, risk approval, global kill switch, idempotency and both online/offline order books.
4. A passing intent becomes `PREPARED_NOT_SUBMITTED`. This is not a broker order and not a promise the broker will accept it.
5. The later approved live release will call one transport adapter selected by channel and then enter reconciliation.

## Channel differences

- Online: continuous-trading session must be open.
- Offline: the broker's offline ticket must be positively verified. It may be staged outside continuous hours only after we agree the expiry, price-refresh and pre-open review rules.
- Both channels: read both order lists before submission. An existing or unclassified same-ISIN order blocks a duplicate on either channel.

## Hard rules

- Live submission is disabled in this release. `can_submit` and `live_submission_enabled` are always false.
- Previous UI submitters and one-time AYAR entrypoints are hard-blocked.
- An uncertain post-submit result must never trigger an automatic retry. It enters `UNKNOWN` and must be reconciled before another intent.
- A draft/order row does not mean filled. Future reconciliation must distinguish accepted, open, partially filled, fully filled, cancelled, rejected and expired.
- No credentials, balances, tokens, private order IDs or raw broker payloads are written to logs.

## Decisions for the next design review

Not guessed yet: when to choose online vs offline, after-hours price handling and expiry, order type and validity, re-pricing policy, cancel/replace rules, risk budget and position limits, daily limits, retry policy and operator approvals. Live adapters cannot be enabled until these are agreed and tested against Mofid's current broker contract.
