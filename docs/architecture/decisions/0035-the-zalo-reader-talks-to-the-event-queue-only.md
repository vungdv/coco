# ADR-0035: The Zalo reader talks to the event queue only

- Status: Accepted; amended by [ADR-0038](0038-the-zalo-reader-publishes-only-messages.md)
- Date: 2026-12-20
- Amends: [ADR-0027](0027-the-zalo-reader-runs-as-its-own-app.md) (the reader hands its events to a Zalo channel that publishes them)

## Context and problem statement

The reader (`apps/zalo-reader`) was written for the time when it ran inside the Assistant. It handed what it read to a `Mediator` (`notify(event)`), and a `ZaloChannel` behind it wrapped each event, published it and tried again. The code still spoke of a "consumer", of the Order Assistant and of the ledger's idempotency key, though the two apps have met only in the queue since ADR-0027. The reader had one more name to know than the queue.

We decide what the reader should talk to.

## Decision drivers

- **The reader knows only the queue.** It reads Zalo Web and publishes events. Who reads them is no concern of its code (AGENTS.md P2).
- **Standard resilience patterns, not bespoke loops** (AGENTS.md P1): a retry with backoff is a wrapper that any queue can have.
- **A smaller change, not a rewrite.** The events, queues and logs stay as they are.

## Considered options

| Option | Deciding reason |
|---|---|
| 1. Keep the `Mediator` and `ZaloChannel`, and only reword the comments | The reader still hands "events about itself" to a middle part that knows the queue names and the wire format |
| **2. The reader publishes through one `EventQueue` port; the retry is a wrapper over it** | **Chosen** |

## Decision outcome

Option 2.

- **One port.** `EventQueue.publish(queue, event)` in `ports.py`, with the two errors that go with it. `SupabaseQueuePublisher` implements it. `Mediator`, `MessageReceived`, `Event` and `ZaloChannel` are removed.
- **The reader builds its events.** `ZaloReader` wraps each message and each state as a CloudEvent (`wire.py`, with a new `traceparent`) and publishes it to `inbox.zalo` or `reader.state`. It never reads from the queue.
- **The retry is a wrapper.** `RetryingQueue` (`retry.py`) implements the same port. A publish that fails with `QueueUnavailable` is tried again with backoff until it works. A stop ends the wait with `PublishAborted`; the reader then ends without publishing a state about it. The event is read again at the next start, as before.
- **Nothing outside the reader changes.** The events, the queue names, the JSON Schemas and the log lines are the same.

## Consequences

- Good: the reader's code has no word of the Assistant, a consumer or the ledger; a reader of the code sees one dependency to fake in tests.
- Good: the retry is tested alone, and works for any queue.
- Bad: `RetryingQueue.stop` is not on the port, so `main.py` holds the wrapper by its own type.
