# Local observability stack

Traces, logs and metrics of the apps you run on your own computer, in one Grafana. For developers only: it has no login, so it listens on `127.0.0.1` and must not run on a shared machine.

Two apps send to it: [assistant-v2](../../apps/assistant-v2/README.md#see-what-a-run-did), its traces, token counts, scores and log; and the [Zalo reader](../../apps/zalo-reader/README.md#telemetry), its traces, metrics and logs.

## Run

Needs Docker, and a `.env` file, made from `.env.example`:

- **The Slack address** is required: [get one first](#send-alerts-to-slack), because Grafana does not start without it.
- **The event queue's address and key** may stay empty: the event queue then shows "Not known". But both lines must be there. [How to fill them in](#read-the-event-queue).

From this folder:

```bash
docker compose up -d      # start, then open http://localhost:3000
docker compose down       # stop and keep the data
docker compose down -v    # stop and delete the data
```

## See whether orders get through

Open [Order pipeline](http://localhost:3000/d/order-pipeline) (folder **Bep** in Grafana). Read it from top to bottom, and stop when the first two rows are fine:

1. **Health**: do the Message channel, the Assistant, the event queue, the order book and the language model work? Grey means "Not known": nothing was reported in 7 days, the event queue has no address, or the Assistant is not working, so nobody asks the order book and the model. **Time left** says how long the Message channel can still be stopped before messages are missed.
2. **Outcomes**: how many inputs failed, how many became orders or notes, how many wait and for how long, and do messages come in and get handled?
3. **Diagnosis**: are messages handled in time, how long does each step take, why tries failed, what the Assistant decided, and each failed input. Click its trace to see its steps.

Where it gets this from:

- **The Assistant** sends its numbers and its log by default. About once a minute it also asks the order book and the model whether they answer, and sends the result.
- **The Zalo reader** sends its numbers only [when its address is set](../../apps/zalo-reader/README.md#telemetry). Without that, the Message channel shows "Not known".
- **The event queue** is read once a minute, when [its address and key are set](#read-the-event-queue).

The counts are close, not exact. The table of failed inputs lists every one that reached this stack.

To change the dashboard, edit [its JSON file](dashboards/order-pipeline.json).

### Read the event queue

Prometheus reads the queue's numbers from Supabase, with an API key of its own, so that it can be taken back without stopping an app ([ADR-0042](../../docs/architecture/decisions/0042-prometheus-reads-queue-depth-from-the-event-queue-api.md)). It is a secret: whoever has it can also take events from the queue and write orders.

1. Make a key: `openssl rand -hex 32`.
2. Copy `.env.example` to `.env` if you have not. Set `EVENT_QUEUE_API_KEY` to the key, and `EVENT_QUEUE_SUPABASE_URL` to the shop's Supabase project, the same address as `SUPABASE_URL` of the apps.
3. In Supabase's SQL editor, store the key's hash, for the shop's restaurant. Put the key in place of `<key>`:

   ```sql
   insert into api_keys (name, key_hash, restaurant_id)
   values ('monitoring', encode(sha256('<key>'::bytea), 'hex'), '00000000-0000-0000-0000-000000000001');
   ```

4. Load it with `docker compose up -d --force-recreate prometheus`. Without `--force-recreate`, Docker does not notice a new key or address.
5. Within 2 minutes, the tile **Event queue** says "Working". If it says "Not working", see why with:

   ```bash
   docker compose exec prometheus promtool query instant http://localhost:9090 'up{job="event-queue"}'
   docker compose exec prometheus wget -qO- 'http://localhost:9090/api/v1/targets?scrapePool=event-queue'   # lastError
   ```

   `401` means that the key is wrong or was taken back. `404` means that the [functions of this version](../../README.md#go-live-with-supabase) are not deployed yet.

To take the key back: `update api_keys set revoked_at = now() where name = 'monitoring';`.

## See the alerts

Open [Alert rules](http://localhost:3000/alerting/list) (folder **Bep** in Grafana). What to do about each one is in the [runbook](#runbook).

| Alert | Fires |
|---|---|
| Message channel stopped | 8 to 10 minutes after the channel last read the chats |
| Assistant stopped | 8 to 10 minutes after the Assistant last did anything |
| Orders are waiting | When an input has waited for 10 minutes, or the event queue could not be read for 10 minutes |
| Input failed | Within about 3 minutes of a failed input |
| Not known | When nothing was known about a part for 5 minutes. One alert names every such part |

Each alert is also posted to a Slack channel, with another message when the problem is over. While a problem lasts, the alert is repeated every 4 hours. **Input failed** is different: it is repeated after about 5 minutes while more inputs fail, and it never says that it is over, because the order is still missing then. Alerts are not muted outside the opening hours yet ([task 9](../../docs/specs/monitoring/3.tasks.md#slices)). The links in a message open only on the computer that runs this stack.

### Send alerts to Slack

1. In [Slack's app list](https://api.slack.com/apps), create an app from scratch in your workspace.
2. Under **Incoming Webhooks**, turn them on, add a webhook and choose the channel.
3. Copy `.env.example` to `.env`, and set `SLACK_WEBHOOK_URL` to the webhook's address. It is a secret: whoever has it can post to the channel.
4. Load it with `docker compose up -d grafana`. A `restart` does not read `.env` again.
5. In Grafana, open **Alerting**, then **Contact points**, and test `owner` and `owner-events`. A message appears in the channel for each.
6. To be told on your phone, install Slack there and turn on notifications for all messages of that channel.

## Runbook

What to do when an alert fires, one entry for each alert.

### Message channel stopped

**What is wrong**: the Zalo reader has not read the chats for some minutes. **What it means**: new orders wait in Zalo. When **Time left** on the dashboard reaches 0, messages are missed.

1. Open [Order pipeline](http://localhost:3000/d/order-pipeline) and look at **Time left**. If it is 0, or will be before you are done, first do [the steps below](#when-no-time-is-left).
2. Look at **Message channel state** and do what it says:

   | State | Do |
   |---|---|
   | `LOGIN_REQUIRED` | Scan the login code with the shop's phone. The order board shows it |
   | `WAITING_FOR_QUEUE` | Do not restart the reader. Check the internet and Supabase. It goes on by itself |
   | `STOPPED` | Start the reader: `./start.sh` in `apps/zalo-reader`. If it is running, check that [its address is set](../../apps/zalo-reader/README.md#telemetry): without that, it reads but reports nothing |
   | `BROWSER_FAILED` | Close any stuck Chrome window of the reader, and start the reader again |
   | `SELECTOR_DRIFT` | Call the developer: Zalo changed its web page |

   The [reader's manual](../../apps/zalo-reader/README.md#reader-states) explains every state.
3. Wait until the **Message channel** tile is green. The alert ends by itself about a minute later.

#### When no time is left

The reader reads back only as far as its setting `BACKFILL_TIME`. Older messages are missed, so make it longer **before** the reader reads again:

1. Stop the reader with Ctrl+C, if it runs.
2. In `apps/zalo-reader/.env`, set `BACKFILL_TIME` longer than the stop. For example, `05:00` is five hours.
3. Start the reader and go on with step 2 above. A message read twice makes one order.

If the reader has already read the chats again, look in Zalo for messages from the time of the stop, and add the missing orders by hand. The reader opens only chats with unread messages, so another start does not find them all.

### Assistant stopped

**What is wrong**: the Assistant has not asked for an input or handled one for some minutes. **What it means**: messages and spoken commands wait in the queue. No message is lost.

1. Look at the terminal where the Assistant runs. If it has ended, [start it again](../../apps/assistant-v2/README.md#run). Run only one.
2. If it is running, check that it can send its numbers: `OTEL_SDK_DISABLED` must not be `true`. If it still handles nothing, stop it with Ctrl+C and start it again.
3. Wait until the **Assistant** tile is green and **Waiting now** falls to 0. The alert ends by itself.

### Input failed

**What is wrong**: the Assistant gave no usable result for one or more inputs. The alert says how many in the last 2 minutes. **What it means**: an order is missing, or may be. Nothing tries again.

1. Open [Order pipeline](http://localhost:3000/d/order-pipeline) and find the input in the table **Failed inputs** at the bottom. Look at all of the last 10 minutes: one more that failed just after the first can have raised no alert of its own.
2. Find the message in Zalo by its time, or ask the chef what they said. The table holds no words or names.
3. **Look in the order book first.** With the reason `result_unknown`, the order may be there. Add the order by hand only if it is not.
4. If the same reason comes back again and again, call the developer.

If the table is empty, the input failed while this stack was down: look in [the Assistant's own output](../../apps/assistant-v2/README.md#find-what-was-not-saved).

### Orders are waiting

**What is wrong**: an input has waited for more than 10 minutes, or the event queue could not be read for that long. **What it means**: the Assistant gets nothing done, or nothing can be put in the queue or taken from it. No order is lost yet.

1. Look at **Health**. Mend the part that is not working first: the [Message channel](#message-channel-stopped) or the [Assistant](#assistant-stopped).
2. If the **Event queue** or the **Order book** is not working, check the internet, then [Supabase's status](https://status.supabase.com). If both are fine and it is the queue, [see why the read fails](#read-the-event-queue). If the **Language model** is not working, check that Ollama runs.
3. If every part works, look at **Failed tries by cause**. A name that starts with `model.` means the language model: check that Ollama runs. One that starts with `order_book.` means Supabase. [What each cause means](../../apps/assistant-v2/README.md#numbers-for-monitoring).
4. If the same input fails again and again, the ones behind it wait too: call the developer.

The alert ends by itself when nothing has waited for 10 minutes any more.

### Not known

**What is wrong**: monitoring has no report about a part. The alert names it. **What it means**: the part may work or not. If it stops, no other alert will say so.

| Part | Do |
|---|---|
| Message channel | Start the reader, and check that [its address is set](../../apps/zalo-reader/README.md#telemetry) |
| Assistant | [Start it](../../apps/assistant-v2/README.md#run), and check that `OTEL_SDK_DISABLED` is not `true` |
| Event queue | [Set its address and key](#read-the-event-queue) |

The alert ends by itself a few minutes after the first report.

## Change the rules and alerts

- [rules/](rules/message-channel.yaml) decides whether a part works and which inputs failed. The dashboard and the alerts both read the result. Each file has tests beside it, in a file that ends in `.test.yaml`. CI runs them all, and so does this:

  ```bash
  docker compose run --rm --no-deps --entrypoint sh prometheus -c 'promtool test rules /etc/prometheus/rules/*.test.yaml'
  ```

  Add a new rule file to `rule_files` in [prometheus.yaml](prometheus.yaml).
- [alerting/](alerting/message-channel.yaml) holds each alert and its text, and [alerting/routing.yaml](alerting/routing.yaml) says where alerts go. Grafana shows them read-only.

After a change, load it with `docker compose restart prometheus grafana`. Grafana does not start when a file in `alerting/` is wrong: `docker compose logs grafana` says why.

## See the model calls

Open [AI Observability](http://localhost:3000/d/ai-observability) (folder **Bep** in Grafana). It shows model calls, errors, response times, tokens and tool calls, and lists recent calls with a link to each trace. Its **Live scores** row shows the share of runs with each outcome, counts the runs the guard blocked by reason, and lists the scores with a link to the run's trace. Any app shows up there when it sends:

- spans that follow the [OpenTelemetry GenAI conventions](https://opentelemetry.io/docs/specs/semconv/gen-ai/) (`gen_ai.*`). The Collector measures them as the metric `gen_ai.client.operation.duration`, so the app needs no metric code for calls, errors or response times.
- the token metric `gen_ai.client.token.usage`.
- for the scores, log events `gen_ai.evaluation.result` with a `gen_ai.evaluation.score.label`, the form [Pydantic Evals](https://github.com/pydantic/pydantic-ai/blob/main/docs/evals/online-evaluation.md) sends. The row reads them from Loki.

The totals are estimates. Prometheus works them out from samples taken every 10 seconds, so a total can be higher than the true count, mostly in the first minutes after the stack starts.

Metrics of all runs and copies of one app are added together. The totals start again from zero when the Collector restarts; Prometheus keeps the history.

To change the dashboard, edit [its JSON file](dashboards/ai-observability.json). Grafana shows it read-only. A bar gauge that reads Loki with an instant query must show all values (`reduceOptions.values: true`). Grafana's Loki plugin puts every series of that result in one table, a row each ([makeTableFrames.ts](https://github.com/grafana/grafana-loki-datasource/blob/v13.2.6/src/makeTableFrames.ts)), so otherwise the bar gauge shows only the last row.

## Look closer

In Grafana, open **Explore** and pick a store: Tempo for traces, Loki for logs, Prometheus for metrics. A trace links to its logs, and a log line links to its trace. A new trace takes about 30 seconds to show up in search; opening it by its ID works at once.

## Send to it

Apps send all three signals to one address with the [OpenTelemetry protocol](https://opentelemetry.io/docs/specs/otlp/) (OTLP): `http://localhost:4318` over HTTP, or `localhost:4317` over gRPC. These are the OpenTelemetry defaults, so an app that uses an OTLP exporter needs only its name:

```bash
OTEL_SERVICE_NAME=my-app
```

## What runs

The diagram shows where each signal goes. The blue box is the only address an app needs.

```mermaid
flowchart LR
  app["An app on your computer"]

  subgraph stack ["This stack, in Docker"]
    collector["Receives every signal<br/><small>otel-collector :4317, :4318</small>"]
    tempo[("Traces<br/><small>tempo</small>")]
    loki[("Logs<br/><small>loki</small>")]
    prometheus[("Metrics<br/><small>prometheus</small>")]
    grafana["Shows them all<br/><small>grafana :3000</small>"]
  end

  app -->|OTLP| collector
  collector --> tempo
  collector --> loki
  collector -->|metrics, read every 10 seconds| prometheus
  queue["Event Queue API<br/><small>in Supabase</small>"] -->|the queue's numbers,<br/>read every minute| prometheus
  tempo -->|request, error and latency<br/>metrics made from spans| prometheus
  grafana -->|reads| tempo
  grafana -->|reads| loki
  grafana -->|reads, also for the alerts| prometheus

  classDef key fill:#1d4ed8,stroke:#93c5fd,stroke-width:4px,color:#ffffff
  class collector key
```

Logs and traces are kept for 14 days, metrics for 35.
