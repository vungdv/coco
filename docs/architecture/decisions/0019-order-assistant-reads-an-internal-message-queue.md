# ADR-0019: One Order Assistant reads an internal message queue; channels such as Zalo and voice commands feed it

- Status: Accepted; its queue is amended by [ADR-0021](0021-intake-queue-is-a-generic-event-queue.md) (rule 4, outcome routing, dead letters and retention) and by [ADR-0023](0023-the-queue-is-a-standard-queue-and-the-worker-owns-its-state.md) (no retention at all)
- Date: 2026-12-12, revised 2026-12-13 (the model gets no tools; Pydantic AI runs the model call; trimmed to the decision and the migration plan, with the detail listed per slice); accepted 2026-12-13

## Context and problem statement

The Assistant has two pipelines that do the same job: they read free Vietnamese text and write one order line through the Order API. Zalo goes through the Coordinator and its in-memory inbox ([ADR-0010](0010-assistant-as-mediator-with-a-separate-voice-worker.md)). Voice goes through the `VoiceWorker`, whose loop, retries and domain rules live in one class. Each pipeline has its own way to take an input in, hold it, retry it and say it is done, and they share Vietnamese text helpers across a context boundary ([TD-2](../risks.md)). Every new behaviour is built twice, and a third channel would need a third pipeline.

