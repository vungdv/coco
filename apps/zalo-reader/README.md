# Zalo reader

Reads every chat of the restaurant's Zalo account in Zalo Web, groups and private chats, and puts each message in the queue in Supabase. The [Order Assistant](../assistant/README.md) turns the messages into orders. The two are separate programs on the same computer and talk only through the queue ([ADR-0027](../../docs/architecture/decisions/0027-the-zalo-reader-runs-as-its-own-app.md)), so either can be stopped and started alone, in any order.

- The chat is read through Zalo Web in a Chrome window, read-only. It never sends anything to Zalo.
- It reads no message text with a model, and does not call the Order API. It only publishes.
- If the Zalo window breaks, only the reader stops. The Assistant keeps handling the messages already in the queue.

## 1. Setup (once)

1. **Python tools**: install [uv](https://docs.astral.sh/uv/) (`brew install uv`).
2. **Browser automation**: install [`playwright-cli`](https://github.com/microsoft/playwright-cli) and check that `playwright-cli --help` works.
3. **Project**:
   ```bash
   cd apps/zalo-reader
   uv sync
   cp .env.example .env
   ```
4. **An API key of its own**: create a key for the restaurant, named for the reader, as the [root README](../../README.md#go-live-with-supabase) step 4 says. Do not reuse the Assistant's key: revoking one must not stop the other.
5. **Edit `.env`** and set at least:
   - `SUPABASE_URL`: the Supabase project URL of the Bếp Phương Bắc app.
   - `SUPABASE_API_KEY`: the reader's key. Never commit `.env` or share this key.

## 2. Start and stop

```bash
./start.sh
```

The first time there is no saved login, so Zalo Web shows its QR code. The reader stores that code in Supabase (the `zalo_login_qr` table) and keeps it up to date; **scan it with the shop's phone** and confirm on the phone if Zalo asks. The login is kept in `data/browser-profile`, so you only do this once, until Zalo logs the reader out. The reader then reads the open chat, and visits each chat that shows an unread mark in turn, reading the last `BACKFILL_TIME` (default `01:00`, one hour) of a chat the first time it sees it. When it comes back to a chat it reads only what is newer than the last message it read from it, so a busy group does not keep the other chats waiting and no message falls in between. It lists the unread chats from Zalo's "Chưa đọc" tab (the full list shows only the chats in view), and it opens "Tin nhắn từ người lạ" when strangers have written, reads their chats, and then shows the whole list again. Every message that reaches the account is read, so log in with the restaurant's own Zalo account, not a personal one. The Chrome window stays hidden.

The order board shows the code to signed-in staff. If it does not (for example the board is not deployed yet), read it from the table: in the Supabase dashboard, open `zalo_login_qr`, copy the `image` value into the browser's address bar, and scan it from the screen. Or set `BROWSER_HEADED=true` and scan in the Chrome window, as before.

Stop with **Ctrl+C**. A message it could not publish is read again at the next start (within `BACKFILL_TIME`); the Assistant's idempotency key makes a message read twice one order line. If Supabase is down, the reader waits and tries again.

The reader puts only messages on the queue. A message it cannot read, such as one whose time is unreadable, is logged as `message_unreadable key=...` and not put on the queue; the reader goes on with the others. It logs its state when it changes, and again every minute: look for `reader_state state=...` in this program's log; the Assistant does not show it. Section 4 says what each state means.

## 3. Configuration

All settings go in `.env` (see [.env.example](.env.example)).

| Variable | Default | Meaning |
|---|---|---|
| `SUPABASE_URL`, `SUPABASE_API_KEY` | required | The queue. The key is never logged. |
| `BACKFILL_TIME` | `01:00` | How far back to read when the chat is opened, as a time span `HH:MM` (`01:00` = 1 hour, `36:00` = a day and a half). `00:00` = all of it. A value that is not `HH:MM` stops the start. |
| `POLL_INTERVAL_SECONDS` | `2` | How often the chat is read. |
| `RETRY_MAX_BACKOFF_SECONDS` | `60` | Longest wait between tries when the queue cannot be reached. |
| `QR_TTL_SECONDS` | `90` | How long a stored login QR code counts as valid. After this the order book ignores it. |
| `QR_REFRESH_SECONDS` | `60` | An unchanged code is stored again after this long. A new code is stored at once. |
| `LOGIN_QR_TIMEOUT_SECONDS` | `10` | How long a store or remove of the code may take. |
| `LOG_LEVEL` | `INFO` | `DEBUG` for more detail. |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | unset | Where to send traces, metrics and logs, such as `http://localhost:4318` for the [local stack](../../local/obs/README.md). Unset sends nothing. See [Telemetry](#telemetry). |

Chrome runs headless. To see the window, set `BROWSER_HEADED=true`; the login stays in the profile.

Rarely changed: `SELECTORS_PATH`, `ZALO_URL`, `PW_SESSION`, `PW_PROFILE_DIR`, `BROWSER_MAX_RESTARTS`, `BACKFILL_MAX_STEPS`, `BACKFILL_SETTLE_SECONDS`, `PUBLISH_TIMEOUT_SECONDS`.

Message text, the API key and the login QR code are never written to the log.

## 4. Runbook

### Reader states

| State | Meaning | What to do |
|---|---|---|
| `READY` | Reading the chats of the account. | Nothing. |
| `LOGIN_REQUIRED` | Zalo Web is logged out. The reader stores its QR code (`login_qr_put` in the log) and removes it when the login works. | Scan the stored QR code with the shop's phone (see section 2). If the log says `login_qr_missing`, Zalo changed its login page: a developer task like `SELECTOR_DRIFT`. |
| `NO_CHAT_OPEN` | No chat is open yet; the reader is opening one. With no chat open and nothing unread the state is `READY`. | Wait a few seconds. |
| `SELECTOR_DRIFT` | Zalo changed its web page and messages can no longer be read. | Developer task: update `src/zalo_reader/selectors.json` (see section 6). |
| `BROWSER_FAILED` | The Chrome window could not be reached. It is relaunched up to `BROWSER_MAX_RESTARTS` times, then the reader logs `BROWSER_FAILED` and exits (the Assistant keeps running). | Close any stuck Chrome window of the assistant and run `./start.sh` again in the reader's folder. |
| `WAITING_FOR_QUEUE` | The queue cannot be reached, so the reader tries again to put a message on it, and reads no chat meanwhile. Only the [numbers](#telemetry) show this state; the log has `queue_publish_failed`. | Do not restart it. Check the internet and Supabase. |


### Telemetry

With `OTEL_EXPORTER_OTLP_ENDPOINT` set, the reader sends its traces, metrics and logs over [OTLP](https://opentelemetry.io/docs/specs/otlp/). Start the [local stack](../../local/obs/README.md), set the variable to `http://localhost:4318`, restart the reader, and open Grafana (http://localhost:3000, **Explore**). Nothing is sent, and nothing fails, when the variable is unset or the stack is stopped. The service name is `zalo-reader`.

- **Traces**: one trace per message put on the queue, named `publish inbox.zalo`. The event carries that trace's `traceparent`, so the Assistant's work on the message can join it. A failed publish records its error type on the span.
- **Metrics**: `zalo_reader.polls` and `zalo_reader.poll.duration` (by the state a poll found), `zalo_reader.events.published` and `zalo_reader.publish.duration` (by queue, and by `error.type` when it failed). A publish's time includes the waits while the queue is out of reach.
- **Numbers for monitoring**: what the owner's dashboard and alerts need. The [monitoring design](../../docs/specs/monitoring/2.design.md#contracts-the-numbers) defines each one.
  - `bep.channel.state`, `bep.channel.last_report.time`, `bep.channel.last_read.time` and `bep.channel.reading_window`: does the reader work, and how long can it stay stopped before messages are missed.
  - `messaging.client.sent.messages`: each try to put a message on the queue. A try that failed has an `error.type`: `QueueUnavailable` (tried again) or `ValueError` (the queue refused the message, and the reader stops). It follows the OpenTelemetry messaging conventions v1.46.0.
  - `bep.channel.messages.ignored`: messages seen and not passed on, by `reason`: `not_text`, `unreadable` or `no_time`. Each counts once per run.
- **Logs**: the lines the console shows, each tied to the trace it was written in.

Message text, chat titles and the API key are never sent.

## 5. Do not wipe `data/`

`data/` holds the Zalo login (`browser-profile`). If you delete it you must scan a QR code again. The messages themselves are in Supabase.

## 6. For developers

```bash
uv run pytest                 # unit and contract tests (no network)
uv run pytest -m supabase     # publish to a local Supabase with the Event Queue API served
uv run pytest -m browser      # chat-search scripts in a headless browser
uv run ruff check . && uv run mypy
```

The event the reader publishes is a published contract: `intake.zalo.message.v1`, as a JSON Schema with examples in [contracts/](contracts/). The reader's tests check every event it builds against it; the Assistant's tests read the examples. Neither app imports the other.

Code, in run order, under `src/zalo_reader/`: `main.py` (start and stop), `source.py` (the polling loop that publishes messages and logs repeated states, exit when the browser is lost), `inbox.py` and `adapter.py` (open the next unread chat, read and backfill it), `browser.py` (`playwright-cli`), `wire.py` (the message event), `ports.py` (the `EventQueue` and `LoginQrStore` ports, the two things the reader talks to), `queue.py` (the Event Queue API behind the first) and `retry.py` (tries a publish again while the queue is out of reach), `channel_numbers.py` (the numbers for monitoring), `login.py` and `qr_store.py` (keep the login QR code in the Zalo Login API while a login is needed; the code is a latest value, so a failed call is dropped, never retried in a loop).

### Verifying the unread mark and the strangers' box

Checked on live Zalo Web on 2026-12-21: `conv_item_unread` matches the unread mark of a chat, the "Chưa đọc" tab lists only unread chats (muted groups too), and opening `stranger_box` ("Tin nhắn từ người lạ") filters the list to the strangers' chats until the filter chip is closed. Not yet seen: the unread mark of `stranger_box` itself. To check it, with the restaurant account logged in:

1. Open one chat. From a phone that is not in the account's contacts, send a message to the account.
2. The log should show `chat_switch ... stranger_box=True`, then the message as `event_put`, then the list whole again (`filtered=False`).
3. If the box is never chosen, find its unread mark in Chrome DevTools and adjust `conv_item_unread` or the selectors next to it in `selectors.json`.

### Verifying the login QR (preorder task 22)

Checked on live Zalo Web on 2026-12-20, with a fresh browser profile and the local Supabase:

- The login page is `id.zalo.me`, with its own title, so the reader recognises it by `login_host` and `login_dom` (the `.qrcode` box), not by the title.
- The code is an inline SVG (`.qrcode svg`). The reader draws it on a white canvas and stores a PNG of about 28 KB.
- Zalo keeps a code for about 5 minutes. Then the page shows `.qrcode-expired`; the reader clicks its "Lấy mã mới" link (`.qrcode-expired a`) and stores the new code on the next poll.
- A clean stop (Ctrl+C) removes the stored code.

Still to check by hand, with the shop's phone, because only a real scan can show it: that a scan logs the reader in with the window hidden, whether the phone asks to confirm, and that the row is then removed (`login_qr_cleared`). To repeat the whole check, move `data/browser-profile` away, start the reader, and look for `login_qr_put` in the log and one row in `zalo_login_qr`. If Zalo changes its login page, `login_qr_missing` repeats in the log: update `login_qr`, `login_qr_expired` and `login_qr_refresh` in `selectors.json`.
