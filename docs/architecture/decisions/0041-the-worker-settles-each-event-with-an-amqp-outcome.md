# ADR-0041: The worker settles each event with an AMQP outcome, and the queue counts failed deliveries

- Status: Proposed
- Date: 2026-12-25
- Amends, once accepted: [ADR-0023](0023-the-queue-is-a-standard-queue-and-the-worker-owns-its-state.md) (who counts the tries, and what a `nack` can say)
- Design: [how the worker handles failures](../../specs/order-assistant/2.design-worker-failures.md)

## Context and problem statement

Assistant v2's worker calls a queue, a model and an order book. Each fails in its own way. Today the worker knows some of those failures by their library's error class, and any other failure stops the run ([task 8](../../specs/order-assistant/3.tasks.md#gaps-since-the-switch)). So each new component, or a new version of a library, can force a change in the worker.

The owner asks for three rules:

1. An unknown error is tried again with backoff, then goes to a dead-letter queue: a place for events that were given up.
2. A known infrastructure problem, such as a network or queue outage, is retried forever.
3. An invalid event goes to the dead-letter queue at once, and the next event is handled.

This ADR settles who recognises a failure, how the worker reports it to the queue, and who counts the tries.

## Decision drivers

- A new component does not change the worker.
- An outage never gives up a good order.
- One bad event does not block the queue forever, even when it crashes the process.
- Follow a published standard (AGENTS.md, Rule Zero and P1).

## Considered options

Codes such as E1 point to the [evidence](#evidence).

### 1. Who recognises a failure

| Option | Deciding reason |
|---|---|
| **1a. Each adapter turns its library's errors into the worker's own error types** | **Chosen.** This is the anti-corruption layer pattern (E1). An error that an adapter does not translate is an unknown error, so a forgotten case is still safe |
| 1b. The worker lists every library's errors | The worker changes with each component. This is today's problem |

### 2. How the worker reports the result

| Option | Deciding reason |
|---|---|
| **2a. The four outcomes of AMQP 1.0: `accepted`, `released`, `modified`, `rejected`** | **Chosen.** The standard separates the three rules: `released` must not count a try (E2), `modified` with `delivery-failed` must count one (E3), and `rejected` is for an invalid message (E4). RabbitMQ applies the same split (E5) |
| 2b. Count every delivery, as SQS and Azure Service Bus do | A long outage uses up the tries and gives up good orders (E6, E7) |
| 2c. Keep `ack` and `nack(requeue)` only | The queue cannot tell an outage from a failed try |

We take the outcomes' meaning, not the AMQP protocol. The queue stays behind its HTTP API ([ADR-0026](0026-the-event-queue-lives-in-supabase-and-voice-uses-it.md)).

### 3. Who counts the tries

| Option | Deciding reason |
|---|---|
| **3a. The queue stores the count; the worker decides the limit** | **Chosen.** The count survives a crash, so an event that kills the process is given up too. The rule for giving up stays in one place |
| 3b. The worker counts in memory (ADR-0023) | A restart resets the count. ADR-0023 lists this cost: "a message that crashes the process at every start is never given up" |
| 3c. The worker publishes to a dead-letter queue, then acks | Two calls. A crash between them leaves the event in both queues |

ADR-0023 took the count out of the queue to keep it standard. The products we checked do count: RabbitMQ (E5), SQS (E6) and Azure Service Bus (E7). So a stored count keeps the queue replaceable.

## Decision outcome

Options 1a, 2a and 3a.

| Rule | What the adapter raises | Outcome | Count | The event |
|---|---|---|---|---|
| Success | Nothing | `accepted` | No | Removed |
| 2. Infrastructure is down | `Unavailable` | `released` | No | Keeps its place; tried until it works |
| 1. Unknown error | Anything else | `modified`, `delivery-failed` | Yes | Keeps its place; given up at the limit |
| 3. Invalid event | `InvalidEvent` | `rejected` | – | Moved to the dead-letter queue at once |

The worker alone retries, with a growing, randomised wait (E8, E9).

## Consequences

- Good: a new component brings its own translation, and the worker does not change.
- Good: an outage, however long, gives up no order.
- Good: an event that crashes the process no longer blocks the queue forever.
- Bad: **a dead letter breaks the order of events.** AWS advises against it where exact order matters (E10). A customer's correction may be handled after the message it corrects was given up. [Preorder](../../specs/preorder/1.requirements.md) 6.4 already accepts going on, and staff get a note.
- Bad: **retrying forever goes against general advice** (E11). We accept it because that advice protects a service from load, and here one worker sends at most about one try a minute once the wait has grown.
- Bad: **dead letters keep customers' words.** [Q-SEC-10](../quality/security.md) allows none to stay after an event is handled, so it must change before the dead-letter queue is built.
- Bad: **a bug that hits every event sends them all to the dead-letter queue**, one after the other. See the design's [open questions](../../specs/order-assistant/2.design-worker-failures.md#8-open-questions).

## Evidence

Each quote was compared with the live page on 2026-12-25. "Supports" says how far the source goes:

- **Fully**: the source says it.
- **Partly**: the source backs the idea, and the rest is our judgment.
- **Against**: the source argues against our choice.

| # | What we claim | The source says | Supports |
|---|---|---|---|
| E1 | An adapter layer keeps other systems' semantics out of ours | "Use this pattern to ensure that dependencies on outside subsystems don't limit an application's design." [Azure, Anti-Corruption Layer][acl] | Partly: it speaks of systems and data models. Applying it to errors is our step |
| E2 | `released` never counts a try | "the delivery-count of the header of the released message MUST NOT be incremented" [AMQP 1.0, 3.4.4][amqp] | Fully |
| E3 | `modified` with `delivery-failed` counts one | "If the delivery-failed flag is set, any messages modified MUST have their delivery-count incremented." [AMQP 1.0, 3.4.5][amqp] | Fully |
| E4 | `rejected` is for an invalid event | "the rejected outcome is used to indicate that an incoming message is invalid and therefore unprocessable" [AMQP 1.0, 3.4.3][amqp] | Fully for the meaning. AMQP leaves what happens next to the queue. Moving it aside is the [Invalid Message Channel][imc] pattern: "The receiver should move the improper message to an Invalid Message Channel" |
| E5 | A real broker applies this split | "Requeues without incrementing the counter (such as returns via nack or AMQP 1.0 modify with delivery_failed=false ) will not count toward the delivery limit" and "When a message's delivery count exceeds this limit, it is either dropped or dead-lettered" [RabbitMQ, Quorum Queues][rabbit] | Fully. The same page counts a client crash as a failed try |
| E6 | SQS counts every delivery | "The maxReceiveCount is the number of times a consumer can receive a message from a source queue before it is moved to a dead-letter queue." [Amazon SQS][sqs] | Fully for the count. That an outage uses it up is our conclusion |
| E7 | Azure Service Bus counts an event that is given back | "Whenever a message is delivered under a peek-lock, but is either explicitly abandoned or the lock has expired, the delivery count on the message is incremented." [Azure Service Bus][asb] | Fully |
| E8 | Retry in one layer only | "our best practice is to retry at a single point in the stack" [Amazon Builders' Library][builders]; "avoid amplifying retries by issuing retries at multiple levels" [Google SRE Book, ch. 22][sre] | Fully. Amazon limits its advice to low-cost operations, and notes that retrying at the top can waste work |
| E9 | The wait grows, has a cap and is random | "Always use randomized exponential backoff when scheduling retries." [Google SRE Book, ch. 22][sre]; "implementations typically cap their backoff to a maximum value" [Amazon Builders' Library][builders] | Fully |
| E10 | A dead-letter queue suits our ordered queue | "Don't use a dead-letter queue with a FIFO queue if you don't want to break the exact order of messages or operations." [Amazon SQS][sqs] | **Against.** Accepted in the consequences |
| E11 | An outage is retried forever | "Don't retry a given request indefinitely." [Google SRE Book, ch. 22][sre]; "our solution is to limit the number of times that the client retries" [Amazon Builders' Library][builders] | **Against.** The owner's rule and preorder 6.3 ask for it; accepted in the consequences |

The evidence for each HTTP status and for this repo's own behaviour is in [the design](../../specs/order-assistant/2.design-worker-failures.md#7-evidence).

[acl]: https://learn.microsoft.com/en-us/azure/architecture/patterns/anti-corruption-layer
[amqp]: https://docs.oasis-open.org/amqp/core/v1.0/os/amqp-core-messaging-v1.0-os.html
[imc]: https://www.enterpriseintegrationpatterns.com/patterns/messaging/InvalidMessageChannel.html
[rabbit]: https://www.rabbitmq.com/docs/quorum-queues
[sqs]: https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-dead-letter-queues.html
[asb]: https://learn.microsoft.com/en-us/azure/service-bus-messaging/service-bus-dead-letter-queues
[builders]: https://aws.amazon.com/builders-library/timeouts-retries-and-backoff-with-jitter/
[sre]: https://sre.google/sre-book/addressing-cascading-failures/
