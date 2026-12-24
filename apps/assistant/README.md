# Zalo Order Assistant

> **Retired ([ADR-0040](../../docs/architecture/decisions/0040-the-shop-runs-assistant-v2-before-its-resilience-step.md)).** The shop runs [assistant v2](../assistant-v2/README.md) instead. Do not start this app: both take events from the same inboxes. Its code stays here until a later change deletes it; this manual describes it as it was.

Takes the pre-order messages ("mai cho chị 2 phần") that the Zalo reader put in the queue, and saves each one as an order in the Bếp Phương Bắc Supabase app: customer name, number of portions, delivery date and the original message. Staff then see the orders per day in the app, as they do today.

- The Zalo group is read by a separate app, the [Zalo reader](../zalo-reader/README.md), which runs on the same computer. This app and the reader talk only through the queue in Supabase, so either can be stopped and started without the other. Start this app first or second; the order does not matter.
- Messages are understood by a Qwen model that runs **on this computer** (Ollama) unless you choose a hosted model (`LLM_PROVIDER=cloudflare`, section 4). With the default, chat content only goes to your own Supabase project; with a hosted model, message text also goes to Cloudflare, and you tell your customers first.
- The delivery date is worked out in code from day words ("mai", "thứ sáu", "28/11", ...) relative to the day the message was written, not from the model.

Requirements and design: [Zalo intake](../../docs/specs/preorder/1.requirements.md) and [voice commands](../../docs/specs/voice-commands/1.requirements.md). This app is part of the Bếp Phương Bắc monorepo ([root README](../../README.md)).

## 1. Setup (once)

You need a Mac or Linux machine that stays on while the shop takes orders.

