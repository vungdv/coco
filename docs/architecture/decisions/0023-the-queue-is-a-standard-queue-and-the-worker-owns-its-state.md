# ADR-0023: The queue is a standard queue, and the worker owns its state

- Status: Accepted; amended by [ADR-0025](0025-a-delivery-carries-no-receipt.md) and [ADR-0041](0041-the-worker-settles-each-event-with-an-amqp-outcome.md)
- Date: 2026-12-18
- Amends: [ADR-0019](0019-order-assistant-reads-an-internal-message-queue.md) (retention, open question 2), [ADR-0021](0021-intake-queue-is-a-generic-event-queue.md) (the queue's interface and rules, listed [below](#decisions-this-overrides))

## Context and problem statement

[ADR-0021](0021-intake-queue-is-a-generic-event-queue.md) made the queue generic in its words, but not in its interface. It still did the consumer's work: it dropped repeated keys, kept done events for days, counted tries, delayed retries, stored the worker's note (`checkpoint`), and put in-flight events back with a counted try (`recover`). No Kafka, RabbitMQ, SQS or Azure Service Bus offers all of that. So the queue could not be replaced by one of them, and the Order Assistant's design ([order-assistant 2.design.md](../../specs/order-assistant/2.design.md)) needs the queue to be a standard one: the runner is its only caller, and the worker keeps its own state.

## Decision drivers

- **Replaceable**: an adapter for a standard broker needs only what every broker offers.
- **One owner per store**: the queue holds events; the worker holds what it learned about an event.
- **Small**: every rule the queue gives up is one fewer to keep true in each adapter.

## Considered options

| Option | Deciding reason |
|---|---|
| 1. Keep ADR-0021's queue, and hide it behind the standard interface | The adapter of a real broker would have to rebuild dedupe, retention, delays and tries |
| **2. A standard queue: `publish`, `consume`, `ack`, `nack`, `shutdown`; the consumer owns the rest** | **Chosen** |
| 3. As option 2, and keep the dedupe in the queue | No standard broker deduplicates by the application's key; it would stay a rule of the SQLite adapter only |

## Decision outcome

Option 2.

```python
class EventQueue(Protocol):
    def publish(self, queue: str, event: CloudEvent) -> None: ...
    def consume(self, queues: Sequence[str], *, wait: float = 0) -> Delivery | None: ...
    def ack(self, delivery: Delivery) -> None: ...
    def nack(self, delivery: Delivery, *, requeue: bool = True) -> None: ...
    def shutdown(self) -> None: ...

@dataclass(frozen=True)
class Delivery:
    queue: str
    event: CloudEvent
    receipt: str
```

- Delivery is at least once, in order within a named queue. A `nack` with `requeue` puts the event back in its place; without it, the event is dropped. A late `ack` or `nack` under an old receipt raises `StateError`.
- Producers only `publish`. The same event published twice is delivered twice.
- The SQLite adapter makes an event left in flight by an unclean exit ready again when it opens. This is the adapter's way to be at least once, not an operation of the port.
- `depth(queue)` stays on the two adapters, outside the port, for the status line and the voice adapter's back-pressure. Only the composition root uses it.
- The runner is the only caller of the queue in the Assistant. It publishes the outcome events, then acks, then tells the worker to forget. The worker returns `Settled` or `Retry` and never touches the queue.
- The worker keeps the stored line and the tries counted in memory, by the event's key `(queue, source, id)`. The runner waits out a retry's backoff itself, and then requeues.

### Decisions this overrides

| Decision | Where | Now |
|---|---|---|
| The queue delivers each key once on the way in, and `enqueue` returns False for a known key | ADR-0021: the queue's one job, rules, Zalo and voice adapters | `publish` drops nothing. A repeated message or command is handled again. The Order API's idempotency key makes its line a replay, or refuses a changed line with `409` |
| Done events are kept for `QUEUE_RETENTION_DAYS`, never shorter than `BACKFILL_DAYS` | ADR-0021: retention rule, consequences; ADR-0019 open question 2 | `ack` deletes the event. There is no retention, and `QUEUE_RETENTION_DAYS` and its start check are removed. The journal still keeps every outcome |
| `import_done`: the older stores' keys are kept as done events | ADR-0021: the interface, slice 1 | Removed. The legacy import writes journal rows only |
| `checkpoint`: the worker's note on an in-flight event, in the queue's transaction | ADR-0021: the interface, the Order Assistant | The worker's own in-memory state. It is lost at a restart |
| `ack` publishes the outcome events in the same transaction (transactional outbox) | ADR-0021: rules, "one ack, all results" | The runner publishes, then acks. A crash between the two publishes the outcome twice |
| `nack(delay, count_attempt)`; a retry keeps the head of its queue and blocks later queues until it is due | ADR-0021: interface, priority rule | `nack(requeue)`. The runner waits the delay while the event stays in flight, so the head still blocks the queues behind it |
| The queue counts tries; `Delivery.attempts` and `cut_off`; `recover()` counts one try per cut-off event; the `interrupted` give-up | ADR-0021: interface, the Order Assistant | The worker counts tries in memory. A restart resets them, so the `interrupted` reason is no longer produced |
| `Delivery.receipt` is an integer, and `Delivery` carries attempts, `cut_off` and the checkpoint | ADR-0021: interface | `Delivery(queue, event, receipt: str)` |
| `recover()` is called once at start by `app.py` | ADR-0021: interface | The SQLite adapter does it at open. `queue.recovered` says how many |
| The voice adapter answers `result_unknown` "answered before" for a command it knows | ADR-0021: voice adapter step 3 | The command is handled again |
| A stored line is re-sent after any restart, with no model call | ADR-0019 and order-intake 1.5 | Only within one run. After a restart the model is asked again |
| Schema version 3, with done events and the checkpoint column | ADR-0021: data migration | Schema version 4: the `event` table holds waiting and in-flight events only (`inflight`, `deliveries`) |
| The queue is the worker's durable store | ADR-0021 and order-intake design | The worker's store is separate and, for now, in memory |

What stays: the CloudEvents envelope, the queue names, the outcome event, the journal and the audit view, the priority order of the queues given to `consume`, the blocking wait, the file's mode `0600` with `secure_delete`, the migration of version 2 files, and the one retry policy.

## Consequences

- Good: the queue's port is what any standard queue offers, so a Kafka, RabbitMQ, SQS or Service Bus adapter can replace the SQLite one, and the contract suite is small.
- Good: the queue file holds no done events and no copy of the worker's note, so it stays small and holds message text only until the ack.
- Bad: a message read again, or a command the board gives out again, is handled again: another model call, and a possible `409` if the model answers another number. With `BACKFILL_DAYS=0` every restart handles the whole history again.
- Bad: the worker's state is lost at a restart. The model is asked again for an event cut off after its write, and after the deadline a stored voice line is reported as `assistant_error` instead of `result_unknown`.
- Bad: a message that crashes the process at every start is never given up, because its tries are lost too.
- Bad: an outcome can be published twice. The journal and the voice reply tolerate it, and any new consumer must.
- Each cost is an open problem (6 to 10) in the [order-assistant design](../../specs/order-assistant/2.design.md#3-open-problems), so we can revisit it. The first remedy is a durable worker state behind the same `load`, `save` and `delete`, which also puts the tries back.
- The tests mark three of these costs `xfail(strict=True)`: the two poison-message tests and the voice restart after the deadline. Each starts to fail, and so must be removed, when its remedy lands.
