# ADR-0032: The start logs what was wired and which systems answer

- Status: Accepted; amended by [ADR-0033](0033-the-assistant-answers-liveness-and-readiness.md)
- Date: 2026-12-19
- Amends: [ADR-0031](0031-one-status-per-intent.md) (the status line `[status] zalo=<state>` and `[status] voice=<state>`)

## Context and problem statement

At the start, the Assistant printed `[status] zalo=OK` and `[status] voice=OK`. That `OK` was a starting value, not a finding: nothing had been tried yet. With a revoked key or a missing model the console still said `OK`, until the next message met the problem.

After the start, the status line repeated what the log already said: each change of state is also one log line, with the fix. To print it, a callback went from `main.py` through `build` into each intent's status.

What the owner needs at the start was not shown: which Supabase project, models and limits the Assistant runs with, and whether those systems answer.

## Decision drivers

- **The start says something true and useful**: what runs, and what does not answer.
- **An outage does not stop the start** (ADR-0031).
- **Simplicity**: one place to look, the log, and no callback.

## Considered options

| Option | Deciding reason |
|---|---|
| 1. Keep the status line and add a start summary | The status line still repeats the log, and its first `OK` still proves nothing |
| **2. Remove the status line; log the wiring and one check of each system at the start** | **Chosen** |
| 3. As 2, and repeat the checks while the Assistant runs | The work itself already shows a failure within seconds of the next message. Repeated checks need a timer, or a second thread ([ADR-0028](0028-the-assistant-runs-on-one-thread.md)) |

## Decision outcome

Option 2.

- **`build` logs what it wired**: the queue and Order API clients, the Supabase address and the retry limits, then each intent with its model.
- **`dependencies.py` checks each system once**, before the first message: the event queue, the Order API, and each model in use. One log line each, `dependency name=… status=ok`, or an error with what is wrong.
- **A check changes nothing**: it writes no order, takes no message and asks the model no question. It has a short timeout, all of them together end within 10 seconds, and a failure never stops the start.
- **The status line and its callback are gone.** Each intent keeps its state, and each change is logged as before.

## Consequences

- Good: a wrong key, a function that is not deployed or a missing model is in the log at the start, before a message meets it.
- Good: the log says which project and models a run used.
- Bad: the start takes longer, normally a few seconds. With a system hanging, it takes 10 seconds at most: all are asked at the same time, and a check with no result by then has failed.
- Bad: the check of a hosted model proves the token, not the model's name. The first message still finds a wrong name.
- To do once, at the update: a script that looks for `[status]` in the console output must look for `pipeline_state` in the log.
