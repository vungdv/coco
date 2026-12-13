# ADR-0010: The Assistant is a mediator with three colleagues; voice runs its own worker

- Status: Superseded by [ADR-0019](0019-order-assistant-reads-an-internal-message-queue.md) (a durable queue replaces the in-memory inbox, and one Order Assistant serves every channel)
- Date: 2026-11-23 (from Assistant spec v1 §2.1, §2.2); extended 2026-11-28 (v3 V1)

## Context and problem statement

The Zalo pipeline has three parts that fail in different ways (browser, model, order service) and strict rules on ordering, retries and acknowledgement. Each part should be testable and replaceable alone.

## Considered options

1. A pull loop calling each part in turn (the spike).
2. A Coordinator (mediator) with one inbox and one thread; the reader, extractor and publisher report events and take commands, and never import each other.

## Decision outcome

Option 2. All retry and ack rules live in `coordinator.py`; the colleagues share only `events.py`; `main.py` alone picks implementations. Voice commands have a different lifecycle (claim, resolve a name, report), so they run in their own `VoiceWorker` in the same process, sharing the Order API client and Ollama, not the Coordinator.

### Consequences

- Good: every rule is tested with fake colleagues; a colleague can be swapped (a replayed chat, another model).
- Bad: the voice worker reuses some extractor helpers directly (risks TD-2).
