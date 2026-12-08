# ADR-0005: Integrations write through the Order API with an API key and a body idempotency key

- Status: Accepted
- Date: 2026-11-22 (from spec v1 §6.4; spec v2 D4)

## Context and problem statement

Other systems (first the Zalo Order Assistant, later its voice worker) must create and change orders. They run outside the browser and must never hold the database's service role key.

## Considered options

1. Integrations call the database directly with a service role key.
2. An Edge Function `POST /functions/v1/orders`, authenticated by a per-integration API key stored hashed, with the idempotency key `(source, external_id)` in the body.
3. The same, with the standard `Idempotency-Key` header.

## Decision outcome

Option 2. The Order API is the published contract between the Assistant and the ledger (AGENTS.md P2), described in `supabase/functions/orders/openapi.yaml`. Errors are RFC 9457 Problem Details. Keys are SHA-256 hashed in `api_keys` and revocable at once.

The idempotency key stays in the body rather than in an `Idempotency-Key` header because it is a domain fact: the Zalo message key or the command id names the order line for good, and it is stored on the line, unique per source. A header would carry the same value with no gain.

### Consequences

- Good: one write path for every integration; the service role key never leaves Supabase; replays are safe.
- Bad: a deviation from the `Idempotency-Key` header named in AGENTS.md P1.1 (risks TD-3). If a third-party caller arrives, accept the header as an alias of `external_id`.
- Bad: the API key is a shared secret rather than OAuth 2.0 client credentials; acceptable for one owner-run integration on the shop's computer (Q-SEC-2).
