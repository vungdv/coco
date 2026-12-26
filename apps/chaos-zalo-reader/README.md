# Chaos Zalo reader

A stand-in for the [Zalo reader](../zalo-reader/README.md) that puts hostile messages in the event queue, to find what breaks the order pipeline. For developers.

**It works only on the local Supabase.** The address is fixed in the code and no setting changes it, so it cannot reach the real restaurant. It uses a restaurant of its own there, "Chaos (local tests)", and makes it by itself.

## Run

You need Docker, the [Supabase CLI](https://supabase.com/docs/guides/cli), [uv](https://docs.astral.sh/uv/) and Ollama with the Assistant's model. Use three terminals, each starting in the repo's root folder:

```bash
# 1. The local queue and order book
supabase start && supabase migration up --local && supabase functions serve

# 2. An Assistant on the local queue
cd apps/assistant-v2
OTEL_SDK_DISABLED=true SUPABASE_URL=http://127.0.0.1:54321 SUPABASE_API_KEY=chaos-local-assistant uv run assistant

# 3. The chaos
cd apps/chaos-zalo-reader
uv run chaos                     # every scenario
uv run chaos year-1 duplicates   # only these
uv run chaos --list              # what each one tries to break
```

- **Do not run it while the shop is open** on the same computer. The local Assistant shares Ollama with the real one, which then answers real orders late.
- **`OTEL_SDK_DISABLED=true`** keeps the failures out of the [dashboard](../../local/obs/README.md) of the real pipeline.

## Read the result

After each scenario's messages comes one normal order from another customer. The pipeline survived when that order still reaches the order book. A hostile message may fail, but it must not harm the next one.

| Result | Meaning |
|---|---|
| `ok` | The normal order was saved. The queue may refuse a hostile message with a `4xx`: that protects the Assistant. The real reader stops on most `4xx` answers, so it must never send such a message |
| `READER STUCK` | The queue answered `5xx`. The Zalo reader takes that for an outage, so it would send the same message again forever and read no chat |
| `QUEUE STUCK` | The inbox did not empty in time, so every order behind the message waits. The Assistant's output says why. The chaos then empties its own queue and goes on |
| `ORDER LOST` | The inbox is empty, but the normal order is not in the order book |
| `WRONG ORDER` | The hostile messages ordered another number of portions than they should |

The command ends with exit code 1 when something broke. After a stuck queue the Assistant can wait up to a minute before it asks again. So keep `--wait` (150 seconds) above that.

It does not test Zalo Web, voice commands, or an outage of the model or Supabase.

## Add a scenario

Add it to `SCENARIOS` in [scenarios.py](src/chaos_zalo_reader/scenarios.py). Use invented words only, never a customer's.

```bash
uv run pytest && uv run ruff check . && uv run mypy   # needs no Supabase
```
