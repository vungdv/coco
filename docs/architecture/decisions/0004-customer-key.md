# ADR-0004: A customer is the caller's customer id, or the normalised name

- Status: Accepted
- Date: 2026-11-26 (from spec v2 D1; Assistant spec v2 U0)

## Context and problem statement

Display names collide ("Lan") and change. The ledger needs to know which lines belong to the same customer's order.

## Considered options

1. The name as written.
2. A caller-supplied `customer_id` (such as `zalo:<uid>`) when the caller has one, otherwise `lower(trim(customer_name))`.

## Decision outcome

Option 2. `orders.customer_id` is the key. The Zalo intake sends `zalo:<uid>`; staff and walk-in commands, which have no id, use the normalised name. The order shows the latest name sent.

### Consequences

- Good: renamed Zalo customers keep one order; two different "Lan"s on Zalo stay apart.
- Bad: a walk-in recorded by name and a Zalo order from the same person are two customers; the chef deletes one (walk-in 4.3 limit, voice-commands 4.3). There is no automatic merge.
- Bad: orders made before the switch to `zalo:<uid>` (2026-11-26) were keyed by name; the switch was timed for an evening with no open orders.
