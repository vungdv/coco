# ADR-0022: Voice is always on in the Assistant

- Status: Accepted
- Date: 2026-12-15
- Amends: [ADR-0020](0020-one-name-per-idea-and-one-job-per-module-in-the-assistant.md) (`VoiceWiring`), [ADR-0021](0021-intake-queue-is-a-generic-event-queue.md) (the Order Assistant lists only `inbox.zalo` with voice off)

## Context and problem statement

`VOICE_COMMANDS=0` was the default while the Voice Command API was not deployed. The switch cost code in every layer: `VoiceConfig.enabled`, `VoiceWiring` (an empty set of parts), `warn_voice_held` with its `voice_events_held` log, a branch in `start.sh` and in `log_startup`, and requirement 3.10. Voice is now part of the product, so the switch only adds paths to test.

## Decision

Voice is always on. `VOICE_COMMANDS` is removed.

- `VoiceConfig` has no `enabled`; its provider and credentials are always checked at start (voice 9.3).
- `app_factory.build` builds the voice intent, channel and poller like any other part. `VoiceWiring` and `warn_voice_held` are removed.
- `start.sh` always counts voice's provider when deciding whether Ollama must be up.
- `dequeue` still leaves alone a queue it is not given. That is a property of the queue, not of voice, and stays tested.
- Order-intake requirement 3.10 is retired; its number is kept.

## Consequences

- An Assistant started without a deployed Voice Command API now shows `voice=PUBLISHER_UNAVAILABLE` until it is deployed. Deploy the function first (README, Chef voice commands).
- Setting a bad `VOICE_LLM_PROVIDER` stops the start even for a kitchen that never uses voice.
- A leftover `VOICE_COMMANDS` in a `.env` is ignored.
