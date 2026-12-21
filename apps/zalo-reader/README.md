# Zalo reader

Reads the private chats of the restaurant's Zalo account in Zalo Web, and the groups you name (or every group), and puts each message in the queue in Supabase. The [Order Assistant](../assistant/README.md) turns the messages into orders. The two are separate programs on the same computer and talk only through the queue ([ADR-0027](../../docs/architecture/decisions/0027-the-zalo-reader-runs-as-its-own-app.md)), so either can be stopped and started alone, in any order.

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
   - `ZALO_CHAT`: the titles of the groups customers order in, with a comma between two titles. Leave it empty only if every group should be read.

## 2. Start and stop

```bash
./start.sh
```

The first time there is no saved login, so Zalo Web shows its QR code. The reader stores that code in Supabase (the `zalo_login_qr` table) and keeps it up to date; **scan it with the shop's phone** and confirm on the phone if Zalo asks. The login is kept in `data/browser-profile`, so you only do this once, until Zalo logs the reader out. The reader then opens every private chat and the `ZALO_CHAT` groups once, read or unread, and reads the last `BACKFILL_TIME` (default `01:00`, one hour) of each. After that it opens a chat again when a new message comes in. Opening a chat marks it as read in Zalo. Every private chat of the account is read, so log in with the restaurant's own Zalo account, not a personal one. The Chrome window stays hidden.

**After a first login the chats can be empty**, because Zalo Web has not copied the messages from the phone yet. When Zalo offers this sync, the reader accepts it and logs `sync_requested`. **Open Zalo on the shop's phone and confirm.** When the sync ends (`sync_ended` in the log), the reader opens every chat again. If nobody confirms, it goes on without the older messages; restart the reader to be asked again.

The order board shows the code to signed-in staff. If it does not (for example the board is not deployed yet), read it from the table: in the Supabase dashboard, open `zalo_login_qr`, copy the `image` value into the browser's address bar, and scan it from the screen. Or set `BROWSER_HEADED=true` and scan in the Chrome window, as before.

Stop with **Ctrl+C**. A message it could not publish is read again at the next start (within `BACKFILL_TIME`); the Assistant's idempotency key makes a message read twice one order line. If Supabase is down, the reader waits and tries again.

The reader publishes its state when it changes, and again every minute. Look for the state in this program's log (`reader_state_put state=...`); the Assistant does not show it. Section 4 says what each state means.

## 3. Configuration

All settings go in `.env` (see [.env.example](.env.example)).

| Variable | Default | Meaning |
|---|---|---|
| `SUPABASE_URL`, `SUPABASE_API_KEY` | required | The queue. The key is never logged. |
| `ZALO_CHAT` | empty | Titles of the groups to read, with a comma between two titles: `Group one, Group two`. Private chats are always read. Empty = every group is read too. Case, accents, spaces and emoji do not matter; every letter and digit must match. A title that itself has a comma cannot be named: rename the group. |
| `BACKFILL_TIME` | `01:00` | How far back to read when the chat is opened, as a time span `HH:MM` (`01:00` = 1 hour, `36:00` = a day and a half). `00:00` = all of it. A value that is not `HH:MM` stops the start. |
| `POLL_INTERVAL_SECONDS` | `2` | How often the chat is read. |
| `RETRY_MAX_BACKOFF_SECONDS` | `60` | Longest wait between tries when the queue cannot be reached. |
| `QR_TTL_SECONDS` | `90` | How long a stored login QR code counts as valid. After this the order book ignores it. |
| `QR_REFRESH_SECONDS` | `60` | An unchanged code is stored again after this long. A new code is stored at once. |
| `LOGIN_QR_TIMEOUT_SECONDS` | `10` | How long a store or remove of the code may take. |
| `LOG_LEVEL` | `INFO` | `DEBUG` for more detail. |

Chrome runs headless. To see the window, set `BROWSER_HEADED=true`; the login stays in the profile.

Rarely changed: `SELECTORS_PATH`, `ZALO_URL`, `PW_SESSION`, `PW_PROFILE_DIR`, `BROWSER_MAX_RESTARTS`, `BACKFILL_MAX_STEPS`, `BACKFILL_SETTLE_SECONDS`, `PUBLISH_TIMEOUT_SECONDS`.

Message text, the API key and the login QR code are never written to the log.

## 4. Runbook

### Reader states

