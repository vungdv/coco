# Chaos Zalo reader

A stand-in for the [Zalo reader](../zalo-reader/README.md) that puts hostile messages in the event queue, to find what breaks the order pipeline. For developers. It can run on the real queue:

- **No message can become an order or a note.** Each one is from a chat the kitchen takes no orders in, or cannot be read as an order at all. The code checks this before each send, and refuses anything else.
- **It removes its own messages** when they block the queue, and never a real one. Every id has `chaos-` in it.

## Before you run it on the real queue

**Real orders wait while a message blocks the queue**, often up to 4 minutes and at worst 10 each time, and several scenarios block it. No order is lost: it stays in the queue behind the message. A spoken command can miss its deadline, and the chef then has to check the order.

1. **Run it when the shop is closed.**
2. **Make a key for it**, as the [root README](../../README.md#go-live-with-supabase) says, and revoke it afterwards. The queue's rate limit is for each key. With the Zalo reader's own key, the chaos would slow the reader down.
3. **Watch the Assistant's output.** It must be running on the same queue.

The [dashboard](../../local/obs/README.md#see-whether-orders-get-through) will show the failures as if they were real, among them failed inputs.

## Run

Install [uv](https://docs.astral.sh/uv/), then:

```bash
cd apps/chaos-zalo-reader
export SUPABASE_URL=...       # the Supabase project
export SUPABASE_API_KEY=...   # the chaos's own key; never commit or share it
uv run chaos                     # every scenario; it asks before it sends
uv run chaos year-1 duplicates   # only these
uv run chaos --list              # what each one tries to break
uv run chaos --clean             # only remove what an earlier run left behind
```

Ctrl+C stops it, and it then removes its messages. Wait until it has finished.

**If it was killed**, or says that it could not clean up, run `uv run chaos --clean`. If that does not help, run this in the Supabase SQL editor:

```sql
delete from event_queue where queue = 'inbox.zalo' and id like '%chaos-%';
```

## Read the result

After each scenario comes a harmless message, which the Assistant only skips. The pipeline survived when the queue empties.

| Result | Meaning |
|---|---|
| `ok` | The queue refused the messages, or the Assistant got past them |
| `READER STUCK` | The queue answered `5xx`. The Zalo reader takes that for an outage, so if it ever sent such a message, it would send it again forever and read no chat |
| `QUEUE STUCK` | The Assistant never got past a message, so every order behind it would wait. The chaos has removed it |

The command ends with exit code 1 when something broke.

It does not test what needs an order: the model's answers (the [evals](../../docs/architecture/agent-evals.md) do), the order book, or one order sent twice. It does not test Zalo Web or an outage either.

## Add a scenario

Add it to `SCENARIOS` in [scenarios.py](src/chaos_zalo_reader/scenarios.py). Use invented words only, never a customer's.

```bash
uv run pytest && uv run ruff check . && uv run mypy   # sends nothing
```
