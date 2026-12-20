# ADR-0020: One name per idea, and one job per module, in the Assistant's code

- Status: Accepted; amended by [ADR-0034](0034-an-intent-asks-the-model-through-a-neutral-contract.md) (`ModelQuery` is removed)
- Date: 2026-12-14; accepted 2026-12-15

For whoever changes or reviews the Assistant's code (`apps/assistant`), person or agent. It says what to rename, split and move after [ADR-0019](0019-order-assistant-reads-an-internal-message-queue.md), in what order, and how to show that nothing users see has changed. It changes no requirement: every slice is a refactor inside the [order-intake](../../specs/order-intake/2.design.md) bounded context.

## Context and problem statement

ADR-0019 put both channels behind one Order Assistant. The run order is now easy to follow, but a new reader still slows down in three places:

1. **One word, two ideas.** The worst cases:
   - "Intent" is both the per-channel `OrderIntent` (`order_assistant/intent.py`) and the model adapter's request record `Intent` (`shared/model_adapter/intent.py`). There are four files named `intent.py`.
   - `ZALO` and `VOICE` are channel names in `main.py` and model requests in the two `prompt.py` files.
   - "Failure" means three things. `order_assistant/intent.py` `Failure` is a try worth retrying. `shared/model_adapter/failures.py` `Failure` is the union of the three model errors. `voice/model.py` `Failed` is a command the voice intent refuses.
   - `voice/model.py` reads as "the language model", but it holds the voice intent's data types.
   - `zalo/checks.py` and `zalo/validate.py` sound the same, and `checks.py` calls `validate.py`.
2. **`main.py` does four jobs.** It holds configuration (`env_bool`, `PipelineConfig`, `Config`), log redaction (`RedactSecrets`, `setup_logging`), the app's lifecycle (`App`, `warn_voice_held`) and the wiring (`build`, `main`). Its docstring describes only the wiring. In `build`, `voice_intent`, `voice_channel` and `voice` are each tested for `None` in a separate place.
3. **Steps pass data by changing the case.** `zalo/guards.py` `guard()` sets `case.created` and `case.day`. Later steps must then `assert case.created is not None` (`PreorderIntent.ask`, `zalo/resolve.py`).

There are also smaller problems inside single files, and two gaps in finding things: the README has no code map, and the test folders `tests/order_extractor/` and `tests/voice_commands/` match no package.

## Decision drivers

