# Public-repository execution boundary

Status: SAFE RESEARCH / SIMULATION ONLY

The repository remains public by explicit owner choice. Therefore:

- Never add Mofid username, password, OTP seed, session cookie, bearer token, account identifier, or account snapshot to this repository.
- Never expose broker credentials to workflows triggered by `push`, `pull_request`, forks, issue comments, or any other public-repository event.
- Do not connect Mofid credentials or account-authenticated browser sessions to public-repository Actions.
- No Cloudflare Worker deployed from this public repository may expose an order-create, order-modify, order-cancel, or broker-authentication route.
- The existing market-data Workers may remain read-only and use narrowly scoped OIDC for public market-data ingestion only.
- Public CI may compile code, run unit tests, inspect public market data, and produce paper/simulation artifacts. It must not receive broker secrets.

## D1 intent schema

`migrations/0002_offline_intent_simulation.sql` is a schema proposal for non-executable research intents and sanitized audit events. It deliberately has no broker draft/order ID, submit state, credential field, raw broker payload, or command-dispatch table.

Allowed statuses: CREATED, VALIDATED, REJECTED, EXPIRED, SIMULATED.

There is no status that means "ready to submit". A simulated intent cannot be promoted to a broker order by a Worker or GitHub workflow.

## Release boundary

The following remain disabled and unimplemented in the public deployment:

1. Broker credential access.
2. Browser automation authenticated to the user's account.
3. Broker order submission or cancellation.
4. Any public endpoint that accepts an order instruction.
5. A scheduled poller that could convert a public-repository artifact into a broker action.

A future live system would require a separately controlled private execution environment, independently managed secrets, explicit account-owner release, broker-visible reconciliation, and a reviewed security model. This public repository is not that environment.

## Operational rule

If a workflow or Worker change could cause a broker write, do not merge or deploy it from this repository. Fail closed and keep the work in paper mode.
