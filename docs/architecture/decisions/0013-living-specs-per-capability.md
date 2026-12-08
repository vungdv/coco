# ADR-0013: Living specs per capability replace versioned spec files

- Status: Accepted
- Date: 2026-12-08

## Context and problem statement

Requirements were written as successive documents (`spec.md`, `spec.v2.md` … `spec.v4.md` in the web repo; `spec.md`, `spec.v2.md`, `spec.v3.md` in the Assistant repo), each saying "the earlier specs hold unless this one replaces them". Knowing what the system does today meant reading nine documents in order.

## Decision outcome

Follow [WRITING-RULES.md](../../WRITING-RULES.md): `docs/specs/README.md` is the big picture; each capability (a bounded context) has `1.requirements.md` (EARS criteria with stable IDs), `2.design.md` and `3.tasks.md`; cross-cutting quality requirements are in `docs/architecture/quality/`; decisions are ADRs. The nine versioned specs were merged into six capabilities (order-ledger, order-board, row-commands, walk-in, voice-commands, zalo-intake) and removed; git keeps them.

Every criterion that came from a versioned spec notes its old ID ("was v2 V5"), because tests and code comments still cite those IDs (risks TD-1).

### Consequences

- Good: one place per capability describes the running system; changes are deltas merged in the same PR as the code.
- Bad: until tests are renamed, traceability from a test to a criterion goes through the "was" notes.
