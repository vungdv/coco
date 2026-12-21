# Local observability stack

Traces, logs and metrics of the apps you run on your own computer, in one Grafana. For developers only: it has no login, so it listens on `127.0.0.1` and must not run on a shared machine.

So far one app sends to it: [assistant-v2](../../apps/assistant-v2/README.md#see-what-a-run-did), its traces and token metrics.

## Run

Needs Docker. From this folder:

```bash
docker compose up -d      # start, then open http://localhost:3000
docker compose down       # stop and keep the data
docker compose down -v    # stop and delete the data
```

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
  collector --> prometheus
  tempo -->|request, error and latency<br/>metrics made from spans| prometheus
  grafana -->|reads| tempo
  grafana -->|reads| loki
  grafana -->|reads| prometheus

  classDef key fill:#1d4ed8,stroke:#93c5fd,stroke-width:4px,color:#ffffff
  class collector key
```

Each store keeps 7 days of data.
