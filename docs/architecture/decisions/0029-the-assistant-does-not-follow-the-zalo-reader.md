# ADR-0029: The Assistant does not follow the Zalo reader's state

- Status: Accepted; its status line is amended by [ADR-0031](0031-one-status-per-intent.md)
- Date: 2026-12-19
- Amends: [ADR-0024](0024-the-readers-state-travels-in-the-queue.md) (the runner consumes `reader.state`), [ADR-0027](0027-the-zalo-reader-runs-as-its-own-app.md) (the Assistant shows the reader's state, or "not running"), [ADR-0028](0028-the-assistant-runs-on-one-thread.md) (a turn takes the waiting reader states first, and repeats the status)

## Context and problem statement

The Zalo reader has been its own app since ADR-0027, yet the Assistant still knew a lot about it: its six states, how often it repeats them, and when its silence means that it stopped. The Assistant showed this on its status line and did nothing else with it. Handling an order never depended on it.

We decide whether the Assistant should keep following the reader's state.

## Decision drivers

- **Loose coupling**: the Assistant and the other apps meet only in the event queue and the CloudEvents it carries (AGENTS.md P2). The Assistant needs no detail of any app that publishes.
- **Simplicity**: the runner takes an event, tries it and ends it.
- **The owner can see that the reader has stopped.**

## Considered options

| Option | Deciding reason |
|---|---|
| 1. Keep showing the reader's state in the Assistant | Every new channel would add its own states and silence rules to the Assistant |
| **2. The Assistant consumes only its inputs; each app reports its own health** | **Chosen** |

## Decision outcome

Option 2.

- **The Assistant no longer consumes `reader.state`.** Its code for the reader's states is removed, and so is "not running".
- **A turn** only tries one inbox event. It no longer repeats the pipeline state: a state that is not OK is logged as an error once, when it changes.
- **The status line** is `[status] pipeline=<state> queued=<n>`.
- **The reader's state is in the reader's own log.**
- **The message event stays a contract.** The Assistant still tests that it reads every example of `intake.zalo.message.v1`.

## Consequences

- Good: a change to the reader's states no longer touches the Assistant, and a new channel adds only its inbox and its intent.
- Good: the runner loses the limit on states per turn, the age limit and the rule for a backlog of states.
- Good: the two apps no longer need clocks that agree.
- Bad: the Assistant's console no longer shows that the reader has stopped. The owner must look at the reader's own log.
- Bad: the error that says how to fix a lasting failure is logged only once, so it can scroll out of sight. Each failed try of a Zalo message still logs a warning, without the fix.
- Bad: no app consumes `reader.state` now. Until the reader stops publishing to it, the queue grows by 1,440 events a day, because the queue deletes an event only when it is acked. That is a change to `apps/zalo-reader` and its contract, and the events already waiting must be deleted once.
