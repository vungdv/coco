# ADR-0038: The Zalo reader publishes only messages

- Status: Accepted
- Date: 2026-12-21
- Supersedes: [ADR-0024](0024-the-readers-state-travels-in-the-queue.md) (the reader's side: states go to `reader.state`)
- Amends: [ADR-0027](0027-the-zalo-reader-runs-as-its-own-app.md) (the reader-state event is a published contract; the reader publishes its state on a change and every minute), [ADR-0035](0035-the-zalo-reader-talks-to-the-event-queue-only.md) (the reader wraps each state as a CloudEvent)

## Context and problem statement

The Zalo reader (`apps/zalo-reader`) publishes each message it reads to `inbox.zalo`, and its state to `reader.state` on every change and again every minute. Since [ADR-0029](0029-the-assistant-does-not-follow-the-zalo-reader.md) no app reads `reader.state`. The queue grows by 1,440 events a day, every trace backend shows a `publish reader.state` trace each minute, and the reader's own log is already where an operator looks for its state.

We decide where the reader's state goes.

## Decision drivers

- **The queue carries work.** An event on it should be something a consumer acts on.
- **One place to look.** The operator already reads the state in the reader's log (README §2).
- **Preorder 8.2 still holds.** The reader reports its state on a change and every minute; only where it reports changes.

## Considered options

| Option | Deciding reason |
|---|---|
| 1. Keep publishing to `reader.state` | Events nobody reads, which pile up and cost a publish each minute |
| 2. Publish only on a change | Still a queue nobody reads, and the 8.2 heartbeat is lost |
| **3. Log the state; publish only messages** | **Chosen** |

## Decision outcome

Option 3.

- **The reader publishes to `inbox.zalo` only**, and only when a poll finds a new message. A poll with nothing new publishes nothing.
- **The state is a log line.** `reader_state state=<state> fatal=<True|False>`, on a change and again every minute (preorder 8.2), and with `fatal=True` before the reader exits (preorder 8.5). With telemetry on, the line goes to the log backend like every other.
- **The contract `intake.zalo.reader-state.v1` is retired.** Its JSON Schema and examples are removed from `apps/zalo-reader/contracts/`, with `state_event` and `ReaderState`. No app consumed it, so no deprecation window is needed. Events already in `reader.state` stay until someone purges the queue.

## Consequences

- Good: the queue and the traces hold only messages; there is no queue nobody reads.
- Good: one less event type to keep valid against a schema.
- Bad: an app that later wants to follow the reader cannot subscribe to its state. It needs a new contract, such as a health endpoint or a new event, and an ADR.
