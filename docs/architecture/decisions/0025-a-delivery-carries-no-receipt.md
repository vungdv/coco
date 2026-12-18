# ADR-0025: A delivery carries no receipt

- Status: Accepted
- Date: 2026-12-18
- Amends: [ADR-0023](0023-the-queue-is-a-standard-queue-and-the-worker-owns-its-state.md) (the shape of `Delivery`)

## Context and problem statement

`Delivery` held a `receipt` string, so that a late `ack` or `nack` from an earlier holder of an event is refused. The SQLite adapter built it as `<seq>.<deliveries>` and the in-memory fake copied the format. Brokers differ here (an SQS receipt handle, a Kafka offset, a RabbitMQ delivery tag), so a token in the port is a broker's detail that every other adapter would have to imitate.

## Considered options

| Option | Deciding reason |
|---|---|
| 1. Keep `receipt: str` as an opaque token | The port names a concept only some brokers have |
| 2. Drop the check | A late `ack` from a handler that outlived a requeue would delete the event under its new holder, silently |
| **3. The adapter remembers its in-flight deliveries; `Delivery` compares by identity** | **Chosen** |

## Decision outcome

Option 3.

- `Delivery` is `(queue, event)` and compares by identity: each `consume` returns a new object. *(Amended below: `queue` is gone, then `Delivery` itself.)*
- An adapter keeps the deliveries in flight in this process (the SQLite adapter maps each to its `seq`). `ack` and `nack` accept only a delivery in that map and otherwise raise `StateError`, as before.
- After a restart the map is empty and what was in flight is ready again, so an old delivery is refused.
- Schema version 6 drops the `deliveries` column, which only the receipt used.

## Consequences

- Good: the port has no broker concept; another adapter keeps whatever it needs.
- Good: same behaviour, same contract tests.
- Bad: the check holds within one process only. Nothing needs more, because one runner owns the queue file.

## Amendment: there is no `Delivery`; the queue hands out the `CloudEvent`

`Delivery` held only `event` once `queue` went, so it is gone: `consume` returns the `CloudEvent`, and `ack` and `nack` take it back. A late answer is still refused because each `consume` returns a new object and the adapter tracks the objects in flight by identity (`id()`), not by value (a `CloudEvent` compares by value, and holds a dict, so it is not hashable). The worker had used `queue` to pick the intent and as part of its state key, which gave the queue name a meaning the port says it does not have ("the queue knows no channel, intent, order or outcome").

- The worker picks the intent from the event's CloudEvents `type`: each intent declares `event_type`, and an event of a type no intent handles is invalid: the runner logs `event_dropped` and acks it, so it is removed. It gets no outcome, because an outcome belongs to an intent.
- The worker's state key is `(source, id)`, which is what CloudEvents says identifies an event.
- `consume(queues)` still takes queues in priority order; which inbox an event came from no longer matters once it is delivered.
