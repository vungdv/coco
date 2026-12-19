# ADR-0021: Apply event-driven architecture to the Assistant

- Status: Accepted; its queue interface and rules are amended by [ADR-0023](0023-the-queue-is-a-standard-queue-and-the-worker-owns-its-state.md) (dedupe, retention, `checkpoint`, tries, delays, `recover`, `import_done` and the atomic `ack`). Where the queue lives is amended by [ADR-0026](0026-the-event-queue-lives-in-supabase-and-voice-uses-it.md). The journal is removed by [ADR-0030](0030-the-assistant-keeps-no-journal.md). Read the interface below as history
- Date: 2026-12-15; accepted 2026-12-15

## Context and problem statement

[ADR-0019](0019-order-assistant-reads-an-internal-message-queue.md) put a durable queue between the channels and the Order Assistant. The queue does more than queue:

- It knows domain words: outcome statuses, order ids, the stored order line and the channel `voice`.
- It sends results back by calling a function the channel registered (`subscribe`), so results are not messages.
- A result goes through two steps, `settle` and `close`, and `recover()` calls the handlers again to finish a step that a crash cut off.
- Parts also wake each other directly (`wake`, `EventQueued`), and the Zalo reader asks whether the queue holds a key before it sends a message.

So a new kind of consumer or result needs a change inside the queue, and the queue's surface is hard to hide.

## Decision drivers

- **One job**: the queue carries events. It knows no channel, intent, order or outcome.
- **Asynchronous by messages**: a producer never calls a consumer. Results are events too.
- **Durable**: an event survives a crash or a power cut and is delivered until it is acked.
- **Deduplicated, short-lived**: a repeated event is stored once. Done events are kept for days, not for good.

## Considered options

| Option | Deciding reason |
|---|---|
| 1. Keep ADR-0019 and only hide the internals | The queue still holds domain rules and still calls its consumers |
| **2. A generic queue in SQLite, with results as events** | **Chosen** |
| 3. Publish and subscribe, with a topic per event type and fan-out | Needs subscriptions to be stored and managed, for two readers of one event |
| 4. An external broker | Turned down in ADR-0019, and nothing has changed |

"Asynchronous" here means that parts exchange messages and do not call each other. It does not mean `asyncio`: each part keeps its own thread.

## Decision outcome

Option 2.

### The queue's one job

Keep CloudEvents on disk and hand each one to its consumer **at least once**, **in order** within a named queue, and **only once per key** on the way in.

```python
class EventQueue(Protocol):
    def enqueue(self, queue: str, event: CloudEvent) -> bool: ...   # False: already known, nothing stored
    def dequeue(self, queues: Sequence[str], *, wait: float = 0) -> Delivery | None: ...
    def checkpoint(self, delivery: Delivery, state: Any) -> None: ...
    def ack(self, delivery: Delivery, *, publish: Sequence[tuple[str, CloudEvent]] = ()) -> None: ...
    def nack(self, delivery: Delivery, *, delay: float = 0, count_attempt: bool = True) -> None: ...
    def depth(self, queue: str) -> int: ...                         # ready and in flight
    def recover(self) -> int: ...                                   # once, at start
    def import_done(self, items: Iterable[tuple[str, CloudEvent, float]]) -> int: ...  # older stores, at start
    def shutdown(self) -> None: ...
```

`Delivery` holds the event, the number of counted attempts, whether the last delivery was cut off by an unclean exit, the checkpoint, and a receipt that `ack`, `nack` and `checkpoint` check.

