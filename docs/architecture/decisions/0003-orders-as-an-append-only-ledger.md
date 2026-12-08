# ADR-0003: Orders as an append-only ledger of immutable lines

- Status: Accepted
- Date: 2026-11-26 (from spec v2 D2, D3, D4, D5, D7)

## Context and problem statement

Customers change their pre-orders ("bớt 1 phần", "hủy đơn"). In v1 an order was one row updated in place by `(source, external_id)`. That loses what the customer asked for and when, and two concurrent updates can overwrite each other.

## Considered options

1. Keep one row per order and update its quantity.
2. An order header plus immutable lines; the total is the sum of the lines' signed changes.

## Decision outcome

Option 2. `orders` holds the customer, the day and the delivery state; `order_lines` holds one row per message or command, never updated (an `UPDATE` trigger refuses it). A customer has at most one open order per day (unique partial index). Every write goes through `place_order_line()`, which takes a per-(customer, day) advisory lock, finds or creates the open order, computes the change (`add +x`, `reduce -min(x, sum)`, `set x - sum`, `cancel -sum`) and inserts the line. A total of 0 is a cancelled order that stays listed. A replay of the same key and content is a no-op; the same key with other content is a conflict.

### Consequences

- Good: a full audit trail; no lost updates; idempotent retries; the kitchen sees every message that shaped an order.
- Bad: the v1 behaviour "update in place" (S18) is gone: a changed message with the same key is a `409` conflict.
- Bad: the migration needed an expand/contract rollout; the v1 compatibility functions are still to be dropped (risks TD-7).
