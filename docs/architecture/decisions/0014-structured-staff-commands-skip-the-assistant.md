# ADR-0014: Structured staff commands go straight to the ledger; only free text goes through the Assistant

- Status: Accepted
- Date: 2026-11-30 (from spec v4 F3); extended 2026-12-01 (spec v3.2 F4, v3.3 D3)

## Context and problem statement

Spoken commands need the Assistant to understand them (ADR-0007). But a change made on a row already knows its order and op, a walk-in form already knows the name and number, and a recorded note already knows its order. Sending these through the Assistant adds latency and a dependency on a machine that may be off.

## Decision outcome

Row commands, the walk-in form and notes call staff RPCs (`apply_order_command`, `add_order`) that call the ledger directly, with `source = 'staff'`, a client-made command id as `external_id`, and `created_by = auth.uid()`. Free-text talk-bar commands still go through the queue and the Assistant.

### Consequences

- Good: results within 1 s (Q-PERF-6); they work when the Assistant is off; no name recognition for an order already on screen.
- Good: the ledger records which staff member made each line.
- Bad: two write paths from the web (queue and RPCs) to keep consistent in the result bar.
