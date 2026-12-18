# ADR-0007: Spoken commands go through a queue and the Assistant

- Status: Accepted; its queue is superseded by [ADR-0026](0026-the-event-queue-lives-in-supabase-and-voice-uses-it.md); its "local model" may now be a hosted one, set per use ([ADR-0018](0018-one-model-adapter-for-every-use-of-the-model.md))
- Date: 2026-11-28 (from spec v3 E2, E3, E10)

## Context and problem statement

The chef speaks free text ("Lê Hương thêm 2"). Turning it into an order change needs a language model and name matching, which already exist in the Assistant on the shop's computer for Zalo messages.

## Considered options

1. The browser calls a cloud language model and writes the order.
2. The browser stores the command as a `voice_commands` row; the Assistant claims it through a REST API, understands it with the local model, applies it through the Order API, and reports the result back; the board shows the result through Realtime.

## Decision outcome

Option 2. One parser, one Order API and one audit trail for Zalo text and spoken text; no chat or command text goes to a cloud model; the browser never writes orders. The Assistant reaches the queue only through the Voice Command API (`claim`, `PATCH`), never the tables (AGENTS.md P2). Claims are atomic (`for update skip locked`) with a 2-minute lease.

### Consequences

- Good: the browser stays simple; a crash is safe (the lease and the Order API's replay).
- Bad: commands depend on a machine that may be off. A command waiting longer than the pickup wait shows "Trợ lý chưa nhận", stays queued, and can be dismissed. The walk-in form (ADR-0014) is the path that works without it.
