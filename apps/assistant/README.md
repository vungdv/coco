# Zalo Order Assistant

Reads the shop's Zalo group chat, picks out the pre-order messages ("mai cho chị 2 phần"), and saves each one as an order in the Bếp Phương Bắc Supabase app: customer name, number of portions, delivery date and the original message. Staff then see the orders per day in the app, as they do today.

- The chat is read through Zalo Web in a Chrome window, read-only. It never sends anything to Zalo.
- Messages are understood by a Qwen model that runs **on this computer** (Ollama) unless you choose a hosted model (`LLM_PROVIDER=cloudflare`, section 4). With the default, chat content only goes to your own Supabase project; with a hosted model, message text also goes to Cloudflare, and you tell your customers first.
- The delivery date is worked out in code from day words ("mai", "thứ sáu", "28/11", ...) relative to the day the message was written, not from the model.

Requirements and design: [Zalo intake](../../docs/specs/preorder/1.requirements.md) and [voice commands](../../docs/specs/voice-commands/1.requirements.md). This app is part of the Bếp Phương Bắc monorepo ([root README](../../README.md)).

## 1. Setup (once)

You need a Mac or Linux machine that stays on while the shop takes orders.

1. **Python tools**: install [uv](https://docs.astral.sh/uv/) (`brew install uv`).
2. **Browser automation**: install [`playwright-cli`](https://github.com/microsoft/playwright-cli) and check that `playwright-cli --help` works.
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
   - `ZALO_CHAT`: the exact title of the shop's **group** chat, for example `Bếp Phương Bắc - Đặt cơm`. Case and accents do not matter, but every word must be there.

## 2. Start and stop

```bash
./start.sh
```

`start.sh` checks that `.env` and `playwright-cli` are ready, and that Ollama answers if any use of the model (Zalo messages, or voice when on) is routed to it, then runs `uv run assistant`.

The first time, a Chrome window opens on Zalo Web. **Scan the QR code with the shop's phone.** The login is kept in `data/browser-profile`, so you only do this once. The assistant then opens the group chat itself and reads the last `BACKFILL_TIME` (default `01:00`, one hour). Leave the window open; you can minimise it.

Stop with **Ctrl+C**. Nothing is lost: every message read waits in `data/intake.db` until it is handled, and a message that was being processed is picked up again on the next start. If the computer crashes or loses power instead, the message in flight counts as one try (`MAX_ATTEMPTS`); a message that crashes the assistant on every start is given up after the last try, so it cannot block the others.

### The status line

Each time something changes, the console prints a line like:

```
[status] reader=READY pipeline=OK queued=0
```

- `reader` is what the Zalo side is doing (table below).
- `pipeline` is whether orders can be saved (table below).
- `queued` is the number of Zalo messages read but not yet handled, the one in progress included. It is read from `data/intake.db`, so after a restart it still counts what was waiting. Chef voice commands are not counted here; they have their own `voice=` state (Chef voice commands, below).

## 3. What it does with each message

| Message | Result |
|---|---|
| A pre-order ("mai lấy 2 phần", "đặt cơm", "thứ 6 cho e 1 suất") | Added to the customer's order for that day. No number means 1 portion. No day means the day the message was written. A second pre-order for the same day adds to the same order. |
| More portions ("thêm 1 suất") | Added to the order. |
| Fewer portions ("bớt 1 phần", "giảm 2 suất", "hủy 1 phần") | Taken off the order (never below 0). The number must be written: "bớt đi nhé" is ignored and noted. |
| A new total ("sửa lại 3 phần", "đổi thành 2 phần", "vẫn 2 phần nhé", "chốt 2 phần", "À nhầm 4s") | The order becomes that total. |
| A cancellation ("hủy đơn", "mai không lấy nữa") | The order goes to 0 and shows as cancelled. |
| Words about the meal that change no portions ("nhớ để ít cơm nhé", "cho ít cay") | Saved as a note on the customer's order for that day. With no open order that day it is not saved: noted as `not_applied`. |
| A change when the customer has no open order that day (nothing ordered, or already delivered) | Nothing changes. Noted in the audit log as `not_applied`, and a WARNING `order_not_applied` is logged. |
| The same message read again (restart, backfill) | Nothing new: `data/intake.db` already holds its message key, and the backend recognises the key too. |
| Chat, questions, thanks, "đã nhận 2 phần" | Ignored, and noted in the audit log. |
| A past day ("hôm qua", "hôm kia", "tuần trước") | Ignored, noted. |
| Two different days in one message ("mai 2 phần, kia 1 phần") | Ignored, noted. Ask the customer to send one message per order. |
| An invalid date ("31/11") or one more than `MAX_DAYS_AHEAD` days ahead | Ignored, noted. |
| Your own account's messages (`INCLUDE_OWN_MESSAGES=false`) | Ignored, noted. Type orders for customers in the Supabase app instead. |
| Your own account's messages (`INCLUDE_OWN_MESSAGES=true`) | Only new or extra portions are saved, under your account's name. A change (fewer, a new total, a cancel, a note) is not saved: noted as `not_applied` with `no_sender_id`. |
| Images, stickers, files | Skipped. |

A change with no day word ("bớt 1 phần") applies to the day the message was written. A customer who ordered "mai 2 phần" and writes "bớt 1 phần" the same evening should say "mai bớt 1 phần"; otherwise the change is `not_applied` until the backend learns to find the next open order ([order-ledger](../../docs/specs/order-ledger/1.requirements.md) 9.1, planned).

The model can still be wrong on unusual wording. On the test set of 105 messages it was right every time, including every change message ([reports/extractor-accuracy-v2.md](reports/extractor-accuracy-v2.md)). If a customer says an order is missing, check the audit log (section 6).

## 4. Configuration

All settings go in `.env` (see [.env.example](.env.example)).

| Variable | Default | Meaning |
|---|---|---|
| `SUPABASE_URL`, `SUPABASE_API_KEY` | required | Orders API. The key is never logged. |
| `ZALO_CHAT` | empty | Title of the group chat to open. Empty = read the chat already open, which must be a group. |
| `BACKFILL_TIME` | `01:00` | How far back to read when the chat is opened, as a time span `HH:MM` (`01:00` = 1 hour, `36:00` = a day and a half), counted back from now by each message's time. `00:00` = all of it. A value that is not `HH:MM` stops the start. |
| `POLL_INTERVAL_SECONDS` | `2` | How often the chat is read. |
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
| `QUEUE_DB_PATH` | `./data/intake.db` | Messages waiting to be handled (the queue keeps no keys: a message read again is handled again, and the Order API's key stops a second order line), and the journal of every outcome (the audit log is a view of it, section 6). Holds message text until each message is handled; keep it as private as `data/browser-profile`. |
| `QUEUE_BACKEND` | `sqlite` | Where the queue lives: `sqlite` (the file above) or `supabase` (the Event Queue API, for the restaurant of `SUPABASE_API_KEY`; ADR-0026). The journal stays in the SQLite file in both cases. Switch a shop only after its SQLite queue is empty: nothing is copied. |
| `LOG_LEVEL` | `INFO` | `DEBUG` for more detail. |

Rarely changed: `SELECTORS_PATH`, `ZALO_URL`, `PW_SESSION`, `PW_PROFILE_DIR`, `BROWSER_MAX_RESTARTS`, `BACKFILL_MAX_STEPS`, `BACKFILL_SETTLE_SECONDS`, `PUBLISH_TIMEOUT_SECONDS`.

Older versions kept two other files, named by `STATE_DB_PATH` (default `./data/acked.db`) and `AUDIT_DB_PATH` (default `./data/audit.db`). At each start the assistant copies them into `data/intake.db` if they exist, and only reads them (section 7).

## 5. Runbook

Problems show in the status line and the log. **Nothing is lost while a problem lasts**: messages wait and are processed when it is fixed. Message text and the API key are never written to the log.

### Reader states

| State | Meaning | What to do |
|---|---|---|
| `READY` | Reading the group chat. | Nothing. |
| `LOGIN_REQUIRED` | Zalo Web is logged out. | Scan the QR code in the Chrome window with the shop's phone. |
| `CHAT_NOT_FOUND` | No group with exactly the `ZALO_CHAT` title was found, or two groups share that title. It keeps retrying every 30 s and never opens a different chat. | Check the title in Zalo (copy it exactly into `ZALO_CHAT`) and restart. If two groups have the same title, rename one in Zalo. |
| `NO_CHAT_OPEN` | No chat is open yet (it is opening the group), or `ZALO_CHAT` is empty and the open chat is not a group. | Wait a few seconds. With `ZALO_CHAT` empty, open the group chat in the window. |
| `SELECTOR_DRIFT` | Zalo changed its web page and messages can no longer be read. | Developer task: update `src/assistant/zalo_reader/selectors.json` (see section 7). |
| `BROWSER_FAILED` | The Chrome window could not be reached. It is relaunched up to `BROWSER_MAX_RESTARTS` times, then the assistant stops. | Close any stuck Chrome window of the assistant and run `./start.sh` again. |

### Pipeline states

| State | Meaning | What to do |
|---|---|---|
| `OK` | Orders are being saved. | Nothing. |
| `PUBLISHER_UNAUTHORIZED` | Supabase rejected the API key (401/403). Repeated in the log every 60 s. | Create a new key in the Supabase app, put it in `.env` as `SUPABASE_API_KEY`, then restart (Ctrl+C, `./start.sh`). Waiting messages are then saved, with no duplicates. |
| `PUBLISHER_UNAVAILABLE` | Supabase cannot be reached, or is overloaded (timeouts, 429, 5xx). | Check the internet connection and the Supabase status page. It retries by itself. |
| `EXTRACTOR_UNAVAILABLE` (local, `LLM_PROVIDER=ollama`) | Ollama is not running, or the model is not installed. | Start Ollama (`ollama serve` or the Ollama app). If the log says `model missing`, run `ollama pull qwen2.5:7b-instruct`. |
| `EXTRACTOR_UNAVAILABLE` (hosted, `LLM_PROVIDER=cloudflare`) | Cloudflare cannot be reached, refused the token (401/403), is out of quota or rate limiting (429), or is down (502/503/504); a model name Cloudflare does not know shows as `model missing`. | Check the internet connection and the Cloudflare status page; check `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_MODEL` in `.env`, then restart. Waiting messages are then processed. |

While a pipeline problem lasts, the queue waits on the oldest message, so orders keep their order.

## 6. Finding a message that made no order

Every message that was read but produced no order is in the audit log with its Zalo message key, the time it was written, the reason and a status. The audit log is the `audit` view of `data/intake.db`, and it includes the rows of the old `data/audit.db` for every message the older version had finished. A row is written a moment after the message is handled. The message text is not kept once a message is handled. Find the message in Zalo by its time.

```bash
sqlite3 -header -column data/intake.db \
  "SELECT sent_at, status, reason, key FROM audit ORDER BY sent_at DESC LIMIT 30"
```

| Status | Meaning |
|---|---|
| `not_an_order` | Chat, a question, a receipt, a past day, several days, an invalid date, beyond the horizon, a change with no number (`bad quantity`), or a change the message does not say in words (`unclear change`) (see `reason`). |
| `not_applied` | A reduce, set, cancel or note with no open order for that customer and day (`no_open_order`): already delivered, never ordered, or the order is on another day. Or a change written by the shop's own account (`no_sender_id`). Check with the customer and fix it in the Supabase app. |
| `skipped` | From the shop's own account, or the sender's name could not be read. |
| `failed` | Supabase refused the order as invalid (`publisher 422`), the message key was already stored with other content (`publisher 409: idempotency_conflict`, after a crash and a different second answer; the first line stands), or the model answer was unusable. |
| `retry_cap` | The model timed out `MAX_ATTEMPTS` times on this message, or (reason `interrupted`) the assistant crashed or lost power while handling it on its last try. |

To add a missed order, create it in the Supabase app by hand.

## 7. Do not wipe `data/`

`data/` holds the Zalo login (`browser-profile`) and `intake.db`: the messages waiting to be handled, the list of messages already handled, and the audit log. Older versions also left `acked.db` and `audit.db`; they are copied into `intake.db` at each start and are no longer written. Keep them as a backup, or delete them once `intake.db` exists.

**Do not delete `data/` or `intake.db`.** If you do, every message of the last `BACKFILL_TIME` is read and sent again. Orders that staff **deleted** in the app would come back, and you would have to scan the QR code again. Back the folder up instead, if needed.

`intake.db` holds the text of each message until it is handled, like the Chrome profile holds the chat. The assistant creates it readable by your user account only. Do not copy it to a shared folder.

## 8. For developers

```bash
uv run pytest                 # unit tests (no network, no model)
uv run pytest -m llm          # fixture set against the local model
uv run pytest -m e2e          # end to end: replayed chat, real Qwen, a local Supabase stand-in
uv run pytest -m browser      # chat-search scripts in a headless browser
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

1. `zalo_reader/` reads the group chat in Zalo Web. `channels/voice/` claims spoken commands from the Voice Command API.
2. `channels/zalo/` and `channels/voice/` enqueue each input in `intake_queue/` as a CloudEvent, in `inbox.zalo` and `inbox.voice`. `contracts/` holds the shape of each event, which the adapter writes and the intent reads.
3. `order_assistant/worker.py` dequeues one event at a time and picks its intent from the inbox it came from.
4. The intent, `order_assistant/preorder/` or `order_assistant/voice/`, guards the text, asks the model once through `shared/model_adapter/`, checks the answer and resolves it to one order line.
5. `order_publisher/` sends that line to the Order API.
6. The worker acks the event and publishes its outcome to the `journal` queue, which `journal/` writes to the audit log, and, for voice, to `replies.voice`, from which `channels/voice/` sends the answer back to the board.

`main.py` builds all of these, and `app.py` starts and stops them. `config.py` holds the settings and `logs.py` the log setup. Each input ends with one `event_settled` log line naming its channel, intent, status and `trace_id` (spoken commands used to log `voice_command`).

Tests mirror this layout: the tests of a package are under the same path in `tests/` (`tests/order_assistant/preorder/` tests `order_assistant/preorder/`). Tests that run several packages together stay at the top of `tests/`: restart (`test_restart.py`, `test_voice_restart.py`), wiring (`test_main.py`) and `e2e/`. So do the tests of the modules at the top of the package: `test_config.py` and `test_logs.py`.

### Verifying the chat search (open check of T5b)

The search-box selectors were checked on live Zalo Web, read-only. The search-result list was not, so `search_result_item` in `selectors.json` is still a guess. To check it, with the shop account logged in:

1. Set `ZALO_CHAT` to the group title. Open a **different** chat in the window, and make sure the group is not in the visible conversation list (scroll the list, or use an old group). Start the assistant. The log should show `chat_search scope=search ... result=match`, then `reader_state state=READY`.
2. Put the title of a private chat in `ZALO_CHAT`. Expect `CHAT_NOT_FOUND`, and no chat is opened.
3. Put a title that does not exist. Expect `CHAT_NOT_FOUND`.

If step 1 shows `scope=search candidates=0`, open the search results in Chrome DevTools, find the element of one result, and set `search_result_item` to a selector matching each result (the result must contain the `.conv-item-title__name .truncate` title and, for groups, an `anim-data-id` starting with `g`).

### Checking the publisher against the real app (open check of T3)

`uv run python scripts/check_publisher.py` sends add 3, reduce 1, set 4 and cancel for a throw-away customer today, replays the first line, and sends a reduce with nothing open. It prints the total after each step (3, 2, 4, 0, then 200, then not applied). Delete the cancelled test order in the app afterwards.

## Chef voice commands

The chef can hold the talk button in the kitchen app and say what to change. This tool reads those commands and applies them. Design: [voice-commands](../../docs/specs/voice-commands/2.design.md).

**Voice is always on.** Deploy the app's Voice Command API first (`supabase/functions/voice-commands` in this repo), then start the tool. It uses the same `SUPABASE_URL`, `SUPABASE_API_KEY` and local model as the Zalo reading. Voice uses the local model unless you set `VOICE_LLM_PROVIDER=cloudflare` (section 4), even if Zalo messages are hosted. Hosted voice accuracy and speed are not measured yet: the voice accuracy test (`-m llm`) is fixed to the local model and cannot take a provider until a later slice. `scripts/check_voice.py` (below) only proves that one real command goes through, and it changes a real order. Only then turn on the button in the app (`VITE_VOICE=1`).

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
| `[status] voice=EXTRACTOR_UNAVAILABLE` | Voice's model cannot be reached: with `VOICE_LLM_PROVIDER=ollama` (the default) Ollama is stopped or the model is missing; with `cloudflare`, see the hosted row above |
| `[status] voice=PUBLISHER_UNAUTHORIZED` | Wrong or revoked `SUPABASE_API_KEY` |
| `[status] voice=PUBLISHER_UNAVAILABLE` | Supabase unreachable, or the function is not deployed |

| The app shows "Chưa rõ đã ghi chưa — kiểm tra đơn" (`result_unknown`) | The command was sent to Supabase but no answer came back (Supabase slow or unreachable, or the assistant stopped at that moment). It may or may not have been saved: look at the customer's order on the board and say it again only if it did not change |
| The app shows "Không thực hiện được lệnh" after about two minutes | The model or Supabase stayed down for the whole command; nothing was sent. Say it again once `[status] voice=` is back to normal |

Each command the tool claims waits in `data/intake.db` (queue `inbox.voice`) until the app has its answer, so stopping with Ctrl+C or a crash loses none: the next start finishes it, or answers `result_unknown` if it had already been sent. The tool holds at most one voice command at a time, and a voice command goes before the next Zalo message; it may wait for the one Zalo message being handled. A command that cannot finish ends about 105 seconds after it was claimed, inside the app's 2-minute limit. Commands that made no change are in the audit view with `channel = 'voice'` (section 6); their text is not kept once the app has the answer.

**Updating:** this version answers "check the order" with the Voice Command API 1.1.0. Deploy `supabase/functions/voice-commands` first, then update this tool. With an older function the tool still works, but the board says "couldn't be applied" (`voice_result_unknown_refused` in the log) where it would say "check the order".

Logs show the command id, action and outcome, never what was said or who it was about.