| Rule | What it means |
|---|---|
| Idempotent `enqueue` | The key is `(queue, source, id)`; CloudEvents makes `source` and `id` unique together. A known key stores nothing, whether the event is waiting, in flight or done and still retained |
| Order | First in, first out within one queue. A `nack` keeps the event's place, so newer events wait behind a retry |
| Priority | `dequeue` takes queues in priority order. While an earlier queue holds any event, also one waiting for its retry, later queues are not served. So while a voice command waits or is retried, no new Zalo message is taken |
| Blocking `dequeue` | It waits up to `wait` seconds and returns as soon as an event is due. No part wakes another |
| Atomic `ack` | Marks the event done, erases `data` and the checkpoint, and enqueues the `publish` events, all in one transaction. This is the [transactional outbox](#references) pattern in one database. The message text is private, so it goes as soon as the input is handled; the journal keeps the outcome |
| Retention | After `ack` the envelope stays for the retention period, so a later `enqueue` of the same key is refused. The period is `QUEUE_RETENTION_DAYS`, 7 by default, and the start is refused if it is shorter than a channel may send the event again (`BACKFILL_DAYS`, 3). Then the queue deletes it. An event that is not done is never deleted |
| `checkpoint` | Stores the consumer's own note on an in-flight event. A later delivery carries it. The queue never reads it |
| `recover` | Puts every in-flight event back, counts one attempt and marks it as cut off |
| `import_done` | Keeps events of an older store as done, so their keys are refused. It is the one way in for a store that predates the queue |

The states of one event. Blue states are open, green is done.

```mermaid
stateDiagram-v2
  direction LR
  [*] --> ready: enqueue
  ready --> inflight: dequeue
  inflight --> ready: nack, or recover at start
  inflight --> done: ack
  done --> [*]

  classDef active fill:#e3f0ff,stroke:#2f6fcf,color:#0b2a5c
  classDef done fill:#e3f6e8,stroke:#2e8b57,color:#0f3d22
  class ready,inflight active
  class done done
```

### Events and queues

| Queue | Event type | Producer | Consumer |
|---|---|---|---|
| `inbox.voice` | `intake.voice.command.v1` | Voice adapter | Order Assistant (first) |
| `inbox.zalo` | `intake.zalo.message.v1` | Zalo adapter | Order Assistant |
| `replies.voice` | `assistant.order.outcome.v1` | Order Assistant | Voice adapter |
| `journal` | `assistant.order.outcome.v1` | Order Assistant | Journal |

- **Return address.** An input that wants an answer names its reply queue in the CloudEvents extension attribute `replyto`. The voice command sets `replies.voice`. A Zalo message sets none, because the Assistant never answers on Zalo ([ADR-0011](0011-read-zalo-through-zalo-web.md)).
- **Outcome event.** `source` is `/assistant`, `id` is built from the input's `source` and `id`, `subject` is the input's `id`, and `traceparent` is the input's. `data` holds `status`, `reason`, `order_id` and the channel's answer (`result`), and, for the journal, the `channel` and when the input was made (`sent_at`).
- **One ack, all results.** The Order Assistant acks the input and publishes to `journal`, and to `replyto` when set, in one call. A crash leaves either the input to do again or both outcomes stored.
- **Contracts.** The three event shapes move to a `contracts/` package. Producers and consumers import it, not each other. `OutcomeStatus` moves there from the queue.

### Parts and flow

How one input travels and how its result comes back. The blue box is the one this ADR is about. Dotted arrows are results on their way back.

```mermaid
flowchart LR
  subgraph outsideIn ["Sources"]
    zweb["Zalo Web"]
    vapi["Voice Command API"]
  end

  subgraph asst ["The Assistant"]
    zalo["Zalo adapter<br/><small>channels/zalo</small>"]
    voice["Voice adapter<br/><small>channels/voice</small>"]
    queue[("Event queue<br/><small>intake_queue</small>")]
    oa["Order Assistant<br/><small>order_assistant</small>"]
    journal["Journal<br/><small>journal</small>"]
    publisher["Order API client<br/><small>order_publisher</small>"]
  end

  oapi["Order API"]

  zweb --> zalo
  vapi -->|claim| voice
  zalo -->|enqueue inbox.zalo| queue
  voice -->|enqueue inbox.voice| queue
  queue -->|dequeue inbox| oa
  oa --> publisher
  publisher --> oapi
  oa -.->|ack and publish outcomes| queue
  queue -.->|dequeue replies.voice| voice
  queue -.->|dequeue journal| journal
  voice -.->|PATCH answer| vapi

  classDef key fill:#1d4ed8,stroke:#93c5fd,stroke-width:4px,color:#ffffff
  class queue key
```

### Each part

Numbers in brackets, such as (3.5), are criteria of [order-intake](../../specs/order-intake/1.requirements.md).

**Zalo adapter.** Reads messages and enqueues every one, including those read again on startup from the last days. The message key is the event `id`, so the queue drops repeats. `SeenKeys` and `contains` go.

**Voice adapter.** It is a producer and a consumer, in its one thread:

1. Take a due reply from `replies.voice`, `PATCH` it and `ack`. On a failure worth retrying, `nack` with no counted attempt; the thread then waits with the Assistant's retry policy. A `409`, a `400` or a `422` is logged and acked, with today's `result_unknown` fallback for an older API.
2. Otherwise, when `depth` of both `inbox.voice` and `replies.voice` is 0, claim one command and enqueue it. One command is held at a time (3.5).
3. If `enqueue` returns False, the command was answered before: report `result_unknown` once (3.9).

**Order Assistant.** It calls `dequeue(["inbox.voice", "inbox.zalo"])`. With voice off it lists only `inbox.zalo`, so held commands wait untouched (3.10).

- Before each send to the Order API it stores the line with `checkpoint`. A later delivery finds it and sends it again without the model (1.5).
- It owns the try limit. A per-message failure is `nack`ed with a counted attempt. When no attempt is left, it acks with `retry_cap` outcomes, and the reason is `interrupted` when the last delivery was cut off (1.4). It checks this before it reads `data`, so an input that crashes the Assistant cannot do so for ever.
- The intent builds the answer for a given-up voice command, the same answer the voice channel builds today.
- The call to the Order API stays a direct call. It is the one effect of an input, it is safe to repeat (its idempotency key is unchanged), and its answer decides the fallback and the outcome.

**Journal.** A small consumer that writes one row per outcome to a `journal` table, without `result`, and acks. It runs on the Assistant's thread after each input and at start. A row is written once per input, so a crash between the write and the ack does no harm. The table is in the queue's file, created by the same migration, so the `audit` view keeps its columns and its file name and the operator's query does not change.

### The public surface

`intake_queue` exports `CloudEvent`, `Delivery`, `EventQueue`, `open_queue`, `StateError` and `SchemaVersionError`. The in-memory fake is `intake_queue.testing`. Every other module in the package is private, and a test refuses imports of them.

### What goes away

| Today | Instead |
|---|---|
| `put`, `take`, `release` | `enqueue`, `dequeue`, `nack` |
| `settle`, `close`, `subscribe`, outcome handlers | `ack` with `publish` |
| `mark_sent`, `line`, `sent` | `checkpoint` |
| `Outcome`, `OutcomeStatus`, `DEAD_LETTER`, `max_attempts` in the queue | The outcome event, and the Order Assistant's retry rules |
| `choose_head`, `PRIORITY_CHANNELS`, `skip` | The order of the queue names given to `dequeue` |
| `wake`, `EventQueued`, `SeenKeys` | Blocking `dequeue`, idempotent `enqueue` |
| `import_closed`, `get`, `stats` | A one-time import as done events and journal rows; `depth` and the journal |

### Data migration

Schema version 3, forward only:

| Version 2 row | Version 3 |
|---|---|
| `queued` or `processing` | `ready` or `inflight` in `inbox.<channel>`; the stored line becomes the checkpoint |
| `settled`, voice | Input `done`; one outcome event in `replies.voice` |
| `settled` or `closed`, any channel | A `journal` row (the row is written directly, not through the queue), and input `done` if it is still within retention |

### Order of migration

One PR per slice. Each passes the usual checks and updates its docs.

| # | Slice | Proof |
|---|---|---|
| 1 | Import `intake_queue` only through its package, make its modules private, add the import test | No behaviour change |
| 2 | `contracts/`: move the event shapes and `OutcomeStatus`; intents build the given-up answer | Same outcomes and answers |
| 3 | The new queue, schema 3 and its migration, the voice reply queue and the journal | One contract suite on SQLite and the fake; migration from a version 2 file; crash between each pair of steps; the end-to-end run |
| 4 | The Zalo adapter enqueues every message; `SeenKeys` goes | A restart with backfill saves nothing new (1.2) |

Slices 3 and 4 were built in one change: removing `get` left the reader no way to ask the queue for a key, so `SeenKeys` could not wait.

Slice 3 is large, because `ack` with `publish` replaces `settle` and `close` in the queue and in both its consumers at once.

### What this changes in earlier ADRs

This ADR amends the queue of [ADR-0019](0019-order-assistant-reads-an-internal-message-queue.md): rule 4, outcome routing, dead letters and retention (its open question 2). Its other rules stand.

### Consequences

- Good: the queue has one job and a small surface, and can be tested with no order words at all.
- Good: a new channel adds an adapter, an intent and, if it wants answers, a reply queue. The queue does not change.
- Good: storing a result and finishing its input is one transaction, so no code calls handlers again after a crash.
- Bad: the audit log is written a moment after the input is done, not with it. The outcome event waits in `journal` until it is written.
- Bad: the outcome status and reason are no longer columns of the queue, so dead-letter counts come from the journal.
- Bad: every message on screen is enqueued at every poll, and most are refused as known. At a few hundred messages a day this is a small indexed lookup each.
- Good: the queue stays small, because done events are deleted after the retention period. The `journal` table is the lasting record.
- Bad: an event sent again after the retention period is handled as new. The model runs again, and the Order API's idempotency key still stops a second order line. So the retention period must not be shorter than `BACKFILL_DAYS`, and `BACKFILL_DAYS=0` (the whole history) reads and sends old messages again.

## References

- [CloudEvents 1.0](https://github.com/cloudevents/spec), including extension attributes.
- G. Hohpe and B. Woolf, *Enterprise Integration Patterns*, Addison-Wesley, 2003: Return Address, Idempotent Receiver, Guaranteed Delivery.
- Transactional outbox: [microservices.io](https://microservices.io/patterns/data/transactional-outbox.html).
