# ADR-0043: The review of corrected orders reads them as a signed-in member of staff

- Status: Proposed
- Date: 2026-12-27

## Context and problem statement

[Layer 3 of the evals](../agent-evals.md#layer-3-learn) needs a list of the orders that staff changed after the Assistant wrote them. The owner reviews it each week with a command on their own computer. To judge a correction, the reviewer must read the customer's message. How does the command get the orders?

## Decision drivers

- **Chat stays private** (Q-SEC-4, Q-SEC-10). No new copy of customers' messages, and none in a log.
- **An integration never gets an order's lines, messages or names** ([order-ledger](../../specs/order-ledger/1.requirements.md) non-goals and 11.3).
- **Published contracts only** (AGENTS.md, Principle 2).

## Considered options

| Option | Deciding reason |
|---|---|
| A. The Order API answers corrected orders to the restaurant's API key | It breaks order-ledger 11.3. The key is on the shop's computer, and keys have no scopes, so each one could then read customers' messages |
| B. A page in the web app | A new screen for one reviewer, who is also the developer. The step to take if someone at the shop reviews instead |
| **C. The command signs in as staff, and reads the read model that the board reads** | **Chosen.** This person can already read these messages on the board. Row Level Security limits the read to their restaurant, and the ledger does not change |

## Decision outcome

Option C.

- **Sign-in** is Supabase Auth with email and password, as on the board. The command asks for both each time, keeps neither, and ends its sign-in when it is done.
- **The read** is a `GET` of `orders` with embedded `order_lines` through PostgREST, the read model of the [order ledger design](../../specs/order-ledger/2.design.md#contracts).
- **The list** goes to a terminal only. The command refuses to run when its output goes to a file or a pipe, and it saves nothing.

## Consequences

- Good: no new access, endpoint or stored data.
- Good: removing the person's membership also ends their access to the review.
- Bad: the read model has a second reader, so a change to its columns must now keep the command working too.
- Bad: the command remembers nothing. A mistake is recorded only by the test case made from it.
