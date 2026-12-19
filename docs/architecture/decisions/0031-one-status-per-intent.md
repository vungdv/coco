# ADR-0031: One status per intent, and the status line does not ask the queue

- Status: Accepted; its status line is superseded by [ADR-0032](0032-the-start-logs-what-was-wired-and-what-answers.md)
- Date: 2026-12-19
- Amends: [ADR-0029](0029-the-assistant-does-not-follow-the-zalo-reader.md) (the status line is `[status] pipeline=<state> queued=<n>`)

## Context and problem statement

The Assistant shows the owner whether it can turn inputs into orders. Its status line dates from when the Assistant also read the Zalo group, and two things were left over from then:

- **Two kinds of status.** `pipeline=` was the state for Zalo messages only, and `voice=` the state for spoken commands. Only the first was also logged as an error with how to fix it.
- **`queued=<n>`, the Zalo messages waiting.** Since [ADR-0026](0026-the-event-queue-lives-in-supabase-and-voice-uses-it.md) the queue is in Supabase, so this number needs a call to Supabase. The call was made at the start and on each change of state, so also when the change was that Supabase is down.

That call failed with Supabase, and did harm in two places:

- At the start, the Assistant ended with an error instead of waiting for Supabase to come back.
- When an order could not be sent, the message was not handed back to the queue. It then held up every Zalo message behind it until its lease ended, up to two minutes, instead of being tried again after about two seconds. No order was lost.

We decide what the status line shows.

## Decision drivers

- **A failure can be shown while it lasts.** The status must not need the system that failed.
- **Simplicity**: both intents work the same way, so one kind of status is enough.
- **The owner can see that orders pile up.** This driver speaks for keeping the number.

## Considered options

| Option | Deciding reason |
|---|---|
| 1. Keep the number, and leave it out when the queue does not answer | The call still runs inside a try, and can take up to its 30-second timeout. The number is also old as soon as it is shown, because it changes only with the state |
| **2. One state per intent, and no number** | **Chosen** |

## Decision outcome

Option 2.

- **The status line is `[status] zalo=<state>` and `[status] voice=<state>`.** Both are shown at the start, and each again when it changes.
- **Both are logged.** A state that is not OK is logged once, as an error that names the channel and how to fix it.
- **The status calls nothing.** `queued=<n>` is gone, and so is the `DepthQueue` interface. The Assistant needs only the `EventQueue` port.
- **The Event Queue API keeps `depth`.** Tests use it, and so will the queue depth metric ([TD-5](../risks.md)).

## Consequences

- Good: an outage of Supabase no longer stops the Assistant at the start, and a message that could not be sent is tried again after the normal wait.
- Good: a failure of spoken commands is now in the log, with how to fix it.
- Good: a new channel gets its status line by adding its intent.
- Bad: the console no longer shows how many Zalo messages wait. A state that is not OK still says that they do.
- Bad: one outage can now be logged twice, once for each intent.
- To do once, at the update: a script that looks for `pipeline=` in the console output must look for `zalo=`.
