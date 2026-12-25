# ADR-0042: Prometheus reads the queue's depth from the Event Queue API

- Status: Accepted
- Date: 2026-12-25

## Context and problem statement

The [monitoring](../../specs/monitoring/1.requirements.md) dashboard must show how many inputs wait and how long the oldest has waited, also while the Assistant is stopped (monitoring 2.5). That is when the number matters most. The events wait in a table in Supabase. The Event Queue API answers a count (`GET /event-queue/depth`) but no age, and nothing that runs calls it. Who reads these numbers, and how?

## Decision drivers

- **The number must not depend on what it watches.** A stopped Assistant or Message channel must not hide the backlog.
- **Published contracts only.** No other context reads the queue's table (AGENTS.md, Principle 2).
- **A standard form**, with no program of our own to run.

## Considered options

| Option | Deciding reason |
|---|---|
| A. The Assistant asks for the depth and reports it | The number stops when the Assistant stops. It also adds a call to the loop, which [ADR-0031](0031-one-status-per-intent.md) removed |
| B. The OpenTelemetry Collector reads the table with SQL | It goes around the contract, and needs a database password on the shop's computer |
| **C. The Event Queue API answers `GET /event-queue/metrics` in the Prometheus text format, and Prometheus reads it** | **Chosen.** It depends on neither app, uses a published contract, and is how Prometheus normally collects numbers |

## Decision outcome

Option C.

- **The endpoint** is an additive change to the API contract. It answers, for the key's restaurant, the number of events and the time the oldest was stored, per queue. It covers the inboxes and their dead-letter queues, not the reply queues.
- **Prometheus sends the API key** in the `x-api-key` header, read from a file (`http_headers` in its [configuration](https://prometheus.io/docs/prometheus/latest/configuration/configuration/)). The key is one more integration key, so it can be revoked alone ([ADR-0005](0005-integrations-write-through-the-order-api.md)).
- **Errors** stay Problem Details (RFC 9457).

## Consequences

- Good: the backlog is seen while both apps are stopped.
- Good: Prometheus records whether each read worked (`up`). That is a check of the event queue that does not depend on the apps.
- Bad: keys have no scopes, so a key that only needs to read numbers can also take events from the queue and write orders. The file stays out of git, and only the user that Prometheus runs as may read it. In the image that is `nobody`, not the person who made the file. On Linux, a file only its maker can read would stop every read.
- Bad: two ways for numbers to reach Prometheus: the apps push through the Collector, and the queue is read directly.
- Bad: each read is one more function call to Supabase.
