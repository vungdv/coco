# ADR-0024: The reader's state travels in the queue

- Status: Superseded; the Assistant's side by [ADR-0029](0029-the-assistant-does-not-follow-the-zalo-reader.md), the reader's side by [ADR-0038](0038-the-zalo-reader-publishes-only-messages.md)
- Date: 2026-12-18
- Amends: [ADR-0019](0019-order-assistant-reads-an-internal-message-queue.md) (the channels' link to the runner), [ADR-0021](0021-intake-queue-is-a-generic-event-queue.md) (what the queue carries)

## Context and problem statement

Every input of the Order Assistant reaches it through the event queue, except one. The Zalo reader's states (login needed, chat not found, browser failed, gave up) went from the reader to the Zalo channel and from there to `Runner.notify`, a direct call on the reader's thread. That was a second way in, beside the queue, with its own thread-safety rules ("never handles an event inline") and a test seam of its own.

## Decision drivers

- **One way in**: channels talk to the Order Assistant through the queue only ([ADR-0019](0019-order-assistant-reads-an-internal-message-queue.md)).
- **A stop must not wait for a try**: a model call can run for minutes, and a reader that gave up must stop the process at once.
- **A state is only true for the run that saw it**: the queue is on disk, a state is not.

## Considered options

| Option | Deciding reason |
|---|---|
| 1. Keep `Runner.notify` | A second way in, outside the queue |
| 2. Publish states to `reader.state`; the worker's thread consumes them with the inboxes | A fatal state waits behind the try in progress |
| **3. Publish states to `reader.state`; the runner's main thread consumes them** | **Chosen** |

## Decision outcome

Option 3.

- The Zalo channel wraps each `ReaderState` as an `intake.zalo.reader-state.v1` CloudEvent (`contracts/reader_state.py`) and publishes it to `reader.state`. Each has a new `id` and a new `traceparent`, so two equal states are two events.
- The runner's main thread consumes `reader.state` in the loop that already repeats the status. It shows the state, acks the event, and stops when the state is fatal. The worker's thread never reads that queue, and the two threads consume different queues.
- The main thread's wait in `consume` replaces the runner's control queue. A stop is noticed within one tick (`tick_seconds`, 1 s), as the worker's own wait already does.
- A state that cannot be read is logged and acked. It never stops the run.
- At start, before the reader runs, `drop_stale_states` acks what an earlier run left in `reader.state` without acting on it. Otherwise a fatal state of a crashed run would stop every restart.

## Consequences

- Good: no second way into the runner; `Runner.notify` and the control queue are gone.
- Good: a fatal state stops the process while a try is in progress, as before; the try's event goes back to the queue after `stop_timeout_seconds`.
- Bad: a state is on disk for a moment, and a crash between publish and ack leaves it for the next start to drop. Nothing is lost that mattered.
- Bad: a stop from a signal handler takes up to one tick to be noticed.
