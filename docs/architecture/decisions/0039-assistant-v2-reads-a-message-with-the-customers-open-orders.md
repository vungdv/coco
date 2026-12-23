# ADR-0039: Assistant v2 reads a Zalo message with the customer's open orders, as they stood when it was written

- Status: Accepted
- Date: 2026-12-23
- Delivered by: [slices 4 and 5](../../specs/order-assistant/3.task-assistant-v2-order-book.md) of the assistant v2 order book plan

## Context and problem statement

Assistant v2 (`apps/assistant-v2`) reads each Zalo message on its own. A message such as "À 6s nhé" ("oh, 6 portions then") corrects an order the customer placed earlier, but the model cannot see that order. So it reads the message as a new order, or as nothing. [The component view](../../specs/order-assistant/2.design-assistant-v2-order-book.md#4-change-2-read-the-message-with-the-customers-open-orders) plans to show the model the customer's open orders. This ADR settles four questions it leaves to the build:

1. What context the model gets.
2. How the Order API answers the read.
3. Which side works out the orders as they stood when the message was written, not as they are now.
4. Which part of assistant v2 calls the read.

## Decision drivers

- **Standard interfaces** (AGENTS.md P1). Integrations reach the order book through the Order API with an API key ([ADR-0005](0005-integrations-write-through-the-order-api.md)).
- **One owner per rule** (AGENTS.md P2). The order ledger owns line math: how lines add up to a total ([order ledger design](../../specs/order-ledger/2.design.md#line-math)).
- **The model sees what stood when the message was written.** With a backlog, or a message read again after a restart, the orders may already hold this message's line or later ones.
- **Evals stay reproducible.** An eval case gives the same input to the model on every run ([ADR-0037](0037-pydantic-evals-grades-the-redesigned-assistant.md)).
- **Chat stays private** (Q-SEC-4). The model gets days and totals only: no name, no id, no message.

## Considered options

### 1. What context the model gets

| Option | Deciding reason |
|---|---|
| **1a. The customer's open orders, loaded before the turn** | **Chosen.** They hold the result of every earlier message and every staff change. The Order API is already the order book's published contract, and nothing new is stored |
| 1b. The customer's earlier messages of the day, carried in the event by the Zalo reader | Covers an order split over two messages, which open orders miss. It changes the reader's event contract. An option for later, if the evals show such misses |
| 1c. A history table that the Assistant keeps in Supabase | A new cloud copy of customers' words, with its own retention and access rules |
| 1d. A tool the model calls to get the open orders | A 7B model calls tools unreliably, the guard needs the same orders, and an eval case would depend on the model's calls |

### 2. How the Order API answers the read

| Option | Deciding reason |
|---|---|
| **2a. `GET /orders?customer_id=…&from=…` on the Order API** | **Chosen.** A filtered read of the collection the API already writes to (RFC 9110), with the same key, rate limit and Problem Details (RFC 9457) as `POST` |
| 2b. `GET /customers/{customer_id}/orders` in a new Edge Function | It invents a customer resource that the ledger does not have: a customer is a key on `orders` ([ADR-0004](0004-customer-key.md)). Its one gain is that `/orders` keeps answering `405` to a `GET`, so the current assistant's readiness check keeps working |
| 2c. PostgREST: `/rest/v1/orders` or `/rest/v1/rpc/…` | PostgREST needs a JWT role, and the shop's computer has an API key. The table layout would become the contract that another context reads, which [ADR-0005](0005-integrations-write-through-the-order-api.md) and AGENTS.md P2 rule out |
| 2d. The ledger publishes order events, and the Assistant keeps its own copy of the orders | An event stream and a copy of the orders on the shop's computer, with catch-up after downtime. Far more than one read needs |

### 3. Which side works out the orders as they stood

| Option | Deciding reason |
|---|---|
| 3a. The Assistant gets every line and filters them: drop the lines placed later and this message's own line, then add up the rest | The Assistant would repeat the ledger's line math, and the contract must expose every line's details. It cannot see an order that staff ticked delivered after the message was written |
| **3b. The Order API takes a time, `placed_before`, and answers the orders as they stood then** | **Chosen.** The line math stays in the database function that owns it. The answer holds totals, not lines. The database also knows when an order was delivered or deleted, so an order delivered after the message still appears |
| 3c. The `Accept-Datetime` header of Memento (RFC 7089) | The HTTP standard for reading a resource as it was. It expects a TimeGate and a URL for each version, which nothing here has. Heavy for one query |

### 4. Which part of assistant v2 calls the read

| Option | Deciding reason |
|---|---|
| **4a. The turn, through the `OrderBook` port, after `guard.before`** | **Chosen.** The worker stays unaware of event kinds, as it is today. A message that the guard stops costs no read, and the call is inside the turn's span. An eval case passes a fake `OrderBook` that returns the case's orders |
| 4b. The worker loads the orders and passes them to the turn | The worker would have to know which kinds need orders, or every kind's handler would grow a step that loads context. Every message would cost a read, including the ones the guard stops |

## Decision outcome

Options 1a, 2a, 3b and 4a.

- **The read.** `GET /orders?customer_id=<id>&from=<day>&placed_before=<RFC 3339 time>`, with the restaurant's key and `traceparent`. `placed_before` is optional. Without it the answer is the orders as they are now.
- **What "as they stood" means.** An order counts if:
  - it was open at `placed_before`: not delivered and not deleted then;
  - its delivery day is `from` or later;
  - it has at least one line placed strictly before `placed_before`.

  Its total is the sum of those lines' changes.
- **This message's own line is left out by the time alone.** The Assistant sends the event's `time` as `placed_before`. It also sends that time as the line's `placed_at` (preorder 5.4), so the strict "before" leaves the line out on a replay too.
- **What each order carries.** Each order in the answer carries:
  - its delivery day;
  - its total as of that time;
  - how many of those lines change its portions (add, reduce, set or cancel).

  It carries no lines, no messages and no names. The Assistant leaves out an order whose lines are all notes: chat that opened an order of 0 (preorder 2.6) is not an order the customer made.
- **Who calls it.** The Zalo turn calls `OrderBook.open_orders` after `guard.before` and only for a message with a `subject`. `zalo/prompt.py` writes the orders as a block of days and totals before the message. A message with no `subject` gets no block (preorder 4.13). A spoken command loads nothing.
- **A message with no `time`.** Assistant v2 does not read it at all: with no time it cannot tell which day "mai" means, so the turn gives no usable answer. The Zalo reader always sets `time`. `placed_before` stays optional for other callers, who then read the orders as they are now.

## Consequences

- Good: a correction, an addition or a cancel with no day or no number is read against the order it changes.
- Good: line math has one owner. The answer exposes no line details, and nothing new is stored.
- Good: the gap in [design 4.2](../../specs/order-assistant/2.design-assistant-v2-order-book.md#42-which-orders-and-as-of-when) closes. An order delivered after the message was written still appears.
- Good: the snapshot is tested where it is computed, in pgTAP next to `place_order_line`.
- Bad: once the read is deployed, the current assistant's readiness check gets `401` instead of `405` and reports the Order API as not ready, though writing still works. The fix is slice 3, which is deferred.
- Bad: each Zalo message with a `subject` now makes two calls to the Order API, a read and a write. Both count against the key's limit of 60 a minute.
- Bad: an order split over two messages is still missed (option 1b).
- Bad: the total is the sum of the stored changes of the lines placed before the time. A set, reduce or cancel stores its change against the total when it was stored. When a message was stored after a later one, because of a backlog, the total as of a time between them may differ from any total the order had.
- To do before slice 4 starts: rewrite these to match this decision:
  - order ledger 11.1 and 11.2: the answer is as of `placed_before`, with totals and no lines;
  - design 4.2 and the contract sketch in design 5;
  - the "done when" of slices 4 and 5.
