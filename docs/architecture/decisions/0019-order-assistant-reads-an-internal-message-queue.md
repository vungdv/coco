# ADR-0019: One Order Assistant reads an internal message queue; channels such as Zalo and voice commands feed it

- Status: Proposed
- Date: 2026-12-12, revised 2026-12-13 (the model gets no tools and code resolves its answer; Pydantic AI runs the model call; see [References](#references))

## Context and problem statement

The Assistant has two pipelines that do the same job: they read free Vietnamese text and write one order line through the Order API.

- **Zalo**: the Coordinator mediates the Zalo reader, the order extractor and the Order API client ([ADR-0010](0010-assistant-as-mediator-with-a-separate-voice-worker.md)). Its inbox lives in memory. The SQLite `AckedStore` stops a restart from handling a message twice.
- **Voice**: the `VoiceWorker` claims a command from the Voice Command API, understands it, matches the name, writes the line and acks the result. Its loop, its three retry loops and its domain rules live in one class.

Each pipeline has its own way to take an input in, hold it, retry it and say it is done. The two pipelines share the model adapter, the Order API client, the `Order` type and some Vietnamese text helpers. The text helpers are shared across a context boundary ([TD-2](../risks.md)). Every new behaviour has to be built twice. One example is looking up a customer's open order before deciding. A third channel, such as a phone call or a web form, would need a third pipeline.

The pictures do not match how the code runs. The voice components diagram shows the worker as a hub with arrows to six parts, and nothing in it says in which order they are called.

[ADR-0009](0009-local-language-model-checked-by-code.md) limits the model to one answer per input, with no tools, because a 7B local model is unreliable at anything more. That limit keeps wrong writes out. It also means the model can never look anything up.

Each use also builds its own prompt, JSON parser and limits by hand on the `ChatModel` port ([ADR-0018](0018-one-model-adapter-for-every-use-of-the-model.md)). Maintained Python agent runtimes now provide typed answers, limits, tool scoping and OpenTelemetry spans for a model call. Published design patterns say how to keep untrusted text from steering a write ([References](#references)).

## Decision drivers

- **Simplicity**: one way in for every input, and one component that turns an input into an order line. The components diagram shows the run order: each arrow is one call (AGENTS.md P1, walkable architecture).
- **Channels are adapters**: a channel knows how to read its source and how to answer it, and nothing about orders. A new channel adds an adapter and an intent, and changes nothing in the Order Assistant.
- **Standard envelope**: every input is a CloudEvent (AGENTS.md P1.2). The channel named in its `source`, with its `id`, gives the idempotency key from the channel all the way to the ledger.
- **Nothing lost, nothing done twice**: an input survives a crash or a restart. A replayed input writes no second line.
- **Discipline in data, not in code paths**: what an input may do is decided by code from the event's `source`, which says which channel put it. The model never decides it.
- **No unchecked write**: order lines are immutable ([ADR-0003](0003-orders-as-an-append-only-ledger.md)). A wrong line can be traced, but not undone, so every write is checked before it is sent.
- **Untrusted text never steers a write**: use the published prompt-injection patterns, not a guard of our own. Code fixes the possible actions before the text is read, the model only fills in an answer, and code binds every argument it can, such as the customer ([R1](#references)).
- **Rule of Two**: within one event, an intent may read untrusted text, see private data or change state, but never all three ([R2](#references)). The `zalo` intent reads untrusted text and writes, so its model sees no private data.
- **A standard runtime for the model call**: typed answers, limits, tool scoping and GenAI spans come from a maintained library built on what the Assistant already uses (pydantic), not from loops written for this repo (AGENTS.md P1, P3.1).
- **Least data**: untrusted text sees only what its intent needs. A Zalo customer's message never sees other customers' orders. Message text is kept only until its input is done.
- **One bounded context**: intake is one context with many channels, not two contexts that share internals (AGENTS.md P2.2). This resolves TD-2.

## Considered options

### For the queue

1. **Keep two pipelines** and split the `VoiceWorker` into a coordinator and an agent. Good: a small change, and it follows ADR-0010. Bad: everything still exists twice, TD-2 stays, and a new channel is a new pipeline.
2. **Channels call one Order Assistant directly**, through an in-memory inbox like today's Coordinator. Good: no new storage. Bad: each channel still holds its own inputs and its own idea of "done". No component can see what is waiting or count it. A slow Zalo backlog delays the chef's commands.
3. **An internal, durable message queue in the Assistant's process, with one Order Assistant that consumes it.** Channels put CloudEvents into the queue. The Order Assistant takes them one at a time and settles each with an outcome. The queue hands the outcome back to the channel that put the event.
4. **A shared queue in Supabase**: turn `voice_commands` into an `intake_messages` table, and have the Zalo reader post to it. Good: one queue that the board can see. Bad: every customer message is stored in the cloud database, which needs a new API and a new retention rule. The shop's machine still has to be on, so the cloud queue removes no dependency.
5. **An external broker** (Redis, RabbitMQ, pgmq). Bad: one more service to run on the shop's computer for a few hundred messages a day.

### Inside the Order Assistant: how the model gets what it needs

- A. **The model calls read tools in a loop** (the first draft of this ADR): `my_open_orders()` for Zalo, `order_of(spoken_name)` for voice. Good: the model can look things up, which makes room for messages with several orders. Bad: a 7B local model is unreliable at tools (ADR-0009), so the loop most likely needs the hosted model. Tool results are ledger data, which Q-SEC-9 does not allow on a hosted route. More model calls add latency and cost. Wrong actions must be accepted, which changes Q-INT-7. Nothing can move until a spike passes.
- B. **Specialist agents with handoffs**: a router model hands the input to the agent for its intent, as in the OpenAI Agents SDK ([R6](#references)). Bad: the model chooses the intent, and with it the discipline. That choice is what an injected instruction would aim at (discipline 2).
- C. **One answer, no tools, and code resolves it**: the model reads the text once and returns a typed answer. Code then does every lookup with the event's own data. It binds the customer from `subject` (Zalo), or matches the spoken name against the claim's orders (voice, as today). These are the action-selector and plan-then-execute patterns, with code as the planner ([R1](#references)). Good: the model sees and does what it does today, so ADR-0009, Q-SEC-9, R-9 and Q-INT-7 hold, and lookups are code with deterministic tests. Bad: an input that needs a decision code cannot make, such as several orders in one message, still needs a later change.

### For the model runtime

- a. **Keep a hand-written prompt and parser per use** on the `ChatModel` port. Good: no new dependency. Bad: every intent rebuilds its answer type, its limits and its spans, and a later tool loop would be ours to write and secure.
- b. **Pydantic AI v2** ([R4](#references)). An agent is instructions plus a typed answer. It has request and tool-call limits (`UsageLimits`), and prompted output for models that are weak at tool calls (`PromptedOutput`). It supports Ollama and OpenAI-compatible endpoints, and has tool approval ready for later. It emits OpenTelemetry spans that follow the GenAI semantic conventions, with no vendor backend ([R5](#references)). Good: it is built on pydantic, which the Assistant already uses. Unlike LiteLLM, which ADR-0018 turned down, it is more than a provider shim: the typed answer, the limits and the spans are what this ADR needs. Bad: a dependency with its own HTTP stack, and breaking changes are allowed between major versions after a three-month window.
- c. **LangGraph**: stateful graphs with checkpoints. Bad: the queue already makes an input survive a crash, so its checkpoints would duplicate it. It also brings the LangChain stack for a run of three steps.
- d. **Google ADK or Microsoft Agent Framework**. Bad: each is built around a cloud (Google Cloud, Azure) that the shop does not use.

## Decision outcome

Option 3 for the queue, option C inside the Order Assistant, and option b for the model runtime. The queue is a SQLite file next to today's audit and acked stores. One Order Assistant consumes it. Inside the Order Assistant, intents chosen by code set the discipline. The model answers once and calls no tools. Code checks the answer, resolves it to one order line and sends it. An intent gets tools only after it passes the gates in [When an intent may get tools](#when-an-intent-may-get-tools).

### Parts and run order

How one input runs, from its channel to the ledger and back. Blue boxes are built in this repo, the dark blue box is the one this ADR is about, white boxes are shared modules, and grey dashed boxes run outside this repo. The numbers on the arrows are the run order.

```mermaid
flowchart LR
  subgraph asst ["The Assistant<br/><small>apps/zalo-order-assistant</small>"]
    subgraph channels ["Channels"]
      zalo["Zalo channel<br/><small>channels/zalo</small>"]
      voice["Voice channel<br/><small>channels/voice</small>"]
    end
    queue[("Message queue<br/><small>intake_queue · SQLite</small>")]
    oa["Order Assistant<br/><small>order_assistant</small>"]
    adapter["Model adapter<br/><small>shared/model_adapter</small>"]
    publisher["Order API client<br/><small>order_publisher</small>"]
  end

  subgraph supa ["Supabase<br/><small>supabase/functions</small>"]
    vapi["Voice Command API<br/><small>voice-commands</small>"]
    oapi["Order API<br/><small>orders</small>"]
  end

  subgraph outsideBox ["Outside this repo"]
    zweb["Zalo Web"]
    llm["Model provider"]
  end

  zweb -->|1 read| zalo
  vapi -->|1 claim| voice
  zalo -->|2 put event| queue
  voice -->|2 put event| queue
  queue -->|3 take| oa
  oa -->|4 ask| adapter
  adapter --> llm
  oa -->|5 one line| publisher
  publisher --> oapi
  oa -->|6 settle outcome| queue
  queue -.->|7 outcome| zalo
  queue -.->|7 outcome| voice
  voice -.->|8 ack| vapi
  zalo -.->|9 close| queue
  voice -.->|9 close| queue

  classDef here fill:#e3f0ff,stroke:#2f6fcf,color:#0b2a5c
  classDef key fill:#2f6fcf,stroke:#163d7a,stroke-width:3px,color:#ffffff
  classDef neighbour fill:#ffffff,stroke:#2f6fcf,color:#0b2a5c
  classDef outside fill:#f3f3f3,stroke:#888888,stroke-dasharray:5 5,color:#333333
  classDef hereGroup fill:none,stroke:#2f6fcf
  classDef outsideGroup fill:none,stroke:#999999,stroke-dasharray:5 5
  class zalo,voice,queue,vapi,oapi here
  class oa key
  class adapter,publisher neighbour
  class zweb,llm outside
  class asst,supa,channels hereGroup
  class outsideBox outsideGroup
```

| Part | Does | Never does |
|---|---|---|
| Channel | Reads its source, wraps each input as a CloudEvent and puts it in the queue. Takes the outcome back and answers its source: Zalo records it (the Assistant never sends on Zalo, [ADR-0011](0011-read-zalo-through-zalo-web.md)), voice acks it with `PATCH` ([ADR-0007](0007-voice-commands-go-through-a-queue-and-the-assistant.md)). Then closes the event. | Understand text, call the model or the Order API |
| Message queue | Stores events durably, removes duplicates by `(channel, id)`, hands them out one at a time in a fixed order, holds a retried event until its delay ends, dead-letters an event after its last attempt, and routes each outcome back to the channel that put the event. | Read `data`, decide anything about orders |
| Order Assistant | Takes one event at a time, picks the intent from the event's source, runs the agent, checks the answer, resolves it to one line, writes the line and settles the event. Owns the trace, the status line and one named retry policy for every outbound call. | Read a source, answer a source, choose its own intent |

### The message queue

**The envelope** is a [CloudEvents 1.0](https://github.com/cloudevents/spec) event in structured JSON mode, with the distributed-tracing extension.

| Attribute | Zalo message | Voice command |
|---|---|---|
| `id` | The Zalo message key | The `voice_commands` row id |
| `source` | `/channels/zalo/<conversation_key>`: Zalo Web's key for the group, the same prefix as the message key, percent-encoded as a URI path segment. Never the group's title, which can be renamed, holds spaces and diacritics, and is never logged | `/channels/voice/<restaurant_id>` |
| `type` | `intake.zalo.message.v1` | `intake.voice.command.v1` |
| `time` | When the customer sent it | When the chef spoke it |
| `subject` | `zalo:<sender_id>` | None |
| `traceparent` | A new trace, started when the message is read | The trace of the claim |
| `data` | Text, sender name, whether it is the shop's own message | Transcript, the board's date, the day's orders from the claim |

**The key.** The channel is the channel part of `source`: `zalo` or `voice`. `(channel, id)` is unique in the queue, so the queue's duplicate check replaces the `AckedStore`. The same pair is the Order API's idempotency key `(source, external_id)`, with the same values as today: `source` is `zalo` or `voice`, never the full path. So the board's mic icon and `claim_voice_command`, which both look for `source = 'voice'`, keep working, and today's `AckedStore` keys move into the queue as `('zalo', key)` without a second line being written.

**One lane.** The queue has one lane, and the Order Assistant has one worker that takes one event at a time. Today's volume is a few hundred messages a day, so one worker is enough. The order is fixed: a waiting voice event is taken before any Zalo event, and otherwise the oldest event goes first. Voice comes first because the chef is waiting at the board and the command's 2-minute lease is running. Within one channel the oldest event always goes first, so a Zalo "add 2" is handled before the "reduce 1" that follows it. This holds through retries too: `take` hands out only the oldest open event of each channel, so while that event waits for its retry delay, the later events of its channel wait behind it. While a Zalo event waits, voice events go on. While a voice event waits, no Zalo event is taken: the worker waits too, because one Zalo event can hold it for up to about 50 s and use up the voice deadline (below). When events from the two channels touch the same customer, the ledger's conditional ops decide (discipline 6).

When the volume grows, or the take-to-settle latency shows events waiting too long, the lane can be split into one lane per channel, each with its own worker. The queue would pick the lane from the channel part of the event's `source` (`/channels/zalo/…`, `/channels/voice/…`). Channels and intents would not change. That is a later decision.

**States.**

```mermaid
stateDiagram-v2
  [*] --> queued: put
  queued --> processing: take
  processing --> queued: release with a delay (retry)
  processing --> settled: settle(outcome)
  settled --> closed: close
  closed --> [*]
```

- **put** is idempotent. A duplicate returns the stored event. The channel then decides what to do: Zalo ignores it. Voice acks the stored outcome again if the event is not closed yet, because the Voice Command API hands a command out again when its earlier ack never arrived. If the stored event has no outcome yet, the voice channel acks nothing and waits for the outcome. A duplicate of a closed voice event should not arrive: the channel closes an event only after its ack was taken (`200`) or the command was already answered (`409`), and the claim hands out only a queued command or one whose lease ran out while `processing`. If one arrives anyway, the channel acks the stored status and reason code, without the erased names, and logs `closed_duplicate`. The board then shows the result without the customer's name.
- **take** marks the event `processing`. There is one consumer process, so no lease is needed. Attempts are counted only for a per-message failure, as today: a release for a systemic failure counts none ([zalo-intake 6.3](../../specs/zalo-intake/1.requirements.md)). On a clean stop (Ctrl+C or SIGTERM, which the Assistant already handles), the worker releases the event in flight with no delay and counts no attempt. So when the process starts, an event still `processing` was cut off by an unclean exit, such as a crash or a power cut, and only that counts as one attempt. It goes back to `queued` if it has attempts left, and is dead-lettered if it has none. So an input that crashes the process stops after `MAX_ATTEMPTS` starts and does not block the queue, and stopping the Assistant during a systemic failure never gives up an event. An event keeps its stored line and `sent` mark when it goes back (see `mark_sent`). A voice event that is past its deadline at start is settled `failed` with `result_unknown` if it is marked `sent`, and with `deadline` if it is not.
- **mark_sent** stores, on disk and before each `POST /orders`, the line about to be sent and a `sent` mark. A later attempt of the event, after a release or a restart, re-sends that stored line with the same key and does not run the agent again, as today's Coordinator (`self._order`) and voice worker do. So the replay is idempotent, and a second reading of the text can never conflict with the first. Only an event with no stored line runs the agent again.
- **release** puts the event back with a "not before" time, like a visibility timeout. This is how the Order Assistant's retry policy waits without sleeping. The event keeps its place at the head of its channel. A voice event's "not before" time is never later than its deadline.
- **settle** stores the outcome: `done`, `not_an_order`, `not_applied`, `skipped` or `failed`, with a reason code. The outcome replaces today's audit log ([zalo-intake 7.1, 7.2](../../specs/zalo-intake/1.requirements.md)), so settled and closed events are kept as long as today's audit log is. Its "given up" status is an event settled as `failed` with `retry_cap`, which is how an event is dead-lettered.
- **close** is called by the channel after it has answered its source. If a voice ack fails, the channel does not close the event: it stays `settled` and the channel retries the ack. When the process starts, the queue hands every `settled` event that is not closed to its channel's outcome handler again, so a crash between `settle` and `close` is finished on the next start. The voice channel then acks again, and treats `409` (the command is no longer `processing`) as already answered and closes the event. When an event closes, its `data` and its stored line are erased, and so are the names in its outcome, such as the voice result's customer name and candidates. The key, the type, the `time` (the created time that zalo-intake 7.1 records), the status, the reason code and the order id stay, so the audit record is complete, a re-read message is still recognised and saves nothing new ([zalo-intake 6.2](../../specs/zalo-intake/1.requirements.md)) while its text is gone (least data).

**Back-pressure.** Each channel has a limit on the events it may have in the queue that are not closed. The voice channel may have one, so it claims a new command only after the last one has closed. Voice goes first, and no Zalo event is taken while a voice event waits for a retry. So a command waits behind at most the one Zalo event that was already running when it was put. The Zalo channel has no limit, because Zalo Web keeps the messages anyway.

**The voice deadline.** Retries could still outlast the 2-minute lease. Five model attempts of up to 15 s with backoff take about 105 s. A retried write re-sends the stored line and calls no model, so it adds only its `POST` time. A voice event can also wait, once, behind the Zalo event being handled, for up to about 50 s: the Zalo model limit of 20 s plus its `POST /orders` timeout of 30 s (`PUBLISH_TIMEOUT_SECONDS`). So each voice event has a deadline of 80 s from its claim, and the wait behind a Zalo event counts against it.
- Every outbound call for the event, to the model or the Order API, gets a timeout no longer than the time left before the deadline. No call starts with less than 5 s left.
- So the result is known by the deadline, and the ack, with its own timeout of up to 30 s, still lands inside the lease.
- When the deadline passes, the worker stops retrying and settles the event `failed` with `deadline`, whatever the kind of failure. The chef sees the command fail and can say it again. A systemic failure therefore holds voice events only until their deadline.

There is one exception: the line may already be written. If a `POST` was sent (`mark_sent`) and its answer never came, the worker re-sends the stored line with the same key while the deadline allows, and the replay is idempotent. The event is settled `failed` with `result_unknown`, and the chef is told to check the board before saying the command again, in either of these cases:
- the deadline passes first;
- the process restarts and finds a voice event marked `sent` and past its deadline.

Saying it again makes a new command id, so the ledger could not catch the repeat. The voice outcome table and the board's result text gain `result_unknown` (a change to the voice-commands design).

**Failures** keep today's three kinds. A systemic failure, such as the model or the Order API being down, holds the queue and retries without limit, except that a voice event stops at its deadline. The queue's state is shown on the status line. A per-message failure is released with backoff up to `MAX_ATTEMPTS` and then dead-lettered. A permanent failure is settled as `failed` at once. A voice ack that keeps failing, for example because Supabase cannot be reached, is a systemic failure of the voice channel. The event stays `settled`, so the voice channel is at its limit and claims no new command. Zalo events go on being handled. The channel retries the ack without limit under the same named retry policy, and the status line shows that the voice channel is waiting for an ack.

### Inside the Order Assistant

How the Order Assistant handles one event it has taken. The numbers continue from step 3 above.

```mermaid
flowchart LR
  subgraph oaBox ["Order Assistant<br/><small>order_assistant</small>"]
    worker["Worker<br/><small>worker.py</small>"]
    intents["Intents<br/><small>intents/</small>"]
    agent["Agent<br/><small>agent.py · Pydantic AI</small>"]
    checks["Checks<br/><small>checks/</small>"]
    resolver["Resolver<br/><small>resolve.py</small>"]
  end
  queue[("Message queue")]
  adapter["Model adapter"]
  publisher["Order API client"]

  queue -->|3 event| worker
  worker -->|3a pick by source| intents
  worker -->|3b guard the text| checks
  worker -->|3c text, intent| agent
  agent -->|4 ask once| adapter
  agent -->|4a answer or reject| worker
  worker -->|4b check the answer| checks
  worker -->|4c resolve| resolver
  worker -->|5 one line| publisher
  worker -->|6 settle or release| queue

  classDef here fill:#e3f0ff,stroke:#2f6fcf,color:#0b2a5c
  classDef key fill:#2f6fcf,stroke:#163d7a,stroke-width:3px,color:#ffffff
  classDef neighbour fill:#ffffff,stroke:#2f6fcf,color:#0b2a5c
  classDef hereGroup fill:none,stroke:#2f6fcf
  class intents,agent,checks,resolver here
  class worker key
  class queue,adapter,publisher neighbour
  class oaBox hereGroup
```

| Part | Does | Never does |
|---|---|---|
| Worker | Takes, picks the intent, runs the guards, runs the agent, checks the answer, resolves, writes, settles or releases. | Read Vietnamese, choose an op |
| Agent | Asks the model once, with the intent's instructions and answer type. Returns the typed answer, or `Reject(reason)` for a "not an order" answer, a malformed answer or a spent limit. [What each reject settles as](#what-each-reject-settles-as) is set per intent. | Write, sleep, retry, call a tool, see ledger data |
| Intent | Data that sets the discipline for one channel (below). | Hold code paths |
| Checks | Code checks of two kinds, chosen by the intent. Guards run before the model: today's empty-text, reply-words, model-words and day-word rejects. Answer checks run after it: today's `checks.py`, `op_words.py` and `validate.py`. | Call the model |
| Resolver | Turns a checked answer into one order line with the event's own data: the customer from `subject` (Zalo), or the spoken name matched by `names.py` against the claim's orders (voice, today's `apply.plan`). Applies the intent's fallback. | Call the model or the Order API |

**How the intent guards a write.** A Zalo message can cancel, reduce or change only its sender's own order. The customer of the line is the event's `subject`, which the Zalo channel sets from the sender's Zalo id. The `zalo` answer type has no customer field, and the resolver takes the customer from `subject`, never from the text or the answer. So a message that names someone else, or tells the model to act for someone else, cannot move the line to another customer. The design patterns leave the arguments of an action open to injected text ([R1](#references)). Here code closes that gap for the one argument that matters. The ledger then applies the cancel only to an open order of that customer. That is the one on the day asked for. Once the Zalo publisher sends `next_open_order` (zalo-intake task 10, not built yet), it can also be that customer's nearest later open order (discipline 6). A message with no `subject` has no sender id to guard with (see the intent table). The shop's own message may only add. A customer's message whose bubble has no readable id keeps today's behaviour, keyed by the sender name. The Order Assistant counts these, so the weaker guard can be seen.

### Intents

An intent is a named, versioned record. Code chooses it from the event's `source`, which the channel sets: an event from `/channels/zalo/…` gets the `zalo` intent, and one from `/channels/voice/…` gets the `voice` intent. For now the `type` plays no part in the choice. The text in `data` and the model's answer cannot choose or change it.

| Field | `zalo` (source `/channels/zalo/…`) | `voice` (source `/channels/voice/…`) |
|---|---|---|
| Who sent it, trust | A customer; untrusted | Staff; trusted |
| Rule of Two ([R2](#references)) | Untrusted text and a write, so no private data: the model sees the text and its day | Trusted text, private data (the day's orders) and a write. The orders stay in code; the model sees the transcript only |
| Customer | The event's `subject` (`zalo:<sender_id>`). With no `subject`, the sender name in `data` | A spoken name, matched by code against the day's orders |
| Skipped by code, before the model | A sender with no name, and the shop's own messages when they are excluded: settled `skipped` | None |
| With no `subject` | The shop's own message may only add, for the sender name; any other op is settled `not_applied` with `no_sender_id`. A customer's message with no readable id keeps today's ops, keyed by the sender name | Not used |
| Day | Day words in the text, resolved by code | The board's date; day words must agree |
| Ops it may propose | add, reduce, set, cancel, note | add, reduce, set (total), cancel, delete |
| Answer type | `ZaloAnswer` (op, quantity, day, note) or `NotAnOrder` (reason). No customer: the resolver sets it from `subject` | `VoiceAnswer` (op, quantity, day, the spoken name) or `NotACommand` (reason) |
| Guards, before the model | Reply words in the text (`injection`). Day words that give a past day, an invalid date, several days or a day beyond the horizon (that day reason). A created time that is missing or too early (`failed`, permanent) | An empty transcript (`empty`). Reply words or the answer names `kitchen_command` and `not_a_command` in it (`injection`) |
| Answer checks, after the model | Op word, number. The day is code's: a different day from the model is logged and ignored | Op word, number, name words, day |
| Resolver | Customer from `subject`. No lookup: the ledger's conditional ops decide (discipline 6) | `names.py` matches the spoken name against the day's orders in `data`: a match, `not_found` or `ambiguous`. An `add` or `set` with no match is a walk-in, keyed by the name, as today |
| Fallback | None | A `set` (total) answered `no_open_order` → `add`, same key. A `set` answered `idempotency_conflict` → `add`, same key, because on a replay of a run that already fell back, the key holds that `add` (today's V8) |
| Tools | None | None |
| Limits | 1 model call per attempt, no output retries; 20 s | 1 model call per attempt, no output retries; 15 s |
| Model route | `LLM_PROVIDER` | `VOICE_LLM_PROVIDER` |
| Accepted wrong actions | 0 on the Zalo fixture | 0 on the voice fixture (Q-INT-7) |

#### What each reject settles as

The outcomes and reason codes stay as today ([zalo-intake 6.4, 6.5, 9.9](../../specs/zalo-intake/1.requirements.md), and the voice outcome table).

| Cause | `zalo` | `voice` |
|---|---|---|
| A guard rejects the text; the model is not called | `not_an_order` with the guard's reason; a bad created time is `failed` | `failed` with `not_understood` (`empty` or `injection`) |
| The model says it is not an order | `not_an_order` with the model's reason | `failed` with `not_understood` and the model's reason |
| The answer is malformed | `failed`: a permanent failure (9.9) | `failed` with `not_understood` (`invalid output`) |
| An answer check fails | `not_an_order` with the check's reason | `failed` with `not_understood` and the check's reason |
| The resolver finds no customer, or several | Not used | `failed` with `not_found` or `ambiguous` |
| A limit is spent | `failed` with `assistant_error` | `failed` with `assistant_error` |
| The model times out on every attempt | `failed` with `retry_cap` (given up, 6.4) | `failed` with `assistant_error`, or `deadline` if the deadline passes first |

### Disciplines

1. **Channels only carry.** A channel wraps and answers. It never reads the meaning of the text, so a new channel cannot bring in new order rules.
2. **Code picks the intent.** It picks from the event's source alone. A new channel is a new source and a new intent.
3. **The model reads text; code reads data.** The model gets the text, its day and the intent's instructions, and no tools. Every lookup is code that runs after the answer, on the event's own data. An injected instruction has nothing to call and nothing to read. Text that a guard rejects never reaches the model.
4. **An answer is not a write.** The agent never calls the Order API. The worker runs the intent's answer checks, resolves the line, and sends it only if every check passes. A failed check is a reject with a reason code, never a guess (as in ADR-0009). The checks run in the worker, not as the runtime's output validator, because a validator asks the model again until some answer passes.
5. **One write per event.** The idempotency key is the event's `(channel, id)`. Only the intent's own fallback reuses that key. If the event is replayed and the model proposes something else, the ledger answers `idempotency_conflict` and keeps the first line. The event is settled `failed` with `idempotency_conflict`, so the owner sees that the two readings disagree ([zalo-intake 6.7](../../specs/zalo-intake/1.requirements.md), and the voice outcome table). The one exception is the voice fallback: a `set` that answers `idempotency_conflict` is retried as `add`, and only a conflict on that `add` fails the event. Both rules are as today.
6. **The ledger decides.** What the agent read is a hint. The line still uses the ledger's conditional ops: `reduce`, `set`, `cancel`, `delete` and `note` answer `409 no_open_order` when the customer has no open order that day ([order-ledger 2.4](../../specs/order-ledger/1.requirements.md)). The Zalo intent settles that answer `not_applied`, as today. `next_open_order` moves only a `reduce`, `set` or `cancel` to the same customer's nearest later open order ([order-ledger 9.1](../../specs/order-ledger/1.requirements.md)). The ledger supports it, but the Zalo publisher does not send it yet ([zalo-intake 4.8](../../specs/zalo-intake/1.requirements.md), task 10). Until it does, such a change is recorded `not_applied`. A change is never moved to another customer. So a change made after the read, for example by an event from the other channel, cannot corrupt anything.
7. **Every model call has limits.** One request per attempt, that is per agent run (`UsageLimits(request_limit=1)`), no output retries, and the intent's timeout. An event has up to `MAX_ATTEMPTS` attempts after per-message failures, and a retried write re-sends its stored line without a model call. A spent limit is `Reject(assistant_error)`. A provider timeout is still a per-message failure ([LLM routing](../llm-routing.md#failure-mapping)).
8. **Every decision is recorded.** The log line carries the event type, the intent and its version, the answer's op, the check result, the outcome and the `trace_id`. It never carries the text or a name ([Q-SEC-4](../quality/security.md)). The queue exports its depth per channel, the age of its oldest event, the number of dead-lettered events, and the age of the oldest `settled` event that is not closed. The Order Assistant exports, per intent and version: events by outcome and reason code, the events that hit a limit, model calls per event, and a latency histogram from take to settle. Each model call is an OpenTelemetry span that follows the GenAI semantic conventions ([R5](#references)), with message content left out (Q-SEC-4). Metrics go out over OTLP, like the traces.
9. **Accuracy is measured per intent.** The pass bar holds before an intent or a model change goes live.

### How an intent is built

An intent is a frozen record. Its answer comes from a Pydantic AI agent; its checks and its resolver are code. The sketch uses the names in the v2 documentation ([R4](#references)).

```python
class ZaloAnswer(BaseModel):              # no customer field: the resolver takes it from `subject`
    op: Literal["add", "reduce", "set", "cancel", "note"]
    quantity: int | None = None
    day: date | None = None
    note: str | None = None

class NotAnOrder(BaseModel):
    reason: str

zalo_agent = Agent(
    model_for("LLM_PROVIDER"),             # built by the model adapter from today's settings
    instructions=zalo_instructions,         # today's extractor prompt; the day words are resolved by code first
    output_type=PromptedOutput([ZaloAnswer, NotAnOrder]),
    retries={"output": 0},                  # one answer: a malformed one is a reject, never a second try
)

@dataclass(frozen=True)
class Intent:
    name: str
    version: int
    agent: Agent
    guards: Sequence[Guard]                 # run before the model
    checks: Sequence[Check]                 # run on the answer
    resolve: Resolver
    limits: UsageLimits                     # UsageLimits(request_limit=1), per attempt
    timeout_s: float

INTENTS = {"zalo": ZALO, "voice": VOICE}    # key: the channel part of the event's source
```

- **The model adapter stays the one place that knows providers** (ADR-0018). It builds a runtime model per intent from today's settings: Ollama, and Workers AI through the OpenAI-compatible endpoint ADR-0017 already uses, both at `temperature: 0`. It maps the runtime's HTTP errors and timeouts to the three failure kinds in [LLM routing](../llm-routing.md#failure-mapping). There is still no automatic fallback.
- **Prompts and checks move unchanged.** Only the hand-written JSON parsers go, replaced by the answer types. `PromptedOutput` is the starting mode because it works with every model. Step 3 of the migration measures whether `NativeOutput` does better.
- **Tool features wait.** The runtime's toolsets, tool approval and `tool_calls_limit` stay unused until an intent passes the gates below.

### When an intent may get tools

A tool loop stays possible, one intent at a time, for inputs that one answer cannot handle, such as several orders in one message or asking back on an ambiguous name. An intent gets tools only when all of these hold:

1. **A need on the fixture.** The intent's fixture has inputs that one answer plus code resolution gets wrong or refuses, and the owner wants them handled.
2. **Rule of Two.** With its tools, the intent still has at most two of the three properties ([R2](#references)). For `zalo`, a tool returns only the sender's own data, scoped by `subject`, and never a name, an id or another customer's order.
3. **Scope in code.** The tools are the intent's toolset and nothing else. Each tool takes its scope from the event, never from the model, and is authorized on every call (OWASP ASI03, [R3](#references)). Tools only read. A write is still an answer that code checks.
4. **Data sent out.** On a hosted route, Q-SEC-9 is amended to allow those tool results, and R-9 is widened, before the tools run.
5. **Measured.** On the intent's fixture and the route it will use: the accuracy bar, wrong actions within the owner's limit, and p95 latency within the intent's timeout.

Then that intent's limits gain a step limit and a tool-call limit, and ADR-0009's one-answer rule is superseded for that intent alone. Its tools get their read contracts, such as `GET /orders?customer_id=&from=` from the order ledger, as a separate change in that context (AGENTS.md P2.2). A policy engine such as Cedar ([R7](#references)) is not needed for two intents with no tools. It becomes the standard place for these rules if the number of intents and tools grows.

### Contracts this needs

- **The internal queue port**: `put`, `take`, `mark_sent` (with the line about to be sent), `release`, `settle`, `close`, and an outcome handler per channel. Channels and the Order Assistant import only this port and the event types. Contract tests run the same suite against the SQLite queue and an in-memory fake.
- **No new ledger contract.** The Zalo resolver needs no lookup, and the voice resolver uses the orders that the Voice Command API's claim already returns. A read contract is needed only when an intent earns a tool (above).

**What the model may see.** The same as today: the message text and its day (Zalo), or the transcript (voice). So [Q-SEC-9](../quality/security.md), [R-9](../risks.md) and the voice design's rule that the model never sees the day's customer list all hold unchanged. Spans and logs carry no text (Q-SEC-4).

### Order of migration

Each step is a vertical slice and keeps its accuracy report green. The queue comes first because it changes no model behaviour.

1. **Queue and Zalo channel**: the Zalo reader puts events into the queue. The Coordinator takes Zalo events from the queue in place of its in-memory inbox, and settles in place of `ack` and the audit log. It stores its line with `mark_sent` in place of `self._order`. `AckedStore` moves into the queue.
2. **Voice channel**: the `VoiceWorker`'s claim and ack become the voice channel. Its handling logic takes voice events from the queue, and its public behaviour stays the same (a facade, AGENTS.md P3.3). Until step 4 there are two consumers, so `take` accepts an optional channel. The Coordinator takes only Zalo events and the voice handling takes only voice events.
3. **Model runtime**: the model adapter builds Pydantic AI models from the same settings, and the order extractor and the voice parser move onto them as answer types. Nothing else changes, so this step is judged on its own. Both accuracy reports and the voice wrong-action count must match today's, on the local route and on the hosted route wherever the owner uses it. This step also confirms that the runtime gets structured answers from Workers AI. If either misses, the step stops and ADR-0018 stands.
4. **Order Assistant**: one worker with the two intents, each with one model call and its resolver, replaces the Coordinator's extract-and-publish rules and the `VoiceWorker`'s handling. `OrderExtractor` and `VoiceWorker` are removed, and so is TD-2.
5. **Tools, later and per intent**: only for an intent that passes [the gates](#when-an-intent-may-get-tools).

### What this changes in earlier ADRs

When this ADR is accepted, the Status lines of these ADRs change.

- [ADR-0009](0009-local-language-model-checked-by-code.md): stands for every intent. Its "one answer, no tools" rule is superseded only for an intent that passes the gates for tools. "Code checks every answer" stays.
- [ADR-0010](0010-assistant-as-mediator-with-a-separate-voice-worker.md): superseded. A durable queue replaces the in-memory inbox, and one Order Assistant serves every channel.
- [ADR-0018](0018-one-model-adapter-for-every-use-of-the-model.md): amended. A "use" is now an intent. The `ChatModel` port is replaced by the runtime's model, which the adapter builds. The environment names, the failure mapping and the no-fallback rule stay. [LLM routing](../llm-routing.md) is updated in migration step 3.
- Specs and quality scenarios: [Q-SEC-9](../quality/security.md), [R-9](../risks.md) and [Q-INT-7](../quality/interaction.md) are unchanged. The voice-commands design gains the `result_unknown` outcome.
- [ADR-0007](0007-voice-commands-go-through-a-queue-and-the-assistant.md) stands. The Supabase queue stays the chef's way in, and the voice channel moves its commands into the internal queue.
- ADR-0003, ADR-0005 and ADR-0011 stand.

### Consequences

- Good: one way in, one Order Assistant, one retry policy and one place for the checks. A new channel is an adapter, a source and an intent.
- Good: what is waiting, failing or dead-lettered can be seen and measured per channel. Today, part of that exists only in memory.
- Good: the queue replaces the `AckedStore` and the audit log, so the number of local stores stays the same.
- Good: the components diagram is the run order, and each intent is a table a reviewer can read.
- Good: the model sees and does what it does today. ADR-0009, Q-SEC-9, R-9 and Q-INT-7 hold, and no spike blocks the migration.
- Good: every lookup and the customer binding are code, with deterministic tests.
- Good: model calls get typed answers, limits and GenAI spans from a maintained runtime. A later tool loop finds tool scoping and approval ready, and none of it is code we wrote.
- Bad: a new dependency on the shop's computer, which may break between major versions after a three-month window. Pin it and upgrade on purpose, with the accuracy runs.
- Bad: messages with several orders, and asking back on an ambiguous name, still need a later change that passes the gates for tools.
- Bad: message text is now stored on the shop's disk until its event closes. Today it is held only in memory. The file needs the same protection as the Chrome profile (Q-SEC).
- Bad: a voice command passes through two queues, the Supabase one and the internal one. The back-pressure rule and the "re-ack on duplicate" rule must be tested so that no command is lost or left on "working".
- Bad: one worker handles every channel. A voice command that arrives while a Zalo event is being handled waits for it to finish. That is up to about 50 s: the Zalo model limit of 20 s plus its `POST` timeout of 30 s. The wait uses up the voice deadline, and while a voice event waits for a retry, Zalo events wait too. Splitting into one lane per channel removes this wait when it matters.
- Bad: a large migration across two capabilities' code. The specs of zalo-intake and voice-commands must be merged or re-linked ([ADR-0013](0013-living-specs-per-capability.md)).

## Open questions

1. Which inputs justify the first tool, and how many wrong actions may that intent accept? Accepting any changes [Q-INT-7](../quality/interaction.md) ("0 wrong actions"). Must voice have an undo first?
2. One capability spec, `order-intake`, with channels as sections, or one spec per channel that links to a shared design?
3. How long are closed events kept? They hold no text or names, but they are both the audit log of zalo-intake 7.1 and the duplicate check of 6.2. Until the owner sets a limit, they are kept as long as today's audit log is. A shorter limit for the duplicate keys alone, such as 30 days because Zalo Web shows only recent history, would need the audit records kept apart.

## More information

- Earlier decisions: [ADR-0003](0003-orders-as-an-append-only-ledger.md), [ADR-0007](0007-voice-commands-go-through-a-queue-and-the-assistant.md), [ADR-0009](0009-local-language-model-checked-by-code.md), [ADR-0010](0010-assistant-as-mediator-with-a-separate-voice-worker.md), [ADR-0011](0011-read-zalo-through-zalo-web.md), [ADR-0018](0018-one-model-adapter-for-every-use-of-the-model.md).
- Designs: [voice-commands](../../specs/voice-commands/2.design.md), [zalo-intake](../../specs/zalo-intake/2.design.md), [order-ledger](../../specs/order-ledger/2.design.md#contracts).
- Standards: [CloudEvents 1.0](https://github.com/cloudevents/spec), [W3C Trace Context](https://www.w3.org/TR/trace-context/).
- Accuracy reports and model routes: [LLM routing](../llm-routing.md).

## References

The outside sources behind the revision of 2026-12-13, and what each one changed in this ADR.

| | Source | What it changed |
|---|---|---|
| R1 | Beurer-Kellner et al., [Design Patterns for Securing LLM Agents against Prompt Injections](https://arxiv.org/abs/2506.08837), 2025 | Option C. Code fixes the possible actions before the text is read (the action-selector and plan-then-execute patterns), and the model sees only the text (context minimization). The paper says these patterns still leave an action's arguments open, so the resolver binds the customer from `subject`. Its advice to combine patterns and draw clear trust boundaries is why intents, checks and the resolver each hold one guard |
| R2 | Meta, [Agents Rule of Two: A Practical Approach to AI Agent Security](https://ai.meta.com/blog/practical-ai-agent-security/), 2025 | The "Rule of Two" driver, its row in the intents table, and gate 2 for tools |
| R3 | OWASP GenAI Security Project, [Top 10 for Agentic Applications](https://genai.owasp.org/2025-12-09/owasp-top-10-for-agentic-applications-the-benchmark-for-agentic-security-in-the-age-of-autonomous-ai/), 2025 | Gate 3: a tool takes its scope from the event and is authorized on every call (ASI03, identity and privilege abuse) |
| R4 | Pydantic, [Pydantic AI v2](https://pydantic.dev/articles/pydantic-ai-v2), 2026, and its documentation on [output](https://pydantic.dev/docs/ai/core-concepts/output/), [deferred tools and approval](https://pydantic.dev/docs/ai/tools-toolsets/deferred-tools/) and [instrumentation](https://pydantic.dev/docs/ai/capabilities/instrumentation/) | Option b and [How an intent is built](#how-an-intent-is-built): typed answers, `PromptedOutput` for weak local models, `UsageLimits`, and tool approval kept for later. Its durable-execution engines are not used, because the queue already gives durability |
| R5 | OpenTelemetry, [Semantic Conventions for Generative AI](https://opentelemetry.io/docs/specs/semconv/gen-ai/) | Discipline 8: each model call is a standard span, with message content left out |
| R6 | OpenAI, [Agents SDK: handoffs](https://openai.github.io/openai-agents-python/handoffs/) | Option B, turned down: with a model-chosen handoff, the model would pick the intent |
| R7 | AWS Security Blog, [Enforce least-privilege authorization in multi-agent AI chains using Cedar](https://aws.amazon.com/blogs/security/enforce-least-privilege-authorization-in-multi-agent-ai-chains-using-cedar/) | A policy engine was considered and deferred until there are more intents and tools ([When an intent may get tools](#when-an-intent-may-get-tools)) |