1. **Python tools**: install [uv](https://docs.astral.sh/uv/) (`brew install uv`).
2. **The Zalo reader**: set it up from [its manual](../zalo-reader/README.md). It has its own `.env`, its own API key and its own `data/`.
3. **Local model** (skip if you will use the hosted model, `LLM_PROVIDER=cloudflare`): install [Ollama](https://ollama.com), then:
   ```bash
   ollama pull qwen2.5:7b-instruct
   ```
4. **Project**:
   ```bash
   cd apps/assistant
   uv sync
   cp .env.example .env
   ```
5. **Edit `.env`** and set at least:
   - `SUPABASE_URL`: the Supabase project URL of the Bếp Phương Bắc app.
   - `SUPABASE_API_KEY`: an API key for its `orders` function (see the [root README](../../README.md#go-live-with-supabase)). Never commit `.env` or share this key.

## 2. Start and stop

```bash
./start.sh
```

`start.sh` checks that `.env` is ready, and that Ollama answers if any use of the model (Zalo messages, or voice when on) is routed to it, then runs `uv run assistant`.

Stop with **Ctrl+C**. The message being processed is finished first, which usually takes a few seconds and at most about a minute. To stop at once, press Ctrl+C again: that message is then picked up at the next start, as soon as its lease ends (two minutes). Nothing is lost: every message read waits in the queue in Supabase until it is handled. If the computer crashes or loses power instead, the message in flight counts as one try (`MAX_ATTEMPTS`); a message that crashes the assistant on every start is given up after the last try, so it cannot block the others. If the network is down, the tool waits and tries again; a message the reader could not publish is read again when the reader starts again (see its manual).

### What the start shows

The first lines of the log say what the assistant runs with, and whether each system it needs answers (each line starts with the time):

```
INFO assistant wired queue=SupabaseEventQueue publisher=SupabaseOrderPublisher supabase_url=https://….supabase.co max_attempts=5 retry_max_backoff=60s
INFO assistant wired intent=voice provider=ollama model=qwen2.5:7b-instruct
INFO assistant wired intent=zalo provider=ollama model=qwen2.5:7b-instruct include_own=False max_days_ahead=31
INFO assistant dependency name=event_queue status=ok
INFO assistant dependency name=order_api status=ok
INFO assistant dependency name=model:ollama/qwen2.5:7b-instruct status=ok
```

A system that does not answer shows as an `ERROR` with `status=failed`. The assistant goes on all the same, and messages wait until it is fixed. One case ends it: when the event queue answers 401, 403 or 404, it cannot take messages at all, so it stops with an error right after.

| Line | What to do |
|---|---|
| `event_queue … HTTP 401` or `UnicodeEncodeError` | Wrong or revoked `SUPABASE_API_KEY`: see `PUBLISHER_UNAUTHORIZED` in [section 5](#pipeline-states). `UnicodeEncodeError` means that the key was pasted with a character it cannot have, such as a curly quote. The assistant then also stops with an error. |
| `event_queue` or `order_api … HTTP 404` | The function is not deployed, or `SUPABASE_URL` is wrong. |
| `event_queue` or `order_api`, anything else | Check the internet connection and the Supabase status page. |
| `model:ollama/… model missing` | `ollama pull` that model. |
| `model:ollama/… ConnectionError` | Start Ollama. |
| `model:cloudflare/… HTTP 401`, `403` or `UnicodeEncodeError` | Check `CLOUDFLARE_ACCOUNT_ID`, and that `CLOUDFLARE_API_TOKEN` may read and run Workers AI. `UnicodeEncodeError` means that the token was pasted with a character it cannot have, such as a curly quote. |

After the start, a problem shows as one `pipeline_state` error when a message or command meets it, with how to fix it, and again when it is over ([section 5](#pipeline-states)).

### Is it alive, is it ready?

While the assistant runs, you or a monitoring program can ask it, on the same computer:

```bash
curl -i http://127.0.0.1:8081/livez
curl -i http://127.0.0.1:8081/readyz
```

| Question | `200` | `503` | No answer |
|---|---|---|---|
| `/livez`: is it alive? | It is working, or waiting for messages. | It hangs. Restart it. | It is not running. |
| `/readyz`: is it ready? | It takes messages, and Supabase and the models answer. | The answer names what fails. Fix that with the table above; a restart does not help, except after a change in `.env`. | It is not running. |

Give a monitor a timeout of 15 seconds for `/readyz`, and let only `/livez` trigger a restart. If the start says `HEALTH_PORT 8081: Address already in use`, another assistant is already running, or another program uses the port on `127.0.0.1`: then set another `HEALTH_PORT` in `.env`. On a Mac, the start does not notice a program that uses the port on all addresses, as many development servers do. The assistant then answers on `127.0.0.1` in its place, so set another port here too.

### The Zalo reader is separate

The log says nothing about the Zalo reader. If no new messages arrive, check the reader's own log: [its manual](../zalo-reader/README.md) explains its states.

## 3. What it does with each message

| Message | Result |
|---|---|
| A pre-order ("mai lấy 2 phần", "đặt cơm", "thứ 6 cho e 1 suất") | Added to the customer's order for that day. No number means 1 portion. No day means the day the message was written. A second pre-order for the same day adds to the same order. |
| More portions ("thêm 1 suất") | Added to the order. |
| Fewer portions ("bớt 1 phần", "giảm 2 suất", "hủy 1 phần") | Taken off the order (never below 0). The number must be written: "bớt đi nhé" is ignored and noted. |
| A new total ("sửa lại 3 phần", "đổi thành 2 phần", "vẫn 2 phần nhé", "chốt 2 phần", "À nhầm 4s") | The order becomes that total. |
| A cancellation ("hủy đơn", "mai không lấy nữa") | The order goes to 0 and shows as cancelled. |
| Words about the meal that change no portions ("nhớ để ít cơm nhé", "cho ít cay") | Saved as a note on the customer's order for that day. With no open order that day it is not saved: noted as `not_applied`. |
| A change when the customer has no open order that day (nothing ordered, or already delivered) | Nothing changes. Noted in the log as `not_applied`, and a WARNING `order_not_applied` is logged. |
| The same message read again (restart, backfill) | Nothing new: the queue keeps no keys, so the message is handled again, and the backend's key makes its line a replay. |
| Chat, questions, thanks, "đã nhận 2 phần" | Ignored, and noted in the log. |
| A past day ("hôm qua", "hôm kia", "tuần trước") | Ignored, noted. |
| Two different days in one message ("mai 2 phần, kia 1 phần") | Ignored, noted. Ask the customer to send one message per order. |
| An invalid date ("31/11") or one more than `MAX_DAYS_AHEAD` days ahead | Ignored, noted. |
| Your own account's messages (`INCLUDE_OWN_MESSAGES=false`) | Ignored, noted. Type orders for customers in the Supabase app instead. |
| Your own account's messages (`INCLUDE_OWN_MESSAGES=true`) | Only new or extra portions are saved, under your account's name. A change (fewer, a new total, a cancel, a note) is not saved: noted as `not_applied` with `no_sender_id`. |
| Images, stickers, files | Skipped. |

A change with no day word ("bớt 1 phần") applies to the day the message was written. A customer who ordered "mai 2 phần" and writes "bớt 1 phần" the same evening should say "mai bớt 1 phần"; otherwise the change is `not_applied` until the backend learns to find the next open order ([order-ledger](../../docs/specs/order-ledger/1.requirements.md) 9.1, planned).

The model can still be wrong on unusual wording. On the test set of 105 messages it was right every time, including every change message ([reports/extractor-accuracy-v2.md](reports/extractor-accuracy-v2.md)). If a customer says an order is missing, check the log (section 6).

## 4. Configuration

All settings go in `.env` (see [.env.example](.env.example)).

| Variable | Default | Meaning |
|---|---|---|
| `SUPABASE_URL`, `SUPABASE_API_KEY` | required | Orders API. The key is never logged. |
| `LLM_PROVIDER` | `ollama` | Where Zalo messages are understood: `ollama` (this computer) or `cloudflare` (hosted). Anything else, or a hosted choice without its account or token, stops the start and names the setting. |
| `OLLAMA_URL`, `OLLAMA_MODEL` | `http://localhost:11434`, `qwen2.5:7b-instruct` | Local model. |
| `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_MODEL` | empty, empty, see [LLM routing](../../docs/architecture/llm-routing.md#2-providers) | Hosted model, read only when `LLM_PROVIDER=cloudflare` or `VOICE_LLM_PROVIDER=cloudflare` (shared by both uses). The token is secret and never logged. |
| `LLM_TIMEOUT_SECONDS` | `20` | Per message. |
| `VOICE_LLM_PROVIDER` | `ollama` | Where the chef's spoken commands are understood, separately from `LLM_PROVIDER`: `ollama` (this computer, whatever `LLM_PROVIDER` is) or `cloudflare` (hosted; sends the transcript to Cloudflare, so tell your customers first). A wrong value, or a hosted choice without the Cloudflare account or token, stops the start and names the setting. |
| `VOICE_OLLAMA_MODEL`, `VOICE_CLOUDFLARE_MODEL`, `VOICE_LLM_TIMEOUT_SECONDS` | `OLLAMA_MODEL`, `CLOUDFLARE_MODEL`, `15` | Voice's own model and per-command timeout. The Cloudflare account and token are shared with Zalo. |
| `MAX_ATTEMPTS` | `5` | Tries for a message that keeps timing out, before it is given up and noted. |
| `RETRY_MAX_BACKOFF_SECONDS` | `60` | Longest wait between retries. |
| `MAX_DAYS_AHEAD` | `31` | Furthest order date accepted. |
| `INCLUDE_OWN_MESSAGES` | `false` | Process messages from the logged-in (shop) account. |
| `HEALTH_PORT` | `8081` | Port of the [health check](#is-it-alive-is-it-ready), on this computer only. |
| `LOG_LEVEL` | `INFO` | `DEBUG` for more detail. |

Rarely changed: `PUBLISH_TIMEOUT_SECONDS`. The reader's settings (`BACKFILL_TIME`, the browser) are in [its manual](../zalo-reader/README.md).

## 5. Runbook

Problems show in the log. **Nothing is lost while a problem lasts**: messages wait and are processed when it is fixed. Message text and the API key are never written to the log.

### Pipeline states

The log names the state in `pipeline_state channel=… state=…`: `zalo` for Zalo messages, `voice` for spoken commands.

| State | Meaning | What to do |
|---|---|---|
| `OK` | Orders are being saved. | Nothing. |
| `PUBLISHER_UNAUTHORIZED` | Supabase rejected the API key (401/403). | Create a new key in the Supabase app, put it in `.env` as `SUPABASE_API_KEY`, then restart (Ctrl+C, `./start.sh`). Waiting messages are then saved, with no duplicates. |
| `PUBLISHER_UNAVAILABLE` | Supabase cannot be reached, or is overloaded (timeouts, 429, 5xx). | Check the internet connection and the Supabase status page. It retries by itself. |
| `EXTRACTOR_UNAVAILABLE` (local, `LLM_PROVIDER=ollama`) | Ollama is not running, or the model is not installed. | Start Ollama (`ollama serve` or the Ollama app). If the log says `model missing`, run `ollama pull qwen2.5:7b-instruct`. |
| `EXTRACTOR_UNAVAILABLE` (hosted, `LLM_PROVIDER=cloudflare`) | Cloudflare cannot be reached, refused the token (401/403), is out of quota or rate limiting (429), or is down (502/503/504); a model name Cloudflare does not know shows as `model missing`. | Check the internet connection and the Cloudflare status page; check `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_MODEL` in `.env`, then restart. Waiting messages are then processed. |

While a pipeline problem lasts, the queue waits on the oldest message, so orders keep their order.

## 6. Finding a message that made no order

**The log is the only record.** When a message is handled, its text is erased from the queue. Each message leaves one `event_settled` line in the log, with its key, status and reason. The log goes to the terminal and is lost when the window closes, so keep it in a file. Start the assistant like this, from `apps/assistant`:

```bash
mkdir -p data && ./start.sh 2> >(tee -ia data/assistant.log >&2)
```

The file grows with no limit, so delete old ones yourself. It holds no message text. Keep `LOG_LEVEL` at `INFO`: above it, `event_settled` and `message_skipped` are not written.

List the last messages that made no order:

```bash
grep event_settled data/assistant.log | grep -v status=done | tail -30
```

Look at the file every day: **a `failed`, `retry_cap` or `skipped` message may be an order the kitchen never saw.** To find the message in Zalo, read the time in its key: the 13 digits after the `/` are the time it was written, in milliseconds. For `key=g1/1765593000000_42`:

```bash
date -r 1765593000   # the first 10 digits
```

Two things to know when you read it:

- `failed` with `publisher 409: idempotency_conflict` usually means the order **is** saved: the message was read a second time. Check the board before you add it.
- If the computer lost power at the moment a message ended, that message can have no line at all. If a customer says an order is missing and the log does not name it, read the chat in Zalo.

| Status | Meaning |
|---|---|
| `not_an_order` | Chat, a question, a receipt, a past day, several days, an invalid date, beyond the horizon, a change with no number (`bad quantity`), or a change the message does not say in words (`unclear change`) (see `reason`). |
| `not_applied` | A reduce, set, cancel or note with no open order for that customer and day (`no_open_order`): already delivered, never ordered, or the order is on another day. Or a change written by the shop's own account (`no_sender_id`). Check with the customer and fix it in the Supabase app. |
| `skipped` | From the shop's own account, or the sender's name could not be read. |
| `failed` | Supabase refused the order as invalid (`publisher 422`), the message key was already stored with other content (`publisher 409: idempotency_conflict`, after a crash and a different second answer; the first line stands), or the model answer was unusable. |
| `retry_cap` | The model timed out `MAX_ATTEMPTS` times on this message, or (reason `interrupted`) the assistant crashed or lost power while handling it on its last try. |

To add a missed order, create it in the Supabase app by hand.

## 7. Files of older versions

The assistant keeps no files of its own. Messages waiting to be handled are in Supabase. Older versions left `intake.db`, `acked.db` and `audit.db` in `data/`; they are no longer read or written. `intake.db` still holds the list of messages that made no order up to the update:

```bash
sqlite3 -header -column data/intake.db \
  "SELECT sent_at, status, reason, key FROM audit ORDER BY sent_at DESC LIMIT 30"
```

Delete the three files when you no longer need that list. They name every outcome, so do not copy them to a shared folder. If an older version kept the Zalo login here (`data/browser-profile`), it belongs to [the reader](../zalo-reader/README.md) now.

**When you update from a version that kept `intake.db`**, do this once:

1. Stop the old version with Ctrl+C.
2. Start the new version.
3. Delete the outcomes that still wait for the old version, in the Supabase SQL editor. Nothing reads them now, and they can hold customers' names: `delete from event_queue where queue = 'journal';` With several restaurants, wait until every one has updated.
4. Remove `JOURNAL_DB_PATH`, `QUEUE_DB_PATH`, `AUDIT_DB_PATH` and `STATE_DB_PATH` from `.env`. They do nothing now.

## 8. For developers

```bash
uv run pytest                 # unit tests (no network, no model)
uv run pytest -m llm          # fixture set against the local model
uv run pytest -m e2e          # end to end: replayed chat, real Qwen, a local Supabase stand-in
uv run ruff check . && uv run mypy
uv run python scripts/extractor_accuracy.py --label "my change"   # rewrite reports/extractor-accuracy.md (local model)
#   --provider cloudflare   measure the hosted model (needs the CLOUDFLARE_* settings; sends the fixtures to Cloudflare; writes reports/extractor-accuracy-cloudflare.md)
#   --mode native           compare JSON-schema answers with the prompted ones the assistant uses (also VOICE_ANSWER_MODE=native for the voice run)
```

Every model call runs through Pydantic AI, pinned to one version in `pyproject.toml` and `uv.lock` ([risk R-10](../../docs/architecture/risks.md)). Upgrade it at least once every three months, and only when both accuracy runs above (`-m llm` for voice, `scripts/extractor_accuracy.py` for Zalo) match the last reports on every provider in use. Its update check and banner are turned off in `shared/model_adapter/`.

**Upgrading from a version that sent a second request when no order was open:** upgrade with an empty intake queue. A reduce, set or cancel stored before the upgrade and not yet acked carries no `on_no_open_order`, so with no open order it ends `not_applied` and its text is erased.

`E2E_SUPABASE_URL=... E2E_SUPABASE_API_KEY=... uv run pytest -m e2e` runs the end-to-end test against a real Supabase **test** project. Never point it at production.

### Code map

One input's path through `src/assistant/`, in run order. The [Components](../../docs/specs/order-intake/2.design.md#components) diagram shows the same path.

1. The Zalo reader app (`apps/zalo-reader`) reads the group chat in Zalo Web and publishes each message to `inbox.zalo` in the queue in Supabase as a CloudEvent. The app enqueues each spoken command in `inbox.voice` (section 9). `contracts/` holds the shape of each event the intent reads; the Zalo events are defined by the JSON Schemas in `apps/zalo-reader/contracts/`.
2. `intake_queue/` is the client of that queue.
3. `order_assistant/worker.py` dequeues one event at a time and picks its intent from the inbox it came from.
4. The intent, `order_assistant/preorder/` or `order_assistant/voice/`, guards the text and says what to ask the model (`contracts/model.py`). The worker asks once, through `shared/model_adapter/`. The intent then checks the answer and resolves it to one order line.
5. `order_publisher/` sends that line to the Order API.
6. The worker acks the event and logs its outcome. For a spoken command it also publishes the outcome to the chef's own reply queue, where the board reads the answer.

`main.py` builds all of these, and `app.py` starts and stops them. `config.py` holds the settings and `logs.py` the log setup. Each input ends with one `event_settled` log line naming its channel, intent, status and `trace_id` (spoken commands used to log `voice_command`).

Tests mirror this layout: the tests of a package are under the same path in `tests/` (`tests/order_assistant/preorder/` tests `order_assistant/preorder/`). Tests that run several packages together stay at the top of `tests/`: restart (`test_restart.py`, `test_voice_restart.py`), wiring (`test_main.py`) and `e2e/`. So do the tests of the modules at the top of the package: `test_config.py` and `test_logs.py`.

### Checking the publisher against the real app (open check of T3)

`uv run python scripts/check_publisher.py` sends add 3, reduce 1, set 4 and cancel for a throw-away customer today, replays the first line, and sends a reduce with nothing open. It prints the total after each step (3, 2, 4, 0, then 200, then not applied). Delete the cancelled test order in the app afterwards.

## Chef voice commands

The chef can hold the talk button in the kitchen app and say what to change. This tool reads those commands and applies them. Design: [voice-commands](../../docs/specs/voice-commands/2.design.md).

**Voice is always on.** Deploy the app's migrations first (`send_voice_command` in this repo), then start the tool. It uses the same `SUPABASE_URL`, `SUPABASE_API_KEY` and local model as the Zalo reading. Voice uses the local model unless you set `VOICE_LLM_PROVIDER=cloudflare` (section 4), even if Zalo messages are hosted. Hosted voice accuracy and speed are not measured yet: the voice accuracy test (`-m llm`) is fixed to the local model and cannot take a provider until a later slice. `scripts/check_voice.py` (below) only proves that one real command goes through, and it changes a real order. Only then turn on the button in the app (`VITE_VOICE=1`).

| The chef says | What happens |
|---|---|
| "Lê Hương, 4 suất" | Her order becomes 4 (created if she has none) |
| "Lê Hương thêm 2" / "bớt 1" | 2 more / 1 fewer |
| "Lê Hương, huỷ đơn" | Cancelled (stays listed) |
| "Lê Hương, xoá đơn" | Removed from the list |

The day is the one on the chef's screen. The name should be the customer's Zalo name; if two customers match, nothing changes and the app asks for the full name.

**Check it works** (changes real orders, so use a test name):

```bash
SUPABASE_URL=... SUPABASE_ANON_KEY=... STAFF_EMAIL=... STAFF_PASSWORD=... \
  uv run python scripts/check_voice.py "Kiểm Tra, 2 suất"
# then remove it: ... "Kiểm Tra xoá đơn"
```

**Troubleshooting**

| Sign | Meaning |
|---|---|
| The app shows "Trợ lý chưa nhận" | This tool is not running |
| `pipeline_state channel=voice state=EXTRACTOR_UNAVAILABLE` in the log | Voice's model cannot be reached: with `VOICE_LLM_PROVIDER=ollama` (the default) Ollama is stopped or the model is missing; with `cloudflare`, see the hosted row above |
| `pipeline_state channel=voice state=PUBLISHER_UNAUTHORIZED` in the log | Wrong or revoked `SUPABASE_API_KEY` |
| `pipeline_state channel=voice state=PUBLISHER_UNAVAILABLE` in the log | Supabase unreachable, or the function is not deployed |

| The app shows "Chưa rõ đã ghi chưa — kiểm tra đơn" (`result_unknown`) | The command was sent to Supabase but no answer came back (Supabase slow or unreachable, or the assistant stopped at that moment). It may or may not have been saved: look at the customer's order on the board and say it again only if it did not change |
| The app shows "Không thực hiện được lệnh" after about two minutes | The model or Supabase stayed down for the whole command; nothing was sent. Say it again once the log shows `pipeline_state channel=voice state=OK` |

Each command waits in the queue in Supabase (`inbox.voice`) until the tool has handled it, so stopping with Ctrl+C or a crash loses none while the command is still within its time. The tool handles one command at a time, and a voice command goes before the next Zalo message; it may wait for the one Zalo message being handled. A command that cannot finish ends about 105 seconds after the chef sent it, and the app shows the answer from the chef's own reply queue. Commands that made no change are in the log with `channel=voice` (section 6); their text is not kept once the app has the answer.

**Updating:** update the tool on every shop before the migration that drops `voice_commands` runs: this version no longer reads that table, and a command left in it is lost (ADR-0026).

Logs show the command id, action and outcome, never what was said or who it was about.

