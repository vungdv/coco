# ADR-0027: The Zalo reader runs as its own app

- Status: Proposed
- Date: 2026-12-18
- Amends: [ADR-0024](0024-the-readers-state-travels-in-the-queue.md) (a fatal reader state stops the run; `drop_stale_states`), [ADR-0026](0026-the-event-queue-lives-in-supabase-and-voice-uses-it.md) (the Zalo reader uses the Assistant's key)

## Context and problem statement

One process on the shop's computer reads Zalo Web and runs the Order Assistant (`apps/assistant`). The two parts already talk only through the event queue: the Zalo channel publishes messages to `inbox.zalo` and reader states to `reader.state` ([ADR-0019](0019-order-assistant-reads-an-internal-message-queue.md) rule 1, ADR-0024). Since ADR-0026 that queue is in Supabase, so it no longer ties them to one process or one computer.

Sharing a process still costs:

- A lost Zalo login, or a browser that will not restart, stops the whole Assistant ([preorder](../../specs/preorder/1.requirements.md) 8.5, ADR-0024). Messages already queued wait until someone fixes Zalo, though nothing stops the Assistant from handling them.
- The reader cannot be restarted, updated or moved without stopping order handling.
- The reader's needs (Playwright, Chrome, the Zalo login) and the Assistant's (the model runtime, the journal) are installed, configured and released together.

We decide whether to split them, and if so how the two sides agree on the events without sharing code.

## Decision drivers

- **A Zalo problem must not stop order handling.** The Assistant keeps handling what is in the queue.
- **One way in.** The reader reaches the Order Assistant only through the queue (ADR-0019).
- **Published contracts, no shared internals.** Two deployables integrate through a published contract, not through each other's code (AGENTS.md P2).
- **No new service.** Use the Event Queue API that exists (ADR-0026).
- **Least privilege.** Taking one part's access away must not stop the other part.

## Considered options

| Option | Deciding reason |
|---|---|
| 1. Keep one process | A Zalo problem keeps stopping order handling |
| 2. Two entry points in `apps/assistant`, one per process | The two still share code, dependencies and releases, so nothing keeps the boundary |
| 3. Two apps that share a Python package for the event shapes | A third thing to version, and a change to it releases both apps |
| **4. Two apps; the events are a published JSON Schema** | **Chosen** |

## Decision outcome

Option 4. Plan: [delivery plan](../../specs/order-intake/3.task-zalo-reader-app.md). Building blocks: [architecture §5](../README.md#5-building-block-view).

- **Two apps.** `apps/zalo-reader` holds the Zalo reader and the Zalo channel. `apps/assistant` holds the rest. Each has its own Python package, `pyproject.toml`, `.env`, `data/` and `start.sh`, and is started and stopped on its own, in any order. The Zalo login lives in `apps/zalo-reader/data`.
- **The events are a published contract.** `intake.zalo.message.v1` and `intake.zalo.reader-state.v1` are each defined by a JSON Schema with example events, in `apps/zalo-reader/contracts/`. The producer owns them, as each Edge Function owns its `openapi.yaml`. The queue names `inbox.zalo` and `reader.state` are part of the contract. The reader tests that every event it publishes is valid; the Assistant tests that it reads every example. Neither app imports the other.
- **A fatal reader state stops only the reader.** The reader publishes the state, then exits. The Assistant shows it in the status line and keeps handling the queue. This replaces ADR-0024's rule that the runner stops on a fatal state.
- **Old reader states are ignored by their time.** The Assistant acks, without acting on, any reader state whose `time` is before its own start. This replaces `drop_stale_states`, which relied on running before the reader started in the same process.
- **A key per app.** The reader gets its own API key, a row in `api_keys` named for it, acting for the same restaurant. This replaces ADR-0026's "the Zalo reader uses the same key as the Assistant for now". Revoking one key leaves the other app running.

## Consequences

- Good: a Zalo problem stops only the reader; queued messages are still turned into orders.
- Good: each app can be restarted, updated or moved to another computer alone. The reader no longer installs the model runtime, nor the Assistant Playwright.
- Good: the event contract is a file a reviewer can read, and both sides test against the same file.
- Good: the runner loses its stop-on-fatal path and `drop_stale_states`, so it has one less way to stop.
- Bad: the owner runs, watches and updates two programs instead of one, with two `.env` files.
- Bad: when the reader stops, the Assistant keeps running, so a stopped reader is less visible. The status line must show it, for example by how long ago the last reader state came.
- Bad: the logic that wraps a message and retries a publish exists in the reader only, but the small queue client and the logging setup are written twice, once in each app.
- Bad: keys have no scopes, so the reader's key can also call the Order API. Scoped keys are a separate decision.
- Bad: ignoring old states by `time` assumes the two apps share a clock. That holds on one computer; it needs a look if the reader moves.
