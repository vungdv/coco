# Quality requirements

arc42 §10: the quality requirements that cut across capabilities, for whoever works across them. One file per [ISO/IEC 25010:2023](https://www.iso.org/standard/78176.html) characteristic that applies; each requirement is a quality attribute scenario with an ID.

| Characteristic | File |
|---|---|
| Functional suitability | Not a file: it is what each capability's `1.requirements.md` states. |
| Performance efficiency | [performance.md](performance.md) |
| Compatibility | [compatibility.md](compatibility.md) |n/a: a local file, no interface | |
| Interaction capability | [interaction.md](interaction.md) |
| Reliability | [reliability.md](reliability.md) |Q-REL-1–4 | |
| Security | [security.md](security.md) |Q-SEC-4, Q-SEC-7, Q-SEC-10 | |
| Maintainability (with observability) | [maintainability.md](maintainability.md) |
| Flexibility | [flexibility.md](flexibility.md) |n/a: runs where the Assistant runs | |
| Safety | Not applicable: the product cannot harm people or property. A wrong portion count is a functional error, guarded by Q-INT-7. |n/a | |

## The 25010 walk

Each capability against each characteristic: the requirements that constrain it, or why none applies. Re-walk on a milestone, an incident, a new integration or data type, more users, or a new regulation.

| | order-ledger | order-board | row-commands | walk-in | voice-commands | preorder | restaurants | order-intake | monitoring |
|---|---|---|---|---|---|---|---|---|---|
| Performance | Q-PERF-3, Q-PERF-7 | Q-PERF-1–4, Q-PERF-7 | Q-PERF-6 | Q-PERF-6 | Q-PERF-5 | n/a: minutes of delay are acceptable for a pre-order; covered by the intake SLO | the other capabilities' targets, with the restaurant filter | n/a: minutes of delay are acceptable for a pre-order; voice's lease is slice 2 | n/a: a late number harms no order; how fast a problem is told is monitoring 4.1–4.4 |
| Compatibility | Q-CMP-2 | Q-CMP-1 | Q-CMP-1 | Q-CMP-1 | Q-CMP-1, Q-CMP-2 | Q-CMP-2 | Q-CMP-2 | n/a: a local file, no interface | n/a: standard names, stated in its design |
| Interaction | n/a: no user interface | Q-INT-1–6 | Q-INT-2, Q-INT-5, Q-INT-7 | Q-INT-2, Q-INT-7 | Q-INT-2, Q-INT-7 | Q-INT-7 | n/a: no screen beyond the board's "no access" | n/a: the log of its health is preorder's | n/a: not a staff screen; used on a computer |
| Reliability | Q-REL-2, Q-REL-6 | Q-REL-6 | Q-REL-2 | Q-REL-2 | Q-REL-2, Q-REL-3, Q-REL-4, Q-REL-5 | Q-REL-1–4 | Q-REL-2, per restaurant | Q-REL-1–4 | Q-REL-1, Q-REL-3 |
| Security | Q-SEC-1, Q-SEC-2, Q-SEC-4, Q-SEC-5, Q-SEC-8 | Q-SEC-1, Q-SEC-3, Q-SEC-8 | Q-SEC-1, Q-SEC-5, Q-SEC-7, Q-SEC-8 | Q-SEC-1, Q-SEC-7, Q-SEC-8 | Q-SEC-1, Q-SEC-2, Q-SEC-4, Q-SEC-6, Q-SEC-7, Q-SEC-8, Q-SEC-9 | Q-SEC-2, Q-SEC-4, Q-SEC-6, Q-SEC-7, Q-SEC-9 | Q-SEC-1, Q-SEC-2, Q-SEC-4, Q-SEC-8 | Q-SEC-4, Q-SEC-7, Q-SEC-10 | Q-SEC-2, Q-SEC-4 |
| Maintainability | Q-MNT-1–4 | Q-MNT-2–4 | Q-MNT-2–4 | Q-MNT-2–4 | Q-MNT-1–4 | Q-MNT-1–4 | Q-MNT-2–4 | Q-MNT-1–4 | Q-MNT-1–4 |
| Flexibility | n/a: hosted by Supabase | Q-FLX-1, Q-FLX-3 | n/a: part of the board | n/a: part of the board | Q-FLX-2 | Q-FLX-2 | n/a: hosted by Supabase | n/a: runs where the Assistant runs | n/a: runs where the Assistant runs |
| Safety | n/a (above) | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a |

Last walked: 2026-12-25, for monitoring (proposed) and the dead-letter queue (Q-SEC-10 now allows a given-up message 14 days); before that 2026-12-13, when the intake queue was built (order-intake, Q-SEC-10); before that 2026-12-09 (restaurants, Q-SEC-8).
