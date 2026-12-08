# ADR-0001: Record architecture decisions

- Status: Accepted
- Date: 2026-12-08

## Context and problem statement

Decisions were kept in tables inside versioned specs (`spec.v2.md` D1–D7, `spec.v3.md` E1–E10, and so on). When a later spec changed a decision, the reader had to merge several documents in their head to know what holds today.

## Decision outcome

Record each trade-off, restructure or architecturally significant choice as one ADR in MADR format in this folder, numbered in order. ADRs are immutable: a later ADR supersedes an earlier one, and the only edit allowed is the superseded ADR's Status line. ADRs 0002–0011, 0014 and 0015 record decisions taken in the former specs, with the date they were taken and the spec IDs they come from.

### Consequences

- Good: one place to find why the system is built as it is; capability designs link here instead of repeating the reasoning.
- Bad: small, capability-local choices also need an ADR when they are trade-offs; tuning values stay in each `2.design.md`.

## More information

[MADR](https://adr.github.io/madr/); [WRITING-RULES.md](../../WRITING-RULES.md) §5.
