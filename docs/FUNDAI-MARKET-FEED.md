# Fundai market feed (read-only)

Worker: `mofid-fundai-market-feed`

## Purpose

This service adds a Tehran-listed-fund market-data path to the Mofid research stack. It does not authenticate to Mofid, inspect brokerage account state, or submit/cancel orders.

## Schedule and scope

- Existing Cloudflare account Cron slot: `*/5 5-11 * * SAT,SUN,MON,TUE,WED` (UTC), sampling once every five minutes during the fund session. This is data collection, not a trading cadence.
- It examines up to 400 fund candidates from at most five company-catalog pages.
- A category-balanced sample of up to 50 candidates is sent to one initial market-watch request. The final watchlist selects up to six liquid funds, subject to category caps: up to two gold, two fixed-income, one equity and one alternative fund.
- Candidates with `session_open=false`, `is_trading_halted=true` or a halted trading state are excluded from the selected watchlist.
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

- The initial bootstrap requires at least 73 credits reported by `/me/`; if the balance is lower or unknown, the collector blocks the bootstrap.
- The maximum planned bootstrap is approximately 67 credits: up to five company-catalog credits, one trading-state request, one 25-credit market-watch request, and up to 36 credits for 60 daily bars across six funds.
- The planned bootstrap therefore leaves at least six credits at the minimum threshold. A newly issued key currently receives 100 trial credits according to Fundai's developer documentation.
- For six funds, the three streaming channels (quote, depth and flow) are expected to cost 3.6 credits per trading day in total (six symbols × three streams × 0.2 credits). The stream balance guard blocks subscriptions when the remaining/known balance is below the estimated daily cost plus a one-credit reserve.
- The collector reads Fundai's actual response credit headers and updates the D1 balance record when the service provides them.

These are API documentation rates and preflight estimates, not a guarantee of Fundai billing outcomes. Confirm actual balances in the Worker run state after the first authenticated call.

## Endpoints / status

The Worker has no public `workers.dev` or preview URL. Its health handler is available only through an authorized internal route while the Worker is not publicly exposed. All collected information is for research, backtesting and paper trading.

## Safety and readiness

- Uses only public market-data endpoints and a server-side Fundai API key.
- No Mofid username/password is used by this Worker.
- No Mofid account balances, holdings or open orders are read here.
- No trading recommendations are produced directly by this Worker.
- No online or offline broker order is submitted, cancelled or modified.
- Live execution remains locked until the independent Mofid account snapshot, instrument eligibility, quote freshness, rule engine, risk checks, one-shot UI order channel and broker reconciliation all pass.