[ADR-0009](0009-local-language-model-checked-by-code.md) limits the model to one answer per input, with no tools, because a 7B local model is unreliable at anything more. Each use also builds its own prompt, JSON parser and limits by hand on the `ChatModel` port ([ADR-0018](0018-one-model-adapter-for-every-use-of-the-model.md)). Maintained Python runtimes now provide typed answers, limits and OpenTelemetry spans, and published design patterns say how to keep untrusted text from steering a write ([References](#references)).

## Decision drivers

- **Simplicity**: one way in for every input, one component that turns it into an order line, and a diagram that is the run order (AGENTS.md P1).
- **Channels are adapters**: a new channel adds an adapter and an intent, and changes nothing in the Order Assistant.
- **Standard envelope**: every input is a CloudEvent (AGENTS.md P1.2).
- **Nothing lost, nothing done twice**: an input survives a crash, and a replay writes no second line.
- **No unchecked write**: order lines are immutable ([ADR-0003](0003-orders-as-an-append-only-ledger.md)), so every write is checked before it is sent.
- **Untrusted text never steers a write**: code decides from `source` what an input may do, following the published prompt-injection patterns ([R1](#references)).
- **Rule of Two**: within one event, an intent may read untrusted text, see private data or change state, but never all three ([R2](#references)).
- **Least data**: untrusted text sees only what its intent needs, and message text is kept only until its input is done.
- **A standard runtime for the model call**: typed answers, limits and GenAI spans from a maintained library (AGENTS.md P1, P3.1).
- **One bounded context**: intake is one context with many channels (AGENTS.md P2.2). This resolves TD-2.

## Considered options

| Group | Option | Deciding reason |
|---|---|---|
| Queue | 1. Keep two pipelines | Everything stays twice, TD-2 stays, and a new channel is a new pipeline |
| | 2. One Order Assistant behind an in-memory inbox | Nothing can see or count what is waiting, and a Zalo backlog delays the chef |
| | **3. A durable queue in the Assistant's process, consumed by one Order Assistant** | **Chosen** |
| | 4. A shared queue in Supabase | Every customer message is stored in the cloud, and the shop's machine must still be on |
| | 5. An external broker (Redis, RabbitMQ, pgmq) | One more service on the shop's computer for a few hundred messages a day |
| Inside | A. The model calls read tools in a loop (the first draft) | A 7B model is unreliable at tools, tool results break Q-SEC-9 on a hosted route, and wrong actions must be accepted |
| | B. Specialist agents with model-chosen handoffs ([R6](#references)) | The model would pick the intent, which is what an injected instruction aims at |
| | **C. One answer, no tools, and code resolves it** ([R1](#references)) | **Chosen**: the model sees and does what it does today |
| Runtime | a. A hand-written prompt and parser per use | Every intent rebuilds its answer type, limits and spans |
| | **b. Pydantic AI v2** ([R4](#references)): typed answers, `UsageLimits`, prompted output, GenAI spans, tool approval for later | **Chosen**. Unlike LiteLLM, turned down in ADR-0018, it is more than a provider shim |
| | c. LangGraph | Its checkpoints duplicate the queue, and it brings the LangChain stack |
| | d. Google ADK or Microsoft Agent Framework | Each is built around a cloud the shop does not use |

## Decision outcome

Option 3, option C and option b.

- The queue is a SQLite file next to today's local stores. Channels put events in; one Order Assistant takes them one at a time and settles each; the queue hands the outcome back to the channel that put the event.
- Inside the Order Assistant, code picks the intent. The model answers once and calls no tools. Code guards the text, checks the answer, resolves it to one line and sends it.
- Pydantic AI v2 runs the model call. The model adapter stays the one place that knows providers and builds the runtime's model from today's settings.
- An intent gets tools only after it passes the [gates for tools](#gates-for-tools).

### Parts and run order

How one input runs, from its channel to the ledger and back. Blue boxes are built in this repo, the dark blue box is the one this ADR is about, white boxes are shared modules, and grey dashed boxes run outside this repo. The numbers on the arrows are the run order.

```mermaid
flowchart LR
  subgraph asst ["The Assistant<br/><small>apps/assistant</small>"]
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
| Order Assistant | Takes one event at a time, picks the intent from the event's source, guards the text, runs the agent, checks the answer, resolves it to one line, writes the line and settles the event. Owns the trace, the status line and one named retry policy for every outbound call. | Read a source, answer a source, choose its own intent |

**Inside the Order Assistant**, for one event it has taken (steps 3 to 6 above):

- The worker picks the intent from the event's `source` and runs the intent's guards on the text. Text a guard rejects never reaches the model.
- The agent asks the model once, with the intent's instructions and answer type, and returns a typed answer or a reject. It never writes, retries, calls a tool or sees ledger data.
- The worker runs the intent's answer checks. The resolver turns the answer into one line from the event's own data: the customer from `subject` (Zalo), or the spoken name matched against the claim's orders (voice).
- The worker sends the line through the Order API client, then settles or releases the event.

### Architectural rules

1. **Channels only carry.** A channel wraps and answers. It never reads the meaning of the text.
2. **Code picks the intent** from the event's `source` alone. The text and the model's answer cannot choose or change it.
3. **Every input is a CloudEvent keyed by `(channel, id)`**, which is also the Order API's `(source, external_id)`. That `source` stays `zalo` or `voice`, so the board and `claim_voice_command` keep working.
4. **The queue is durable, with one lane**: voice first, and oldest first within each channel, through retries too. It removes duplicates, retries by release, dead-letters after the last attempt and routes the outcome back. One lane per channel is a later decision.
5. **The model answers once, with no tools.** Code guards the text before the model, checks the answer after it in the worker (never as a runtime validator that asks again), and resolves and writes one line. A failed check is a reject, never a guess.
6. **A Zalo line's customer comes from `subject`**, set by the channel from the sender's Zalo id, never from the text or the answer.
7. **One write per event, and the ledger decides.** Only the intent's own fallback reuses the key. The ledger's conditional ops apply the line and never move it to another customer.
8. **Every model call has limits**: one request per attempt, no output retries, and the intent's timeout.
9. **Every decision is recorded**: a log line with the intent and its version, the outcome and the `trace_id`, never text or a name ([Q-SEC-4](../quality/security.md)); OTLP metrics per channel and per intent; GenAI spans with no content ([R5](#references)).
10. **Accuracy per intent gates any change** to an intent or a model.

### Intents

An intent is a named, versioned record that code chooses from the event's `source`. Its full fields are settled in migration step 4.

| | `zalo` | `voice` |
|---|---|---|
| Trust | A customer; untrusted | Staff; trusted |
| Customer | The event's `subject` | A spoken name, matched by code against the day's orders |
| What the model sees (Rule of Two, [R2](#references)) | The text and its day: untrusted text and a write, so no private data | The transcript only: the day's orders stay in code |
| Ops | add, reduce, set, cancel, note | add, reduce, set (total), cancel, delete |
| Accepted wrong actions | 0 on the Zalo fixture | 0 on the voice fixture (Q-INT-7) |

So [Q-SEC-9](../quality/security.md), [R-9](../risks.md) and the voice rule that the model never sees the customer list hold unchanged, and no new ledger contract is needed.

### Gates for tools

A tool loop stays possible, one intent at a time, for inputs that one answer cannot handle, such as several orders in one message. An intent gets tools only when all of these hold:

1. **A need on the fixture**: inputs that one answer plus code resolution gets wrong or refuses, which the owner wants handled.
2. **Rule of Two**: with its tools the intent still has at most two of the three properties. A `zalo` tool returns only the sender's own data, never a name, an id or another customer's order.
3. **Scope in code**: the intent's toolset only; each tool takes its scope from the event, never the model, and is authorized on every call (OWASP ASI03, [R3](#references)). Tools only read.
4. **Data sent out**: on a hosted route, Q-SEC-9 is amended and R-9 widened first.
5. **Measured**: on the intent's fixture and route, the accuracy bar, wrong actions within the owner's limit, and p95 latency within the timeout.

Then that intent gains step and tool-call limits, ADR-0009's one-answer rule is superseded for it alone, and its tools get their read contracts as separate changes in their own contexts. A policy engine such as Cedar ([R7](#references)) waits until intents and tools grow.

### Order of migration

Each step is a vertical slice. The queue comes first because it changes no model behaviour. What a step's design settles is decided in that slice, not here.

1. **Queue and Zalo channel**
   - Scope: the Zalo reader puts events in the queue. The Coordinator takes them in place of its inbox and settles in place of `ack` and the audit log. `AckedStore` keys move in as `('zalo', key)`.
   - Exit: the queue port's contract suite passes on SQLite and on an in-memory fake; the Zalo accuracy report and audit statuses match today's; a restart or a re-read writes no second line.
   - This slice's design settles:
     - the CloudEvent attributes of each channel;
     - the Zalo `source` from Zalo Web's conversation key, percent-encoded, never the group's title;
     - the queue states, and the `put`, `take`, `release`, `settle` and `close` rules;
     - attempt counting: a clean stop releases the event in flight with no attempt; only an unclean exit counts one;
     - `mark_sent`, which stores the line before each `POST`, so a retry re-sends it without the model;
     - the failure kinds (systemic, per message, permanent) and the status line;
     - what stays after `close`, which keeps preorder 7.1's audit fields, the created time included, and retention;
     - the queue's and the Order Assistant's metrics.
2. **Voice channel**
   - Scope: claim and ack become the voice channel, and the voice handling takes voice events behind a facade (AGENTS.md P3.3). Until step 4, `take` accepts a channel, so each of the two consumers takes only its own.
   - Exit: the voice tests pass through the facade; crash and restart tests lose no command and leave none on "working"; the board shows `result_unknown`.
   - This slice's design settles:
     - the voice deadline under the 2-minute lease, counting the wait behind one Zalo event and capping every call at the time left;
     - `result_unknown` when the answer to a sent `POST` never came, after a crash too;
     - no Zalo event is taken while a voice event waits for a retry;
     - back-pressure: one voice event that is not closed at a time;
     - re-ack on a duplicate only before `close`, and what a closed duplicate does;
     - a voice ack that keeps failing holds only the voice channel, which claims nothing new until it closes.
3. **Model runtime**
   - Scope: the model adapter builds Pydantic AI models from the same settings, and the extractor and the voice parser move onto answer types. Nothing else changes.
   - Exit: both accuracy reports and the voice wrong-action count match today's, on every route in use. If they do not, the step stops and ADR-0018 stands.
   - This slice's design settles:
     - the intent record and the agent, as code;
     - `PromptedOutput` or `NativeOutput`;
     - the mapping of the runtime's errors to the three failure kinds;
     - structured answers on Workers AI.
4. **Order Assistant**
   - Scope: one worker with the two intents replaces the Coordinator's extract-and-publish rules and the `VoiceWorker`'s handling. `OrderExtractor`, `VoiceWorker` and TD-2 go.
   - Exit: both fixtures keep step 3's accuracy and 0 wrong actions, and outcomes and reason codes match today's.
   - This slice's design settles:
     - each intent's guards, answer type, answer checks, resolver, limits and model route;
     - the voice fallback `set` → `add` on `no_open_order`, and on `idempotency_conflict` when a replay finds the earlier `add`;
     - Zalo messages with no `subject`: the shop's own may only add, and a customer's with no readable id stays keyed by name and is counted;
     - what each reject, and an `idempotency_conflict` between two readings, settles as, per intent, as today;
     - `next_open_order` for Zalo, pending preorder task 10;
     - the five ops that answer `no_open_order`, and the three that `next_open_order` can move.
5. **Tools, later and per intent**
   - Scope: tools for one intent.
   - Exit: the [gates for tools](#gates-for-tools) pass.

### What this changes in earlier ADRs

When this ADR is accepted, the Status lines of these ADRs change.
- [ADR-0009](0009-local-language-model-checked-by-code.md) stands. Its "one answer, no tools" rule is superseded only for an intent that passes the gates for tools.
- [ADR-0010](0010-assistant-as-mediator-with-a-separate-voice-worker.md) is superseded: a durable queue replaces the in-memory inbox, and one Order Assistant serves every channel.
- [ADR-0018](0018-one-model-adapter-for-every-use-of-the-model.md) is amended: a "use" is now an intent, and the runtime's model replaces the `ChatModel` port. The settings, the failure mapping and the no-fallback rule stay. [LLM routing](../llm-routing.md) is updated in step 3.
- [ADR-0007](0007-voice-commands-go-through-a-queue-and-the-assistant.md), ADR-0003, ADR-0005 and ADR-0011 stand. Q-SEC-9, R-9 and Q-INT-7 are unchanged. The voice-commands design gains `result_unknown`.

### Consequences

- Good: one way in, one Order Assistant, one retry policy and one place for the checks; a new channel is an adapter, a source and an intent.
- Good: what is waiting, failing or dead-lettered is visible per channel, and the queue replaces `AckedStore` and the audit log.
- Good: the model sees and does what it does today, so no spike blocks the migration; lookups and the customer binding are tested code.
- Bad: a new dependency that may break between major versions after a three-month window: pin it and upgrade with the accuracy runs.
- Bad: messages with several orders, and asking back on an ambiguous name, need a later change that passes the gates for tools.
- Bad: message text sits on the shop's disk until its event closes, so the file needs the same protection as the Chrome profile.
- Bad: one worker serves both channels, so a voice command can wait behind one Zalo event; one lane per channel removes this when it matters.
- Bad: a large migration across two capabilities, whose specs must be merged or re-linked ([ADR-0013](0013-living-specs-per-capability.md)).

## Open questions

1. Which inputs justify the first tool, and how many wrong actions may that intent accept? Accepting any changes Q-INT-7. Must voice have an undo first?
2. How long are closed events kept? They hold no text, but they are both the audit log (preorder 7.1) and the duplicate check (6.2). Until the owner sets a limit, they are kept as long as today's audit log is.

## More information

- Earlier decisions: [ADR-0003](0003-orders-as-an-append-only-ledger.md), [ADR-0007](0007-voice-commands-go-through-a-queue-and-the-assistant.md), [ADR-0009](0009-local-language-model-checked-by-code.md), [ADR-0010](0010-assistant-as-mediator-with-a-separate-voice-worker.md), [ADR-0011](0011-read-zalo-through-zalo-web.md), [ADR-0018](0018-one-model-adapter-for-every-use-of-the-model.md).
- Designs: [voice-commands](../../specs/voice-commands/2.design.md), [preorder](../../specs/preorder/2.design.md), [order-ledger](../../specs/order-ledger/2.design.md#contracts).
- Standards: [CloudEvents 1.0](https://github.com/cloudevents/spec), [W3C Trace Context](https://www.w3.org/TR/trace-context/).
- Accuracy reports and model routes: [LLM routing](../llm-routing.md).
- The detail from the review rounds, before it moved to each slice's design: commit `f742f93`.

## References

The outside sources behind the revision of 2026-12-13, and what each one changed in this ADR.

| | Source | What it changed |
|---|---|---|
| R1 | Beurer-Kellner et al., [Design Patterns for Securing LLM Agents against Prompt Injections](https://arxiv.org/abs/2506.08837), 2025 | Option C: code fixes the possible actions before the text is read, and the model sees only the text. Because these patterns leave an action's arguments open, rule 6 binds the Zalo customer from `subject` |
| R2 | Meta, [Agents Rule of Two: A Practical Approach to AI Agent Security](https://ai.meta.com/blog/practical-ai-agent-security/), 2025 | The "Rule of Two" driver, the "What the model sees" row of the intents table, and gate 2 |
| R3 | OWASP GenAI Security Project, [Top 10 for Agentic Applications](https://genai.owasp.org/2025-12-09/owasp-top-10-for-agentic-applications-the-benchmark-for-agentic-security-in-the-age-of-autonomous-ai/), 2025 | Gate 3: a tool takes its scope from the event and is authorized on every call (ASI03) |
| R4 | Pydantic, [Pydantic AI v2](https://pydantic.dev/articles/pydantic-ai-v2), 2026, and its documentation on [output](https://pydantic.dev/docs/ai/core-concepts/output/), [deferred tools and approval](https://pydantic.dev/docs/ai/tools-toolsets/deferred-tools/) and [instrumentation](https://pydantic.dev/docs/ai/capabilities/instrumentation/) | Option b, rule 8, and migration step 3. Its durable-execution engines are not used, because the queue already gives durability |
| R5 | OpenTelemetry, [Semantic Conventions for Generative AI](https://opentelemetry.io/docs/specs/semconv/gen-ai/) | Rule 9: each model call is a standard span, with no message content |
| R6 | OpenAI, [Agents SDK: handoffs](https://openai.github.io/openai-agents-python/handoffs/) | Option B, turned down: with a model-chosen handoff, the model would pick the intent |
| R7 | AWS Security Blog, [Enforce least-privilege authorization in multi-agent AI chains using Cedar](https://aws.amazon.com/blogs/security/enforce-least-privilege-authorization-in-multi-agent-ai-chains-using-cedar/) | A policy engine, considered and deferred in [Gates for tools](#gates-for-tools) |