- **One name for one idea** (plain language, [WRITING-RULES §9.3](../../WRITING-RULES.md#93-understandable-readers-can-easily-understand-what-they-find)), in code as in docs.
- **Single responsibility**: one job per module, with dependencies in one direction (AGENTS.md P3.3).
- **No behaviour change**: users, the owner, the logs, the stored data and the other systems see nothing new. Each slice proves it with the tests that already exist.
- **Small, complete slices**: each slice is one PR that leaves the app working, with its docs updated in the same PR (AGENTS.md P2, WRITING-RULES §6).
- **No new layers**: a reader still goes top to bottom through the worker, an intent and the queue.

## Considered options

1. **Leave the code as it is.** Nothing to review, but every new reader learns the same three traps.
2. **Targeted renames and splits, plus a few local cleanups** (chosen).
3. **A deeper restructure**: split the `OrderIntent` protocol into smaller protocols, put a repository layer over the SQLite queue, or split the worker into more classes. Each adds a layer to walk through and fixes no problem a reader has today.

## Decision outcome

Chosen option 2. The changes are grouped as the problems above are. [Order of migration](#order-of-migration) gives the PRs.

### 1. Names

Rule: inside the Assistant, **"intent"** means only an `OrderIntent` (one per channel), and **"failure"** means only a try worth retrying.

| Now | Where | Becomes | Why |
|---|---|---|---|
| `Intent` | `shared/model_adapter/intent.py` | `ModelQuery`, in `shared/model_adapter/query.py` | One request to the model, not a channel's intent. `AnswerModel.ask(query: ModelQuery[A], …)` |
| `ZALO = Intent("zalo", PreorderAnswer)` | `order_assistant/preorder/prompt.py` | `PREORDER_QUERY = ModelQuery("zalo", PreorderAnswer)` | Not the channel name |
| `VOICE = Intent("voice", VoiceAnswer)` | `order_assistant/voice/prompt.py` | `VOICE_QUERY = ModelQuery("voice", VoiceAnswer)` | Same |
| `CHANNEL as ZALO`, `CHANNEL as VOICE` | `main.py` imports | `CHANNEL as ZALO_CHANNEL`, `CHANNEL as VOICE_CHANNEL` | Each bare name had two meanings |
| `Failure` (dataclass) | `order_assistant/intent.py` | `RetryableFailure` | What the worker retries |
| `Failed` | `order_assistant/voice/model.py` | `VoiceRejection` | A command the voice intent refuses. It is not retried |
| `Failure = ModelUnavailable \| ModelTimeout \| ModelInvalid` | `shared/model_adapter/failures.py` | `class ModelError(Exception)` in `errors.py`, base of the three | One name for "the model call failed". The worker catches `ModelError` instead of the tuple |
| `to_failure`, `failures.py` | `shared/model_adapter/` | `to_model_error`, `error_map.py` | No "failure" left in the adapter |
| `voice/model.py` | `order_assistant/voice/` | `voice/types.py` | Holds `Parsed` and `VoiceRejection`, not a model |
| `validate.py` (`validate`, `parse_qty`, `parse_stated_qty`, `parse_model_date`, `Valid`, `Rejected`) | `order_assistant/preorder/` | Merged into `zalo/checks.py` | One file for the checks after the model answers. `guards.py` stays the checks before it |
| `Answer` (the parsed answer) | `order_assistant/preorder/prompt.py` | `ParsedAnswer` | Not found in the review, but the same problem: it sits next to `PreorderAnswer`, the model's answer type |

The query's `name` stays `"zalo"` and `"voice"`, so span names and log fields do not change.

### 2. The entry point in four modules

| Module | Holds | Imports from the app |
|---|---|---|
| `config.py` | `env_bool`, `PipelineConfig`, `Config` | Each part's own config class |
| `logs.py` | `REDACTED`, `RedactSecrets`, `setup_logging` | Nothing |
| `app.py` | `App`, `warn_voice_held` | The queue port, the Order Assistant, the channels' public classes |
| `main.py` | `build`, `log_startup`, `status_printer`, `main` | `config`, `logs`, `app` and the concrete parts |

Dependencies go one way. In the diagram, the dark blue box is the module the others come out of, light blue boxes are the new modules, and the white box is the rest of the app. No arrow points back to `main.py`.

```mermaid
flowchart LR
  subgraph entry ["Entry point<br/><small>assistant/</small>"]
    main["Wiring and start<br/><small>main.py</small>"]
    app["Run and stop<br/><small>app.py</small>"]
    config["Settings from .env<br/><small>config.py</small>"]
    logs["Logging and redaction<br/><small>logs.py</small>"]
  end
  parts["Queue, channels, intents,<br/>Order Assistant, publisher<br/><small>intake_queue/, channels/,<br/>order_assistant/, …</small>"]

  main --> app
  main --> config
  main --> logs
  main -->|builds| parts
  app -->|runs| parts
  config -->|each part's settings| parts

  classDef here fill:#e3f0ff,stroke:#2f6fcf,color:#0b2a5c
  classDef key fill:#2f6fcf,stroke:#163d7a,stroke-width:3px,color:#ffffff
  classDef neighbour fill:#ffffff,stroke:#2f6fcf,color:#0b2a5c
  classDef hereGroup fill:none,stroke:#2f6fcf
  class main key
  class app,config,logs here
  class parts neighbour
  class entry hereGroup
```

- The `assistant` command stays `assistant.main:main`.
- `main.py` keeps no re-exports. Only tests import the moved names, so they import from the new modules.
- **Voice wiring in one place.** `build` asks one helper for the voice parts. With voice off, the helper returns an empty set of parts. `build` then tests nothing about voice itself:

  ```python
  voice = VoiceWiring.on(config, queue, on_status) if config.voice.enabled else VoiceWiring.off()
  assistant = OrderAssistant(queue, [zalo, *voice.intents], publisher, retry=retry, skip=voice.skip)
  runner = Runner(assistant, statuses=[status, *voice.statuses], on_reader=status.reader)
  poller = voice.poller(runner.wake, retry, config.voice.poll_seconds)  # None when off
  ```

  The voice channel still subscribes to the queue before `App.run` calls `recover()`, as today.

### 3. The case is built once

`PreorderIntent.open()` builds `PreorderCase` with `created`, the day the message was written in Vietnam. `created` becomes a `date`, never `None`, and both `assert case.created is not None` go.

- The check that `sent_at` is valid (aware, not before 2020) stays in `guard()`, in the same order after `admit()`. An invalid date still settles as `failed` with reason `extractor: invalid created date`. An own message with an invalid date is still `skipped`. `open()` does not raise for it, because a `ValueError` from `open()` would settle as `invalid event` instead.
- `day` is still set by `guard()`. It is now the only field a step sets, and the `PreorderCase` docstring says so.

### 4. Local cleanups

| What | Change | Guard |
|---|---|---|
| `language/day_words.py` `scan` (cyclomatic complexity 16) | Pairs of words with a fixed meaning go in a table: `hôm/bữa qua/kia`, `tuần trước`, `hôm nay`, `ngày mai`, `ngày kia/mốt`, `chủ nhật`. Single words with a fixed meaning go in a second table: `t2`…`cn`, `nay`. Branches remain only for words whose meaning comes from the next word (`ngày N`, `thứ N`) or from context (`mai`, `mốt`/`mot`, `kia`). The first match wins, in today's order | `test_day_words.py` unchanged; complexity at most 10 |
| `parse_qty`, `parse_stated_qty` | Both repeat the same type coercion. Extract `_as_int(raw) -> int \| None`: `bool` is refused, a whole `float` and a digit string become `int` | `test_extractor.py` unchanged |
| `Outcome.status` | Becomes `OutcomeStatus(StrEnum)` in `intake_queue/port.py`, next to `State`, which is a `StrEnum` already. Values: `done`, `skipped`, `not_an_order`, `not_applied`, `failed`, `retry_cap`. `DEAD_LETTER = OutcomeStatus.RETRY_CAP`. The SQLite read path wraps the stored text in `OutcomeStatus(…)`, so an unknown value fails loudly. `outcomes.py` keeps its constructors (`done()`, `failed()`, …) | Same text in `intake.db`, same schema version; one new contract test reads every status back from a SQLite file |
| `Order(...)` in `zalo/resolve.py` and `voice/resolve.py` | Keyword arguments (`key=`, `who=`, `qty=`, `date=`, `message=`, `placed_at=`) | mypy |
| `send_failed` in both intents | The state for a refused send (401 or 403 → `PUBLISHER_UNAUTHORIZED`, else `PUBLISHER_UNAVAILABLE`) becomes `PipelineState.for_publisher(status)` in `events.py`. `channels/voice/poller.py` uses it too, instead of its own string literals. Each intent keeps its own reason text | Existing status tests |
| `_forms` in `day_words.py` and `voice/checks.py` | One public `forms()`, next to `plain()`, in a new `language/words.py`. Both callers import it | Both test suites unchanged |

A fitness function keeps `scan` small: ruff's `C901` rule is turned on with `max-complexity = 12`. That is the next highest function today, `to_failure` at 12, a flat mapping that this ADR leaves as it is.

### 5. Finding your way

**Code map.** README §8 "Layout" becomes a short code map in run order, with a link to the [Components](../../specs/order-intake/2.design.md#components) diagram:

1. `zalo_reader/` reads the group chat in Zalo Web. `channels/voice/` claims spoken commands from the Voice Command API.
2. `channels/zalo/` and `channels/voice/` put each input in `intake_queue/` as a CloudEvent.
3. `order_assistant/worker.py` takes one event at a time and picks its intent from the event's source.
4. `order_assistant/preorder/` or `order_assistant/voice/` runs guard, ask (through `shared/model_adapter/`), check and resolve.
5. `order_publisher/` sends the one order line to the Order API.
6. The worker settles the event. The channel closes it, and for voice, sends the answer back.

`main.py` builds all of these. `config.py`, `logs.py` and `app.py` hold its settings, log setup and run loop.

**Tests mirror the source.** A test of one package lives under that package's path in `tests/`. A test that runs several packages together (restart, `main`, end to end) stays at the top level.

| Now | Becomes |
|---|---|
| `tests/order_extractor/test_extractor.py` | `tests/order_assistant/preorder/test_intent.py` |
| `tests/order_extractor/zalo_reading.py` | `tests/order_assistant/preorder/reading.py` |
| `tests/order_extractor/test_accuracy_llm.py` | `tests/order_assistant/preorder/test_accuracy_llm.py` |
| `tests/order_extractor/test_day_words.py` | `tests/order_assistant/language/test_day_words.py` |
| `tests/voice_commands/test_understanding.py` | `tests/order_assistant/voice/test_checks.py` |
| `tests/voice_commands/test_voice_llm.py`, `test_voice_accuracy_llm.py` | `tests/order_assistant/voice/` |
| `tests/test_order_assistant.py` | `tests/order_assistant/test_worker_preorder.py` |
| `tests/voice_commands/test_worker.py` | `tests/order_assistant/test_worker_voice.py` |
| `tests/voice_commands/test_voice_lane.py` | `tests/order_assistant/test_voice_deadline.py` |
| `tests/voice_commands/rig.py` | `tests/order_assistant/voice_rig.py` |
| `tests/test_intents.py` | `tests/order_assistant/test_intents.py` |
| `tests/voice_commands/test_voice_restart.py` | `tests/test_voice_restart.py` |
| `tests/voice_commands/make_fixtures.py` | `tests/fixtures/make_voice_commands.py` |
| `tests/test_main.py` | Split along §2: `tests/test_config.py`, `tests/test_logs.py`, `tests/test_main.py` (`build`) |

`tests/order_extractor/` and `tests/voice_commands/` are then removed.

### What stays as it is

- **The `OrderIntent` protocol.** It is long, but each method is one step, in run order.
- **The single `OrderAssistant` worker.** One file reads top to bottom, from take to settle.
- **The SQLite queue's explicit SQL** (`intake_queue/sqlite.py`). Each rule is visible where it runs.
- **`to_failure`'s branches**, apart from the rename. It is a flat mapping, documented as a table in its docstring.

### What must not change

Every slice keeps all of these. The tests that exist today check them:

- Log event names and their fields, the status line and its words.
- Outcome statuses and reasons in `intake.db`, the audit view and the schema version.
- Environment variables and their defaults, `.env.example`, `start.sh`, the `assistant` command.
- Prompts, answer types, the query names in spans, and the requests sent to the model, the Order API and the Voice Command API.
- Both intents' `version` (ADR-0019 rule 10). It stays 1 because no guard, prompt, answer type, check or resolver changes what it decides. The accuracy runs in slice 5 prove this.

**Review rule:** in a slice's PR, a changed test may change only imports, names and file paths. It may not change an assertion. New tests are named in the slice.

### Order of migration

One PR per slice, in this order, so that later slices edit files where they will stay. Every slice passes `uv run ruff check . && uv run mypy && uv run pytest` and updates its docs in the same PR. When this ADR is accepted, the slices become rows 6–10 of [order-intake 3.tasks.md](../../specs/order-intake/3.tasks.md).

| # | Slice | Checks besides the usual three | Docs in the same PR |
|---|---|---|---|
| 1 | Finding your way: move the tests as §5 says; write the README code map | `pytest --collect-only -q` counts the same number of tests before and after | README §8; the test paths in the Testing tables of order-intake, preorder and voice-commands `2.design.md`, and in the quality requirements that cite them ([maintainability](../quality/maintainability.md), [reliability](../quality/reliability.md), [security](../quality/security.md)) |
| 2 | Names: every row of §1 | None: renames only | order-intake `2.design.md` (Components table, Model runtime section and its diagram labels); preorder `2.design.md` Components (`validate.py`) |
| 3 | Entry point: `config.py`, `logs.py`, `app.py`, `main.py`; `VoiceWiring` | The dependency test in `test_intents.py` also checks that no module imports `main`, and that `logs.py` imports nothing from the app. `build` is tested with voice on and off. `./start.sh` starts with `VOICE_COMMANDS=0` and `=1` | order-intake `2.design.md` Components table ("Wiring" row split in four; `recover()`, `import_closed` and the voice-off note now name `app.py` or `main.py` as the code does); the test paths for `test_main.py` in preorder and voice-commands `2.design.md`, and in [Q-SEC-4](../quality/security.md) (redaction moves to `test_logs.py`) |
| 4 | The case is built once: `created` in `open()` | New: *Given an own message whose `sent_at` is naive, when it is handled, then it is `skipped` with "own message"*. The existing invalid-date test still gets `extractor: invalid created date` | None: order-intake `2.design.md` Intents already puts the created-time check in the guards, and it stays there |
| 5 | Local cleanups: every row of §4; ruff `C901` at 12 | New: the `OutcomeStatus` read-back contract test, on both queues. Both accuracy runs match the last reports on the local route with `qwen2.5:7b-instruct`: `scripts/extractor_accuracy.py` (107/109, the same two misses) and `-m llm` (0 wrong actions, 79/81, 50/52) | order-intake `2.design.md` Outcomes ("status" as `OutcomeStatus`); `docs/architecture/quality/maintainability.md` names the complexity gate as the fitness function of Q-MNT-3 |

Slice 5 may ship as two PRs if it grows: 5a holds the understanding code (`scan`, `_as_int`, `forms`) and needs the accuracy runs; 5b holds the rest.

### Consequences

- Good: each idea has one name; a reader finds the Zalo case's dates where the case is made; `main.py` is the wiring its docstring describes; tests are found by the source path.
- Good: the complexity gate stops `scan`-sized functions from coming back.
- Bad: five PRs of churn with no user value. Open branches touching `order_assistant/` or `main.py` will need a rebase. Slices 1 and 2 are mostly moves, so `git log --follow` and `git blame -C` still trace history.
- Bad: ADR-0019 and the design docs used "intent record" for the model adapter's `Intent`. ADR-0019 stays as written (ADRs are immutable). The living docs change in slice 2.

## Open questions

- Should `PreorderCase.day` also stop being set by a step? That would need `guard()` to return the day, which changes the `OrderIntent` protocol for both intents. Left out until a third intent needs the same.

## More information

- The review notes this ADR answers (2026-12-14): names, the `main.py` split, mutated case data, local cleanups, finding your way, and what to leave alone.
- Complexity measured with `ruff check --select C901` and `max-complexity = 10` on `main` at `c5a8a1b`: `scan` 16, `to_failure` 12, no other function above 10.
