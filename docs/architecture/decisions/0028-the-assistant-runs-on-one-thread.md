# ADR-0028: The Assistant runs on one thread

- Status: Accepted; amended by [ADR-0029](0029-the-assistant-does-not-follow-the-zalo-reader.md) and [ADR-0033](0033-the-assistant-answers-liveness-and-readiness.md)
- Date: 2026-12-19
- Amends: [ADR-0024](0024-the-readers-state-travels-in-the-queue.md) (the runner's main thread consumes `reader.state` while a second thread handles events)

## Context and problem statement

The Assistant's runner used two threads. One tried the events. The other read the Zalo reader's states, so that a fatal state could stop the process while a try was in progress (ADR-0024). Since [ADR-0027](0027-the-zalo-reader-runs-as-its-own-app.md) a fatal state stops only the reader, and the Assistant just shows it. Voice commands come through the queue too ([ADR-0026](0026-the-event-queue-lives-in-supabase-and-voice-uses-it.md)), so nothing else in the process needs a thread.

The second thread still has a cost: locks, a try that can be put back while it still runs, a late result that must be refused, and an error that must be carried from one thread to the other. We decide whether to keep it.

## Decision drivers

- **Simplicity**: no concurrency without a reason for it.
- **A stop loses nothing** ([order-intake](../../specs/order-intake/1.requirements.md) 1.3).
- **The reader's state stays true**: it is shown while it is at most 3 minutes old ([preorder](../../specs/preorder/1.requirements.md) 8.6).

## Considered options

| Option | Deciding reason |
|---|---|
| 1. Keep two threads | Its one remaining gain is a stop that does not wait for a slow try |
| 2. One thread, with `reader.state` as the last queue of the worker's `consume` | Queues are served in strict priority, so a busy inbox would hide the reader's state |
| **3. One thread that takes turns: the waiting reader states, then one event** | **Chosen** |

## Decision outcome

Option 3.

- **A turn** takes up to 10 reader states, repeats the status, and tries one inbox event. The limit keeps a day's backlog of states from holding up the first orders. While older states still wait, the status is not repeated, because the newest state is not known yet.
- **A stop lets the try in progress finish.** An event that waits for its retry goes back to the queue at once, with no try counted. The 5 second limit is gone, and so is the put-back of an event whose try still runs.
- **A second Ctrl+C or stop signal ends the process at once.** This is an unclean exit: the event is ready again when its lease ends.
- **An unreachable queue is waited out per turn**, whichever call of the turn it hits.

## Consequences

- Good: no locks or shared state in the Order Assistant, and no late result to refuse.
- Good: a stop no longer throws away a model call that the next start pays for again.
- Bad: a stop can take as long as one try: usually a few seconds, and about 50 seconds when the model call (20 s) and the `POST` (30 s) both run into their timeouts.
- Bad: during a slow try or a retry's wait, the status line is late by that long, at most about 2 minutes. That is within the 3 minutes of preorder 8.6. Longer timeouts or a longer backoff would need another look at it.
