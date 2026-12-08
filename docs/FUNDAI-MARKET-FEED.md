# Fundai market feed (read-only)

Worker: `mofid-fundai-market-feed`

## Purpose

This service adds a Tehran-listed-fund market-data path to the Mofid research stack. It does not authenticate to Mofid, inspect brokerage account state, or submit/cancel orders.

## Schedule and scope

- Existing Cloudflare account Cron slot: `*/2 5-11 * * SAT,SUN,MON,TUE,WED` (UTC); code additionally restricts collection to the Tehran fund session.
- It selects up to six liquid listed-fund candidates, using turnover and category caps.
- It consumes Fundai SSE streams for quotes, order-book depth and individual net flow.
- It persists source timestamps, stale flags, prices, turnover, volume, trade count, and net-flow values to the existing `mofid-equity-shadow` D1 database.
- Initial bootstrap also stores up to 60 daily observations per selected fund when the available credit balance permits.
- No new Cron was added beyond the existing five-slot account limit.

## API key

Create a Fundai API key from the official developer/account area: <https://fundai.ir/developers>

Store it only as a Cloudflare Worker Secret named `FUNDAI_API_KEY` on this Worker. Do not send it in chat and do not put it in this public repository or GitHub Actions secrets.

Direct Cloudflare settings page:
<https://dash.cloudflare.com/10dc992b8d84b77f509975e21ce5499d/workers/services/view/mofid-fundai-market-feed/production/settings>

The Worker first reads `/me/` to verify key status, credits and sandbox/live-data status. It makes no paid API requests when the key is absent or reports sandbox mode.

## Cost controls

The collector requires at least 70 remaining credits before its initial `/market/watch/` bootstrap. The current bootstrap is capped at up to 50 fund candidates, a single 25-credit market-watch request, up to 60 daily bars for six selected funds, and a minimum credit reserve. It selects no more than six funds for ongoing streams.

For six funds, the three streaming channels (quote, depth and flow) are expected to cost 3.6 credits per trading day in total (six symbols × three streams × 0.2 credits). A preflight balance guard prevents stream setup when the remaining credit estimate is too low. The actual charged/remaining values are read from Fundai response headers and stored in D1 when provided.

These are API documentation rates and preflight estimates, not a guarantee of Fundai billing outcomes. Confirm actual balances in the Worker health/run state after the first authenticated call.

## Endpoints / status

The Worker has no public `workers.dev` or preview URL. Its health handler is available only through an authorized internal route while the Worker is not publicly exposed. All collected information is for research, backtesting and paper trading.

## Safety and readiness

- Uses only public market-data endpoints and a server-side Fundai API key.
- No Mofid username/password is used by this Worker.
- No Mofid account balances, holdings or open orders are read here.
- No trading recommendations are produced directly by this Worker.
- No online or offline broker order is submitted, cancelled or modified.
- Live execution remains locked until the independent Mofid account snapshot, instrument eligibility, quote freshness, rule engine, risk checks, one-shot UI order channel and broker reconciliation all pass.
