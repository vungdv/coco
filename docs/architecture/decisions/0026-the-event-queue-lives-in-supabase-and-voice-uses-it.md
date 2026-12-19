# ADR-0026: The event queue lives in Supabase, and voice commands use it

- Status: Accepted; the journal it keeps is removed by [ADR-0030](0030-the-assistant-keeps-no-journal.md)
- Date: 2026-12-18
- Supersedes: the queue half of [ADR-0007](0007-voice-commands-go-through-a-queue-and-the-assistant.md) (the `voice_commands` table and the Voice Command API). Amends [ADR-0021](0021-intake-queue-is-a-generic-event-queue.md) (where the queue lives).

## Context and problem statement

Two queues exist. Zalo messages go to the SQLite event queue on the shop's computer ([ADR-0021](0021-intake-queue-is-a-generic-event-queue.md)). Spoken commands go to the `voice_commands` table in Supabase, and the Assistant claims them through the Voice Command API, then copies each into the SQLite queue ([ADR-0007](0007-voice-commands-go-through-a-queue-and-the-assistant.md), [ADR-0019](0019-order-assistant-reads-an-internal-message-queue.md)). So a voice command is stored twice, claimed twice, and answered by a separate path (a `PATCH` on its row).

The queue is also bound to one computer. Two Assistants cannot share it, and the Zalo reader cannot run apart from the Assistant. [The Assistant design](../../specs/order-assistant/2.design.md#the-event-queue-stays-generic-so-it-can-move-out-of-the-assistant) already plans to move it. We choose where it goes, and what happens to `voice_commands`.

## Decision drivers

- One queue and one way to answer for both channels.
- The `EventQueue` interface and the worker do not change ([ADR-0023](0023-the-queue-is-a-standard-queue-and-the-worker-owns-its-state.md)).
- Each restaurant sees only its own events ([ADR-0016](0016-multi-tenant-in-one-database.md)).
- Nobody touches a table that belongs to another context (AGENTS.md P2).
- Use what the repo already runs: Supabase, PostgREST, Realtime. Add no new service.

## Considered options

| Option | Deciding reason |
|---|---|
| 1. Keep two queues | Voice stays stored, claimed and answered twice; Zalo stays tied to one computer |
| 2. A hosted broker (SQS, Kafka, RabbitMQ) | A new service to run, pay for and secure, with its own login and multi-tenant rules. The interface allows it later |
| 3. Keep `voice_commands`, and add a second Supabase queue for Zalo | Two queues remain, and the Assistant still bridges one into the other |
| **4. One event queue in Supabase for both channels, behind the same `EventQueue` interface** | **Chosen** |

## Decision outcome

Option 4. Design: [component view](../../specs/order-assistant/2.design-supabase-queue.md). Plan: [delivery plan](../../specs/order-assistant/3.task-supabase-queue.md).

- **One table, reached only through functions.** The event table holds each event with its restaurant, queue name, order number, lease and CloudEvent attributes. Producers and the Assistant call the `publish`, `consume`, `ack` and `nack` functions. Nobody reads or writes the table directly, as the Voice Command API rule in ADR-0007 already says.
- **The restaurant comes from the credential.** The browser's comes from the staff JWT, and the Zalo reader's and the Assistant's from the restaurant's API key. The Zalo reader uses the same key as the Assistant for now. A caller never passes a restaurant.
- **The browser publishes the voice event itself.** It sets the event's expiry and `replyto`. The Assistant's voice channel no longer claims anything: its poller and client go.
- **Answers use request and reply.** The runner publishes the outcome to the `replyto` queue, and the browser reads it through Realtime. `voice_commands` has no successor, and the `PATCH` path goes.
- **The lease only recovers from a crash.** An event handed out and never acknowledged becomes ready again when its lease ends. Nothing extends a lease. An event has an expiry instead: the worker ignores an expired event, and the voice input waits only that long.
- **The adapter keeps ADR-0025's rule.** It tracks the events in flight in its own process, and refuses a late `ack` or `nack`.
- **No data moves.** The new queue starts empty. Each shop drains its SQLite queue before it switches.
- **The journal stays as it is.** It is out of scope; the [component view](../../specs/order-assistant/2.design-supabase-queue.md#consequences-of-leaving-the-journal-out) lists what that costs.

## Consequences

- Good: one queue, one answer path and one audit story for Zalo and voice. A voice command is stored once.
- Good: the Zalo reader and the Assistant can run on different computers, and the browser needs no Assistant to take a command.
- Good: the runner, the worker and the intent manager do not change.
- Bad: the Assistant needs the network to take any event, including Zalo's. Today a Zalo message is safe on the shop's computer even when the network is down.
- Bad: a spoken command waits for the adapter's next ask. Polling adds delay; waking the adapter with Realtime is [still open](../../specs/order-assistant/2.design-supabase-queue.md#open).
- Bad: Supabase now takes queue traffic: every poll is a call, and `journal` events pile up while the Assistant is off.
- Bad: the journal's table loses its owner when the SQLite adapter goes; slice 5 of the plan gives it one.
- Bad: a deployed web app and a new Assistant must agree on the event contract, so slice 3 changes both in one release.