| State | Meaning | What to do |
|---|---|---|
| `READY` | Reading the chats of the account. | Nothing. If the log says `group_not_found position=2`, no group in the chat list has the second `ZALO_CHAT` title: copy the title from Zalo and restart. |
| `LOGIN_REQUIRED` | Zalo Web is logged out. The reader stores its QR code (`login_qr_put` in the log) and removes it when the login works. | Scan the stored QR code with the shop's phone (see section 2). If the log says `login_qr_missing`, Zalo changed its login page: a developer task like `SELECTOR_DRIFT`. |
| `NO_CHAT_OPEN` | No chat is open yet, or the open chat has no messages in Zalo Web. The reader goes on to the next chat. | Usually nothing. If it stays after a first login, confirm the sync on the phone (section 2). |
| `SELECTOR_DRIFT` | Zalo changed its web page and messages can no longer be read. | Developer task: update `src/zalo_reader/selectors.json` (see section 6). |
| `BROWSER_FAILED` | The Chrome window could not be reached. It is relaunched up to `BROWSER_MAX_RESTARTS` times, then the reader publishes `BROWSER_FAILED` and exits (the Assistant keeps running). | Close any stuck Chrome window of the assistant and run `./start.sh` again in the reader's folder. |


## 5. Do not wipe `data/`

`data/` holds the Zalo login (`browser-profile`). If you delete it you must scan a QR code again. The messages themselves are in Supabase.

## 6. For developers

```bash
uv run pytest                 # unit and contract tests (no network)
uv run pytest -m supabase     # publish to a local Supabase with the Event Queue API served
uv run pytest -m browser      # chat list and login scripts in a headless browser
uv run ruff check . && uv run mypy
```

The events the reader publishes are a published contract: `intake.zalo.message.v1` and `intake.zalo.reader-state.v1`, as JSON Schemas with examples in [contracts/](contracts/). The reader's tests check every event it builds against them; the Assistant's tests read the message's. Neither app imports the other.

Code, in run order, under `src/zalo_reader/`: `main.py` (start and stop), `source.py` (the polling loop that publishes, repeated states, exit when the browser is lost), `inbox.py` and `adapter.py` (choose the chats to read, open them in turn, read and backfill them, accept the sync), `browser.py` (`playwright-cli`), `wire.py` (the two events), `ports.py` (the `EventQueue` and `LoginQrStore` ports, the two things the reader talks to), `queue.py` (the Event Queue API behind the first) and `retry.py` (tries a publish again while the queue is out of reach), `login.py` and `qr_store.py` (keep the login QR code in the Zalo Login API while a login is needed; the code is a latest value, so a failed call is dropped, never retried in a loop).

### Verifying that every chat is read (preorder task 24)

Seen on live Zalo Web on 2026-12-21: the reader goes down the list, passes over an empty chat, scrolls the list, and opening a chat clears its unread mark. The sync popup (`sync_popup`) also showed. Still to check, with the restaurant account logged in:

1. **Round**: start the reader. The log shows one `chat_switch key=...` for each private chat and one for each `ZALO_CHAT` group (its key starts with `g`), then `chat_round_done`, with no `group_not_found` after it.
2. **New message**: from another phone, write to the account in a private chat, then in a `ZALO_CHAT` group. Each shows `chat_switch`, then `event_put`. A message in another group shows nothing.
3. **Sync**: after a login with a fresh profile, the log shows `sync_requested`, and after the phone confirms, `sync_ended` and a new round. The `sync_popup_*` and `sync_banner_running` selectors come from Zalo's own scripts and were not seen on the page. If the reader does not go on, correct them in `selectors.json`.

### Verifying the login QR (preorder task 22)

Checked on live Zalo Web on 2026-12-20, with a fresh browser profile and the local Supabase:

- The login page is `id.zalo.me`, with its own title, so the reader recognises it by `login_host` and `login_dom` (the `.qrcode` box), not by the title.
- The code is an inline SVG (`.qrcode svg`). The reader draws it on a white canvas and stores a PNG of about 28 KB.
- Zalo keeps a code for about 5 minutes. Then the page shows `.qrcode-expired`; the reader clicks its "Lấy mã mới" link (`.qrcode-expired a`) and stores the new code on the next poll.
- A clean stop (Ctrl+C) removes the stored code.

Still to check by hand, with the shop's phone, because only a real scan can show it: that a scan logs the reader in with the window hidden, whether the phone asks to confirm, and that the row is then removed (`login_qr_cleared`). To repeat the whole check, move `data/browser-profile` away, start the reader, and look for `login_qr_put` in the log and one row in `zalo_login_qr`. If Zalo changes its login page, `login_qr_missing` repeats in the log: update `login_qr`, `login_qr_expired` and `login_qr_refresh` in `selectors.json`.
