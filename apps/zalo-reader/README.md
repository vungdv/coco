# Zalo reader

Reads the shop's Zalo group chat in Zalo Web and puts each message in the queue in Supabase. The [Order Assistant](../assistant/README.md) turns the messages into orders. The two are separate programs on the same computer and talk only through the queue ([ADR-0027](../../docs/architecture/decisions/0027-the-zalo-reader-runs-as-its-own-app.md)), so either can be stopped and started alone, in any order.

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
   - `ZALO_CHAT`: the exact title of the shop's **group** chat, for example `Bếp Phương Bắc - Đặt cơm`. Case and accents do not matter, but every word must be there.

## 2. Start and stop

```bash
./start.sh
```

The first time, a Chrome window opens on Zalo Web. **Scan the QR code with the shop's phone.** The login is kept in `data/browser-profile`, so you only do this once. The reader then opens the group chat itself and reads the last `BACKFILL_TIME` (default `01:00`, one hour). Leave the window open; you can minimise it.

Stop with **Ctrl+C**. A message it could not publish is read again at the next start (within `BACKFILL_TIME`); the Assistant's idempotency key makes a message read twice one order line. If Supabase is down, the reader waits and tries again.

The reader publishes its state when it changes, and again every minute. Look for the state in this program's log (`reader_state_put state=...`); the Assistant does not show it. Section 4 says what each state means.

## 3. Configuration

All settings go in `.env` (see [.env.example](.env.example)).

| Variable | Default | Meaning |
|---|---|---|
| `SUPABASE_URL`, `SUPABASE_API_KEY` | required | The queue. The key is never logged. |
| `ZALO_CHAT` | empty | Title of the group chat to open. Empty = read the chat already open, which must be a group. |
| `BACKFILL_TIME` | `01:00` | How far back to read when the chat is opened, as a time span `HH:MM` (`01:00` = 1 hour, `36:00` = a day and a half). `00:00` = all of it. A value that is not `HH:MM` stops the start. |
| `POLL_INTERVAL_SECONDS` | `2` | How often the chat is read. |
| `RETRY_MAX_BACKOFF_SECONDS` | `60` | Longest wait between tries when the queue cannot be reached. |
| `LOG_LEVEL` | `INFO` | `DEBUG` for more detail. |

Chrome runs headless. To see the window (the first QR login), set `BROWSER_HEADED=true`, log in, then remove it; the login stays in the profile.

Rarely changed: `SELECTORS_PATH`, `ZALO_URL`, `PW_SESSION`, `PW_PROFILE_DIR`, `BROWSER_MAX_RESTARTS`, `BACKFILL_MAX_STEPS`, `BACKFILL_SETTLE_SECONDS`, `PUBLISH_TIMEOUT_SECONDS`.

Message text and the API key are never written to the log.

## 4. Runbook

### Reader states

| State | Meaning | What to do |
|---|---|---|
| `READY` | Reading the group chat. | Nothing. |
| `LOGIN_REQUIRED` | Zalo Web is logged out. | Scan the QR code in the Chrome window with the shop's phone. |
| `CHAT_NOT_FOUND` | No group with exactly the `ZALO_CHAT` title was found, or two groups share that title. It keeps retrying every 30 s and never opens a different chat. | Check the title in Zalo (copy it exactly into `ZALO_CHAT`) and restart. If two groups have the same title, rename one in Zalo. |
| `NO_CHAT_OPEN` | No chat is open yet (it is opening the group), or `ZALO_CHAT` is empty and the open chat is not a group. | Wait a few seconds. With `ZALO_CHAT` empty, open the group chat in the window. |
| `SELECTOR_DRIFT` | Zalo changed its web page and messages can no longer be read. | Developer task: update `src/zalo_reader/selectors.json` (see section 6). |
| `BROWSER_FAILED` | The Chrome window could not be reached. It is relaunched up to `BROWSER_MAX_RESTARTS` times, then the reader publishes `BROWSER_FAILED` and exits (the Assistant keeps running). | Close any stuck Chrome window of the assistant and run `./start.sh` again in the reader's folder. |


## 5. Do not wipe `data/`

`data/` holds the Zalo login (`browser-profile`). If you delete it you must scan the QR code again. The messages themselves are in Supabase.

## 6. For developers

```bash
uv run pytest                 # unit and contract tests (no network)
uv run pytest -m supabase     # publish to a local Supabase with the Event Queue API served
uv run pytest -m browser      # chat-search scripts in a headless browser
uv run ruff check . && uv run mypy
```

The events the reader publishes are a published contract: `intake.zalo.message.v1` and `intake.zalo.reader-state.v1`, as JSON Schemas with examples in [contracts/](contracts/). The reader's tests check every event it builds against them; the Assistant's tests read the message's. Neither app imports the other.

Code, in run order, under `src/zalo_reader/`: `main.py` (start and stop), `source.py` (the polling loop that publishes, repeated states, exit when the browser is lost), `chat.py` and `adapter.py` (open the group, read and backfill it), `browser.py` (`playwright-cli`), `wire.py` (the two events), `ports.py` (the `EventQueue` port, the one thing the reader talks to), `queue.py` (the Event Queue API behind it) and `retry.py` (tries a publish again while the queue is out of reach).

### Verifying the chat search (open check of T5b)

The search-box selectors were checked on live Zalo Web, read-only. The search-result list was not, so `search_result_item` in `selectors.json` is still a guess. To check it, with the shop account logged in:

1. Set `ZALO_CHAT` to the group title. Open a **different** chat in the window, and make sure the group is not in the visible conversation list (scroll the list, or use an old group). Start the reader. The log should show `chat_search scope=search ... result=match`, then `reader_state state=READY`.
2. Put the title of a private chat in `ZALO_CHAT`. Expect `CHAT_NOT_FOUND`, and no chat is opened.
3. Put a title that does not exist. Expect `CHAT_NOT_FOUND`.

If step 1 shows `scope=search candidates=0`, open the search results in Chrome DevTools, find the element of one result, and set `search_result_item` to a selector matching each result (the result must contain the `.conv-item-title__name .truncate` title and, for groups, an `anim-data-id` starting with `g`).

