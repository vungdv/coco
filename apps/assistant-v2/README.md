# Assistant v2

The Assistant that runs at the shop ([ADR-0040](../../docs/architecture/decisions/0040-the-shop-runs-assistant-v2-before-its-resilience-step.md)), the redesign of the [first assistant](../assistant/README.md), which is retired. It takes the events waiting in the restaurant's event queue in Supabase, each one a [CloudEvent](https://cloudevents.io/), and asks the model about each. An event is a Zalo message, or a command the chef spoke to the board, already turned into text. Each kind has its own prompt. A [guard](#the-guard) checks the message and the answer. A Zalo message's decision is [saved in the order book](#what-a-zalo-message-saves); a spoken command [changes an order, and the chef is answered](#what-a-spoken-command-does). What it does not do yet is [below](#what-it-does-not-do-yet).

## Setup

Install [uv](https://docs.astral.sh/uv/), then:

```bash
cd apps/assistant-v2
uv sync
```

## Run

[Ollama](https://ollama.com) must be running, with the model pulled (`ollama pull qwen2.5:7b-instruct`). Set where the queue is and the restaurant's key ([how to make a key](../../README.md#go-live-with-supabase)):

```bash
export SUPABASE_URL=...       # the Supabase project
export SUPABASE_API_KEY=...   # a restaurant's API key; never commit or share it
uv run assistant
# {"time": "...", "level": "INFO", "event": "event_handled", "key": "g8209/1797820200001_1", "type": "intake.zalo.message.v1",
#  "intent": "preorder", "intent_version": 1, "status": "done", "decision": {"kind": "record_order", "op": "add", "qty": 2,
#  "date": "2026-12-22"}, "line": {"result": "stored", "op": "add", "date": "2026-12-22", "total": 2}, "trace_id": "...", "span_id": "..."}
# ...
```

First it logs [what it runs with and what answers](#read-the-start). It then takes the events of `inbox.voice`, then those of `inbox.zalo`, through the [Event Queue API](../../supabase/functions/event-queue/openapi.yaml). For each one it writes [one log line](#find-what-was-not-saved): the event's key, the decision and what became of it. Then it removes the event from the queue. When no event is waiting, it logs `no_event` and asks again a second later. Ctrl+C, closing the terminal or `kill` stops it after the event in hand, so that event is removed first; a second Ctrl+C stops it at once. While a spoken command waits, no Zalo message is taken.

**Run one Assistant per restaurant**, and never the first assistant beside it: both take events from the same inboxes. To try a change, use a local Supabase, or a test restaurant with its own key.

An event is removed only after its order line is saved and its log line is written. When the model answers with no decision, or the event is of a type the agent does not read, the log line has the status `failed` and the decision `no_usable_answer`, as the [evals](#check-how-well-the-model-answers) grade it, and the run goes on. The model gives the same answer to the same event, so leaving it would hold back every one behind it.

Any other failure, such as Ollama not running, does not stop the run. The Assistant logs `event_not_handled` with the event's key and a `reason`, gives the event back to the queue, waits, and tries again. The wait is a random time of up to 2 seconds, and that limit doubles with each failure in a row, up to a minute. So once the cause is gone, the Assistant goes on within a minute; restart it to go on at once. A changed setting, such as a new key, needs a restart. A spoken command is tried until its deadline, then the chef is asked to check the order. What the log says when something is down:

```bash
# {"time": "...", "level": "WARNING", "event": "event_not_handled", "key": "...", "status": "failed", "error": "Unavailable", "reason": "model: no connection", ...}
```

| `reason` | Do this |
|---|---|
| `model: no connection` | Start Ollama |
| `model: not found` | `ollama pull` the model in `OLLAMA_MODEL` |
| `order book: HTTP 401`, `event queue ...: HTTP 401` | Check `SUPABASE_API_KEY`, and restart |
| `order book: HTTP 422`, or the same `key` failing again and again | The order book refuses this event each time, and the events behind it wait. Tell the developer |

A call that takes too long is cut off: 60 seconds for the model, 10 for each step of a call to Supabase.

To try the sample events in [tests/data/input.jsonl](tests/data/input.jsonl), put them in the queue first:

```bash
jq -c 'if .type == "intake.voice.command.v1" then {queue: "inbox.voice", event: (.data.deadline = now + 105)}
       else {queue: "inbox.zalo", event: .} end' \
  tests/data/input.jsonl |
while read -r body; do
  curl -sf -X POST "$SUPABASE_URL/functions/v1/event-queue/publish" \
    -H "x-api-key: $SUPABASE_API_KEY" -H 'content-type: application/json' -d "$body"
done
```

The spoken commands get a new deadline, 105 seconds from now, as the database gives them; a later one changes no order. Use invented messages only, because the file is in git.

The event's `type` decides what the model is asked:

| `type` | Who makes the event | Prompt | The model answers with |
|---|---|---|---|
| `intake.zalo.message.v1` | The Zalo reader ([schema](../zalo-reader/contracts/intake.zalo.message.v1.schema.json)) | [preorder/prompt.py](src/assistant/preorder/prompt.py) | A JSON object: `record_order` or `ignore_message` |
| `intake.voice.command.v1` | The database, when the chef speaks ([`send_voice_command`](../../supabase/migrations/20261218010000_voice_command_queue.sql)) | [voice/prompt.py](src/assistant/voice/prompt.py) | A JSON object: `kitchen_command` or `not_a_command` |

Ollama holds each answer to the JSON schema of its form, so the model cannot write a value outside the lists, such as a reason the code does not know. For a Zalo message the schema is also in the instructions, because Ollama does not show it to the model.

A Zalo message with a `subject` (the customer's Zalo id) is read with the customer's open orders: before the model is asked, the turn reads them through the [Order API](../../supabase/functions/orders/openapi.yaml) as they stood just before the message's `time`, so neither its own line nor a later one counts. The model sees each day and total above the message, never a name, an id or a note, so it reads "À 5s nhé" against the order it corrects, and a thank-you changes nothing. An order that holds only notes is left out. A message with no `subject`, a message the guard stops, and a spoken command read no orders ([the design](../../docs/specs/order-assistant/2.design-assistant-v2-order-book.md#4-change-2-read-the-message-with-the-customers-open-orders)). The read needs the Order API's `GET`; an Order API without it answers `405`, and the message is tried again without end.

In a Zalo message, day words such as "mai" (tomorrow) count from the event's `time`, not from the day of the run. For a spoken command, the model sees only the words, never the day's customers that the event also lists. It could "correct" a misheard name to the wrong person.

An event of any other type gets no usable answer, and the model is not asked about it.

To use another address or model, set `OLLAMA_URL` or `OLLAMA_MODEL`. To hide the library's banner, set `PYDANTIC_AI_NO_BANNER=1`. The command turns off the library's check for a newer version, so the Assistant calls only the model, Supabase and the telemetry address.

### Read the start

The first lines say what the Assistant runs with: the Supabase project, the limits, and the model of each kind of event. Then comes one `dependency_checked` line for each system it needs:

```bash
# {"time": "...", "level": "INFO", "event": "wired", "supabase": "<project>.supabase.co", "limits": {...}}
# {"time": "...", "level": "INFO", "event": "intent_wired", "intent": "preorder", "intent_version": 1, "provider": "ollama", "model": "qwen2.5:7b-instruct"}
# {"time": "...", "level": "INFO", "event": "dependency_checked", "dependency": "event_queue", "available": true}
# {"time": "...", "level": "ERROR", "event": "dependency_checked", "dependency": "model", "available": false, "reason": "model: not found"}
```

A system that does not answer is an `ERROR` line. The Assistant starts all the same, and events wait until it is mended. The checks save no order and take no event. When a system hangs, they take 10 seconds.

| `reason` | Do this |
|---|---|
| `event queue depth: HTTP 401`, `order book: HTTP 401`, `UnicodeEncodeError` | Check `SUPABASE_API_KEY`, and restart. `UnicodeEncodeError` means that the key was pasted with a character it cannot have, such as a curly quote |
| `event queue depth: HTTP 404`, `order book: HTTP 404` | Check `SUPABASE_URL`. If it is right, the function is not deployed |
| `event queue depth: ...` or `order book: ...`, anything else | Check the internet connection and the Supabase status page |
| `model: not found` | `ollama pull` the model in `OLLAMA_MODEL` |
| `model: ConnectError` | Start Ollama |
| `no result within 10 s` | That system hangs. Check the internet connection for Supabase, and restart Ollama for `model` |

### When orders stop

While something is down, the log says it once for each kind of input, as an error with what to do, and once more when it is over:

```bash
# {"time": "...", "level": "ERROR", "event": "pipeline_state", "intent": "preorder", "state": "MODEL_UNAVAILABLE", "before": "OK",
#  "reason": "model: no connection", "fix": "the model cannot be asked: start Ollama, and pull the model when it is not found", ...}
# {"time": "...", "level": "INFO", "event": "pipeline_state", "intent": "preorder", "state": "OK", "before": "MODEL_UNAVAILABLE", ...}
```

| `state` | Do this |
|---|---|
| `API_KEY_REFUSED` | Supabase refuses the key. Correct `SUPABASE_API_KEY`, and restart |
| `ORDER_SERVICE_UNAVAILABLE` | Check the internet connection and the Supabase status page. The Assistant goes on by itself |
| `MODEL_UNAVAILABLE` | Start Ollama, or `ollama pull` the model when the reason is `model: not found`. The Assistant goes on by itself |

No order is lost meanwhile. An event that fails for a reason of its own changes no state: look for `event_not_handled` with the same `key` again and again.

### Is it alive, is it ready?

While the Assistant runs, you or a monitoring program can ask it, on the same computer:

```bash
curl -i http://127.0.0.1:8081/livez
curl -i http://127.0.0.1:8081/readyz
```

| Question | `200` | `503` | No answer |
|---|---|---|---|
| `/livez`: is it alive? | It works, or waits for events | It hangs: it took no step for 150 seconds. Restart it | It does not run |
| `/readyz`: is it ready? | It takes events, and Supabase and the model answer | The answer names what fails. Mend that with [the table above](#read-the-start). A restart helps only after a changed setting | It does not run |

Give a monitor a timeout of 15 seconds for `/readyz`, and let only `/livez` trigger a restart. The results of `/readyz` are kept for 10 seconds.

To use another port, set `HEALTH_PORT`. When the port is taken, the Assistant does not start and says `HEALTH_PORT 8081: Address already in use; is another Assistant running?`. On a Mac, the start may not notice a program that uses the port on all addresses, as many development servers do. The Assistant then answers on `127.0.0.1` in its place, so set another port here too.

### Find what was not saved

The log is one JSON object per line on stdout. It holds keys, labels and numbers, never a customer's words or name, so it can be kept in a file. A `no_event` line comes every second while the queue is empty, so an idle day adds about 8 MB. To list the events that made no line in the order book, and why, with [jq](https://jqlang.org):

```bash
uv run assistant >> ~/assistant.log   # watch it with: tail -f ~/assistant.log
jq -c 'select(.status and .status != "done") | [.time, .key, .status, .reason // .error]' ~/assistant.log
```

A Zalo message's `key` is Zalo's id for it. A message saved as a note has the status `done`, `"op": "note"` in its `line`, and a `reason` why it is no order. Every field and status is in [the design](../../docs/specs/order-assistant/2.design.md#the-log).

Each line also goes to [the local stack](../../local/obs/README.md), which keeps it for 14 days. To list the same events there, open **Explore** in Grafana, pick Loki and run:

```logql
{service_name="assistant-v2"} | assistant_status!="" | assistant_status!="done"
```

### What it does not do yet

The shop runs this Assistant before these are built. Each one is a [task](../../docs/specs/order-assistant/3.tasks.md#gaps-since-the-switch), in this order:

| Gap | What the shop sees | Until then | Task |
|---|---|---|---|
| It never gives up on an event | An event that fails each time, such as one the order book refuses, is tried about once a minute, and those behind it wait | Look for `event_not_handled` in the log now and then | 8 |
| It reads the shop's own messages in the group, instead of skipping them | A message from the shop's own Zalo account can change an order or add a note, though it never opens one | Staff undo the line on the board | 10 |
| Only the local model | Needs Ollama and the model on the shop's computer | | 11 |

## What a Zalo message saves

Each Zalo decision becomes one line in the order book, through the [Order API](../../supabase/functions/orders/openapi.yaml), as the first assistant's resolver wrote it. [preorder/lines.py](src/assistant/preorder/lines.py) makes the line; the full table, with the [preorder](../../docs/specs/preorder/1.requirements.md) criterion of each row, is in [the design](../../docs/specs/order-assistant/2.design-assistant-v2-order-book.md#32-a-zalo-decision-as-an-order-line).

| Decision | Line |
|---|---|
| `record_order` `add` | Adds the portions |
| `record_order` `reduce`, `set` or `cancel` | Changes the order; from a customer with no open order, it is saved as a note instead. A set of 0 is a cancel |
| `record_order` `note`, or with `multiple_orders` | A note, which opens the order when none is open |
| `blocked` or `ignore_message` | A note, so the kitchen sees every customer message |
| `ignore_message` with reason `other chat` or `no sender` | None |

The line's key is the event's `id`, so a message handled again is a replay, never a second line. The shop's own messages never open an order, and without a sender id they may only add. A message with no words makes no note.

What the order book answers is in the log line:

| Answer | `status` | The event |
|---|---|---|
| The line is saved, or was already (`201`, `200`) | `done`, and in `line`: `stored` or `replay`, the order's day, total and the op stored | Removed |
| The message's key was used with other content (`409`) | `not_applied`, reason `conflict`: the first line stands | Removed |
| The shop's own change finds no open order (`409`) | `not_applied`, reason `no open order` | Removed |
| Anything else | `failed`, with the `reason` | Given back, and tried again |

## What a spoken command does

The guard has checked that the name, the action and the number were really said. Then [voice/names.py](src/assistant/voice/names.py) looks the name up among the day's orders, which the event lists, and [voice/lines.py](src/assistant/voice/lines.py) makes the order line. The answer goes to the event's `replyto`, the chef's own queue, and the board shows it. The rules of matching a name and every outcome are in [the voice design](../../docs/specs/voice-commands/2.design.md#outcomes).

| What happens | The chef's answer | `status` and `reason` in the log |
|---|---|---|
| The order is changed, or a new name with a number opens one | The name, the new total and the change | `done`, with the order's day and total in `line` |
| The words are no command, or the guard blocked them, or the model gave no usable answer | Not understood | `failed`, `not_understood` |
| The name fits several customers | Their names, to say one in full | `failed`, `ambiguous` |
| A change for a name with no order that day | Not found | `failed`, `not_found` |
| The customer's order is already delivered, so none is open | No open order | `not_applied`, `no_open_order` |
| The command is past its deadline, 105 seconds after it was spoken | Check the order | `failed`, `result_unknown` |

A late command changes nothing, because the chef may have fixed the order by hand since. It is late when the Assistant was stopped or died, or when something it needs was down until the deadline.

## The guard

Plain code that decides whether an action is allowed, in the `guard.py` of each kind: [preorder/guard.py](src/assistant/preorder/guard.py) and [voice/guard.py](src/assistant/voice/guard.py), with the Vietnamese words they match in [vietnamese](src/assistant/vietnamese). It runs before the model is asked and again on its answer.

First, a Zalo message must come from a private chat or from the kitchen's group, `Cơm Phương Bắc 😍0962832752` (`KITCHEN_GROUP`). The group name must match exactly. Any other message is ignored without asking the model, and no note for staff is made. That covers a message from another group, one from a group with no name shown, and one that does not say which chat it is from:

```bash
# ... "status": "skipped", "reason": "other chat", "decision": {"kind": "ignore_message", "reason": "other chat"} ...
```

A message with no sender name is ignored the same way, as the [preorder](../../docs/specs/preorder/1.requirements.md) criterion 5.3 asks. The Zalo reader sends an empty name when Zalo shows only the sender's id. The order book refuses a line with no name, so the message would hold back every one behind it:

```bash
# ... "status": "skipped", "reason": "no sender", "decision": {"kind": "ignore_message", "reason": "no sender"} ...
```

Then, what the words do not plainly say is blocked:

```bash
# ... "status": "done", "reason": "several dates", "decision": {"kind": "blocked", "reason": "several dates"} ...
```

| Reason | Zalo message | Spoken command |
|---|---|---|
| `injection` | It holds the model's own reply words, such as `record_order` | The same |
| `past day`, `invalid date`, `several dates`, `beyond horizon` | Its day cannot be used, or is over 31 days ahead | |
| `another day` | | It names another day than the one on the screen |
| `name not said` | | The customer is not in the words |
| `unclear change` | The model reads a change with no word for it, such as "bớt" or "hủy" | The same, also for "thêm" and "xoá" |
| `bad quantity` | The number is missing, made up or over 99 | The same, or a number beside "huỷ" or "xoá" |

The guard also corrects an answer when the words are plain: the day always comes from the words, never from the model.

## See what a run did

Start the [local observability stack](../../local/obs/README.md) first. Then each event sends a trace (a `process inbox.zalo` or `process inbox.voice` span, under it a `turn` span, and under that the read of the customer's open orders, the model call, its time and tokens), its token counts and its scores. The Assistant also sends [numbers for monitoring](#numbers-for-monitoring). The `turn` span of a Zalo message with a customer says how many open orders the Order API answered (`assistant.open_orders.answered`) and how many the model was shown (`assistant.open_orders.shown`). The [AI Observability dashboard](http://localhost:3000/d/ai-observability) sums them up. A turn joins the trace named in the event's `traceparent`. To read one, open Grafana's **Explore**, pick Tempo and search for the service `assistant-v2`. The `process` span has the status OK when the event was handled successfully, so `{ name =~ "process.*" && status = ok }` finds those, and `status = error` finds the tries that failed. A message whose order was not saved, such as `not_applied`, has neither.

### Numbers for monitoring

The owner's dashboard and alerts need these. The [monitoring design](../../docs/specs/monitoring/2.design.md#contracts-the-numbers) defines each one. They are sent once a minute in the background, so an order never waits for them.

| Number | Says |
|---|---|
| `bep.assistant.last_progress.time` | When the loop last took a step or began a wait. It stays fresh while something is down, because the Assistant still works |
| `bep.input.outcomes` | What became of each handled event, by `channel`, `status`, `reason` and `line` |
| `bep.input.duration` | The time from when the event was written to its outcome |
| `messaging.process.duration` | Each try to handle an event. A try that failed has an `error.type`. It follows the OpenTelemetry messaging conventions v1.46.0 |
| `bep.dependency.available` | 1 when the order book or the model answers its check, 0 when not, by `dependency`. They are the checks of [`/readyz`](#is-it-alive-is-it-ready), asked once for each export. While one hangs, the export is up to 10 seconds late |
| `http.client.request.duration` | Each call to the order book and the event queue, by its fixed path in `url.template`. It follows the HTTP conventions v1.46.0 |

The `error.type` of a failed try names the part and the failure:

| Part | `error.type` |
|---|---|
| Model | `model.no_connection`, `model.http_502`, `model.http_503`, `model.http_504`, `model.key_refused`, `model.not_found`, `model.quota_used_up`, `model.rate_limit`, `model.unavailable`, `model.event_too_long` |
| Order book | `order_book.no_connection`, `order_book.connection_lost`, `order_book.timeout`, `order_book.unreadable_answer`, or `order_book.http_` and the status |
| Event queue, when it does not take the chef's answer | `event_queue.no_connection`, `event_queue.connection_lost`, `event_queue.timeout`, or `event_queue.http_` and the status |
| Any other error | The name of its class, such as `ModelHTTPError` for a `500` from the model, or `ModelRequestTimeout` for a model that is too slow |

After you add a reason or a status to a handler, add it to the handler's `outcomes` too. Each one listed there is sent as zero at the start, so that its first case is counted.

### What is never sent

The words of a message or command are never sent, and neither is the model's answer. The `outcome` score says what the turn decided. An error is sent with its type only.

### Scores

Every event the agent reads gets a score for what its decision would do, from [telemetry/scores.py](src/assistant/telemetry/scores.py). The score is sent as a log event, `gen_ai.evaluation.result`, on the `turn` span, so the trace shows it and Loki keeps it. The dashboard's **Live scores** row shows the share of events with each `outcome`, and counts the blocked events by `block_reason`. An event the guard blocks gets a second score, `block_reason`, with one of [the guard's reasons](#the-guard).

| `outcome` | What the decision would do |
|---|---|
| `order` | Record or change an order |
| `note` | Save a note for staff |
| `several orders` | Leave several orders in one message to staff, who must split them |
| `ignored` | No order changes: the message is not a pre-order, and is saved as a note. Nothing at all for a chat the kitchen takes no orders in |
| `command` | Change one customer's order on the chef's word |
| `not a command` | Nothing: the chef is told |
| `blocked` | No order changes: the guard stopped it. A Zalo message is saved as a note for staff |
| `no usable answer` | Nothing: the turn raised an error. An event of a type the agent does not read has no turn, so no score |

A score is a fixed label. It needs no right answer, so it can score live messages, unlike [the evals](#check-how-well-the-model-answers). The scores are made just after each turn, in the background, and the command waits for them before it ends.

Without the stack, a run still answers, but it prints export errors on stderr every few seconds, also while the queue is empty, and takes several seconds longer to end. To send nothing, set `OTEL_SDK_DISABLED=true`; the log is then on stdout only. To send elsewhere, set `OTEL_EXPORTER_OTLP_ENDPOINT`.

## Check how well the model answers

After a change to a prompt, a tool or the model, ask the real model about every test case. Ollama must be running, as for a normal run.

```bash
uv run python -m evals                 # all four sets
uv run python -m evals zalo-messages   # one set
```

It prints a report for each set: every measure, the most important first, then every miss with the right answer beside it. Last comes what changed since the [accepted result](#accept-a-result). A full run takes about 11 minutes. Nothing is sent to the observability stack.

| Set | Cases | What it is for |
|---|---|---|
| [zalo-messages](evals/cases/zalo-messages.yaml) | 109 Zalo messages | Tuning the prompt |
| [zalo-held-out](evals/cases/zalo-held-out.yaml) | 40 Zalo messages | Checking that the tuning also helps messages it never saw. Never change the prompt because of a miss here |
| [voice-commands](evals/cases/voice-commands.yaml) | 81 spoken commands | Tuning the voice prompt |
| [voice-held-out](evals/cases/voice-held-out.yaml) | 40 spoken commands | The same check for the voice prompt, with the same rule |

Each case gets one result:

| Result | Meaning |
|---|---|
| right | It would do the right thing to the order book. For example, no day and today's date are the same |
| **wrong action** | It would change an order wrongly. The target is 0 |
| missed | The customer or the chef asked for something, and it would not be done. The guard may have blocked it |
| no usable answer | The run raised an error |
| false alarm | Nothing was asked for, but it reads a request. No order would change: it is a note, or a command with no number |
| wrong reason | It rightly changes nothing, but for the wrong reason |

To add a case, copy one in the YAML file and change it. Use invented words only, because the file is in git. `also_right` lists other answers that are just as good. The tests fail if the prompt quotes a case, because the score would then show memory, not understanding.

The wording of a note is not graded. Why we check this way is in [Evals for the order assistant](../../docs/architecture/agent-evals.md).

### Review the orders staff corrected

Once a week, look at the orders that staff changed after the Assistant wrote them. Use your staff account for the board:

```bash
export SUPABASE_URL=...        # the Supabase project
export SUPABASE_ANON_KEY=...   # its public anon key, as in the web app
uv run python -m evals.review                      # the last 7 days
uv run python -m evals.review --since 2026-12-23   # from a day on
```

It asks for your email and password, then shows each order with the customer's message. `->` marks what staff changed:

```text
1. Mai, order for 2026-12-23
      2026-12-22 09:00  zalo   add 5, total 5  "mai cho chị 2 phần"
   -> 2026-12-22 10:00  staff  set 2, total 2
```

A correction is not always a mistake: the customer may have changed the order in person. When the Assistant was wrong:

1. Write a message with the same difficulty in invented words. Never copy the customer's words or name: the case files are public.
2. Add it to `zalo-messages.yaml` or `voice-commands.yaml` with the right answer.
3. [Accept a result](#accept-a-result) for that set, in the same pull request.

The list is shown in a terminal only, and nothing is saved. It holds customers' messages, so don't copy it into a chat or a ticket. A misreading that nobody corrected is not on it.

### Accept a result

The last accepted answers are in [evals/accepted](evals/accepted), one file for each set. A change to the prompt, a tool, the guard, a case's input, the model or the version of Pydantic AI needs a new accepted result in the same pull request:

```bash
uv run python -m evals --accept        # asks the model, then saves the answers
uv run python -m evals.check origin/main   # what CI checks; asks no model
```

| Change in a case | What happens |
|---|---|
| **new wrong action** | The run fails and saves nothing for that set. CI fails too |
| broken | It was right and no longer is. It is listed, and a person accepts it by merging |
| changed | It was not right before and is not now, in another way |
| fixed | It is right now |

CI also fails when the accepted result is of another prompt, tool, guard, model or set of cases, and shows the comparison with `main` in the job's summary.

To change a right answer or a grader, no new run is needed: both results are graded again with today's rules. A case with new words counts as a new case, so nothing is compared.

### Run it from GitHub

The [Evals workflow](../../.github/workflows/evals.yml) runs the same check and keeps the report in GitHub. The model still answers on your computer: the job runs in a container there, and asks Ollama outside it. You need Docker Desktop, Ollama with the model pulled, and [gh](https://cli.github.com) signed in as the repo's owner.

1. Start a runner: `./scripts/eval-runner.sh`. Wait for `Listening for Jobs`.
2. Start the workflow: `gh workflow run evals.yml --ref <branch>`, or **Actions → Evals → Run workflow** on GitHub.

The runner takes one job and then removes itself, so start it again for each run. The report is in the job's log, which anyone can read because the repo is public. A new wrong action fails the job. A run from GitHub saves no accepted result; do that on your computer.

A job can reach the internet and the services on your computer, but not your files. So read an outside pull request, its `.github/` folder first, before you approve its workflows ([R-13](../../docs/architecture/risks.md)).

## Checks

```bash
uv run ruff check .
uv run mypy
uv run pytest
```
