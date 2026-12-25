# Local observability stack

Traces, logs and metrics of the apps you run on your own computer, in one Grafana. For developers only: it has no login, so it listens on `127.0.0.1` and must not run on a shared machine.

Two apps send to it: [assistant-v2](../../apps/assistant-v2/README.md#see-what-a-run-did), its traces, token counts, scores and log; and the [Zalo reader](../../apps/zalo-reader/README.md#telemetry), its traces, metrics and logs.

## Run

Needs Docker. From this folder:

```bash
docker compose up -d      # start, then open http://localhost:3000
docker compose down       # stop and keep the data
docker compose down -v    # stop and delete the data
```

## See whether orders get through

Open [Order pipeline](http://localhost:3000/d/order-pipeline) (folder **Bep** in Grafana). Read it from top to bottom, and stop when the first two rows are fine:

1. **Health**: do the Message channel and the Assistant work? Grey means that nothing was reported in 7 days.
2. **Outcomes**: how many inputs failed, and do messages come in and get handled?
3. **Diagnosis**: why tries failed, what the Assistant decided, and each failed input. Click its trace to see its steps.

It needs the log of the Assistant, which is sent by default, and the numbers and log of the Zalo reader, which are sent only [when its address is set](../../apps/zalo-reader/README.md#telemetry). Without that, the Message channel shows "Not known".

This is the first version. The event queue, the order book, the model, the time left and the alerts come with later [tasks](../../docs/specs/monitoring/3.tasks.md#slices). To change it, edit [its JSON file](dashboards/order-pipeline.json).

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
  tempo -->|request, error and latency<br/>metrics made from spans| prometheus
  grafana -->|reads| tempo
  grafana -->|reads| loki
  grafana -->|reads| prometheus

  classDef key fill:#1d4ed8,stroke:#93c5fd,stroke-width:4px,color:#ffffff
  class collector key
```

Logs and traces are kept for 14 days, metrics for 7.
