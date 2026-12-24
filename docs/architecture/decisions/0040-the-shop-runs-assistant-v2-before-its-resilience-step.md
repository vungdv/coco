# ADR-0040: The shop runs assistant v2 before its resilience step, and the first assistant is retired

- Status: Accepted
- Date: 2026-12-23
- Gaps to close: [order-assistant tasks](../../specs/order-assistant/3.tasks.md#gaps-since-the-switch), tasks 6 to 11

## Context and problem statement

The shop ran the first assistant (`apps/assistant`). Its redesign, assistant v2 (`apps/assistant-v2`), now saves each Zalo decision in the order book, reads a message with the customer's open orders ([ADR-0039](0039-assistant-v2-reads-a-message-with-the-customers-open-orders.md)), waits for events, and stops after the event in hand. Its delivery plan said that no shop runs it until a resilience step has added retries, timeouts and a way to give up on an event ([plan](../../specs/order-assistant/3.task-assistant-v2-order-book.md#before-a-shop-runs-assistant-v2)).

The two cannot run side by side for one restaurant: both take events from `inbox.zalo` and `inbox.voice`, so each would handle some of the messages, each in its own way. So the shop runs one or the other. Which one, and what do the docs say about the gaps?

## Decision drivers

- **Better answers.** The owner judged v2's eval results better. With its guard, v2 makes no wrong action on the 109 Zalo messages and 81 spoken commands of its tuning sets ([evals](../agent-evals.md#what-the-evals-must-cover)). The guard also filters out noise before the model is asked: messages from other groups, messages with no sender, and messages that hold the model's own reply words.
- **One app to build and fix.** Every fix since the redesign started went into v2. Keeping the first one alive costs work for an app that is going away.
- **Specs describe what runs** ([WRITING-RULES §1](../../WRITING-RULES.md#1-purpose)). A criterion the running app does not meet must say so, with the task that will meet it.

## Considered options

| Option | Deciding reason |
|---|---|
| A. Keep the first assistant until v2's resilience step is built | The safe order the plan set. The shop keeps the weaker Zalo reading for weeks, and fixes go into two apps |
| **B. Run v2 now, and write down every gap as a task** | **Chosen.** The shop gets the better reading now. Each gap is named against the criterion it breaks, so nothing is hidden |
| C. Run both: the first assistant for voice, v2 for Zalo | Both consume both inboxes, so v2 would take spoken commands anyway. Splitting them needs a change to one app's inbox list, and two apps to run |

## Decision outcome

Option B. The shop runs assistant v2 for Zalo messages and spoken commands. The first assistant no longer runs anywhere.

- **The first assistant is retired.** Its code stays in `apps/assistant` until a later change deletes it, together with the docs that describe only it. Those docs carry a "retired" note: [the first assistant's design](../../specs/order-assistant/2.design-retired-assistant.md), the [model contract](../../specs/order-assistant/2.design-model-contract.md), and the plans of the [Supabase queue](../../specs/order-assistant/3.task-supabase-queue.md) and the [worker refactor](../../specs/order-assistant/3.task-worker-refactor.md).
- **The specs describe v2.** Each criterion that v2 does not meet stays as it is, as the target, with a note that names the [order-assistant task](../../specs/order-assistant/3.tasks.md#gaps-since-the-switch) that will meet it.
- **Spoken commands come first among the gaps.** v2 reads a command and removes it from the queue, but changes no order and sends the chef no answer.

## Consequences

- Good: customers' messages are read with their open orders and the v2 guard, which the evals show to be better.
- Good: one app to run, fix and document.
- Bad: **a spoken command does nothing.** v2 takes it from `inbox.voice`, prints its decision and acks it. The board gets no answer and, after 30 s, says the Assistant has not picked the command up. The chef must use the row commands or the walk-in form until task 6 is built.
- Bad: **a failure stops the run.** With no retries, a lost network, an Order API that is down, or an event the order book refuses (`422`) stops the Assistant. The event stays in the queue, and every event behind it waits until someone starts the Assistant again. An event the order book always refuses stops every start (task 8).
- Bad: **no call has its own timeout.** The libraries' defaults apply. A model call can wait up to 600 s, longer than the queue's 2-minute lease (task 8).
- Bad: **nothing shows the Assistant's health** but its terminal: no start checks, no pipeline state, no `/livez` or `/readyz` ([ADR-0032](0032-the-start-logs-what-was-wired-and-what-answers.md), [ADR-0033](0033-the-assistant-answers-liveness-and-readiness.md); task 9).
- Bad: **the printed line can hold a customer's words**: the model's `note` for a Zalo wish, and the customer's name in a spoken command (Q-SEC-4; task 7).
- Bad: the shop's own messages are read, where the first assistant left them out by default (preorder 5.2; task 10). There is no hosted model route ([ADR-0017](0017-order-extractor-model-is-configurable.md); task 11).
- Open: v2 asks the model through Pydantic AI directly, with no model adapter of its own and no provider-neutral contract ([ADR-0018](0018-one-model-adapter-for-every-use-of-the-model.md), [ADR-0034](0034-an-intent-asks-the-model-through-a-neutral-contract.md)). Whether v2 keeps those decisions, or a new ADR supersedes them, is settled when the hosted route is built (task 11).
