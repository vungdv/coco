# ADR-0015: Delete is a soft delete, separate from cancel

- Status: Accepted
- Date: 2026-11-28 (from spec v3 E8)

## Context and problem statement

"The customer said no" and "this order should never have existed" (a misheard name, a duplicate) need different outcomes on the list, and lines are immutable (ADR-0003).

## Decision outcome

A new op, `delete`, stores a line with change `-sum` and sets `orders.deleted_at` and `deleted_by`. Deleted orders leave the list and the counts; their lines stay. The unique open-order index excludes deleted orders, so a new add starts a new order. `cancel` is unchanged: total 0, still listed, muted. Only staff (row commands, voice) delete; Zalo never sends `delete`.

### Consequences

- Good: mistakes disappear without losing history; a database admin can restore one.
- Bad: two similar ops; the UI must make the difference clear (confirmation taps, different result text).
