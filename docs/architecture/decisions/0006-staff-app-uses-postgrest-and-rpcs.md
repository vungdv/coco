# ADR-0006: The staff app reads through PostgREST and writes through staff RPCs; `place_order_line` is the ledger's in-database contract

- Status: Accepted
- Date: 2026-11-22 (from spec v1 §4); extended 2026-11-30 (spec v4 F3) and 2026-12-01 (spec v3.2 A2, v3.3 D3)

## Context and problem statement

The staff web app needs to read the day's orders live and to make a few structured changes (tick delivered, set, cancel, delete, note, add a walk-in). It signs in with Supabase Auth and holds only the anon key.

## Considered options

1. Every staff action goes through an Edge Function.
2. Reads through PostgREST with Row Level Security and Realtime; each write through one `security definer` SQL function (RPC) that checks `is_staff()` and calls the ledger's `place_order_line()`.

## Decision outcome

Option 2. Staff RPCs: `set_delivered` (order-board), `apply_order_command` (row-commands), `add_order` (walk-in). They are the only staff writes; staff have no insert, update or delete grant on `order_lines`. Each capability owns its RPC; the ledger owns `place_order_line()`, whose signature is its published in-database contract, executable by `service_role` only and covered by pgTAP.

### Consequences

- Good: the same JWT and RLS for reads and writes, no extra hop; the ledger's rules, lock and math stay in one function.
- Good: each staff capability calls the ledger only through its published function, not its tables (AGENTS.md P2).
- Bad: RPC transport errors are PostgREST JSON, not RFC 9457 Problem Details (risks TD-4); business outcomes come back in the body as `status`.
