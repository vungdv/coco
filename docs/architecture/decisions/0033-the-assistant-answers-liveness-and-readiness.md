# ADR-0033: The Assistant answers liveness and readiness over HTTP

- Status: Accepted
- Date: 2026-12-19
- Amends: [ADR-0028](0028-the-assistant-runs-on-one-thread.md) (the process has no second thread), [ADR-0032](0032-the-start-logs-what-was-wired-and-what-answers.md) (the systems are checked only at the start)

## Context and problem statement

The Assistant is a worker: it takes events from the queue and serves no requests. Whether it works can be read only in its log. A program that watches it, such as an uptime monitor or a supervisor that restarts a hung process, has nothing to ask. Two questions need two answers, because they call for different actions:

- **Alive?** If not, a restart helps.
- **Ready?** If not, something it depends on is down, and a restart does not help.

## Decision drivers

- **Standard form**: a monitor or supervisor works with it as it is.
- **An outage elsewhere never causes a restart.**
- **The events stay on one thread** (ADR-0028).

## Considered options

| Option | Deciding reason |
|---|---|
| 1. A heartbeat file that the loop touches | No port and no thread, but only a script can read it, and it does not say why the Assistant is not ready |
| **2. A small HTTP server with `/livez` and `/readyz`** | **Chosen**: the form that Kubernetes and uptime monitors expect |
| 3. One `/health` for both | An outage would look like a hang, and cause restarts that fix nothing |

## Decision outcome

Option 2.

- **`GET /livez`** answers 200 while the loop makes progress, else 503. The runner notes the time at each step and during each wait. The loop hangs when that is older than the longest honest step, which is worked out from the timeouts.
- **`GET /readyz`** answers 200 when the Assistant is alive, takes events, and every system of ADR-0032 answers, else 503. The answers are kept for 10 seconds.
- **Readiness informs, and steers nothing.** No traffic is sent to a worker, so there is none to hold back. When a system is down, the runner waits and retries as before.
- **The server has its own threads, which only read.** Events are still handled on the main thread alone.
- **It listens on this computer only**, on `HEALTH_PORT`. The answer holds no secret and no customer data.
- **A port that is taken on this address stops the start**, and the message names the setting.

## Consequences

- Good: a hang can be told from an outage, and a monitor can alert on either ([TD-5](../risks.md)).
- Good: a second Assistant started by mistake on the same computer stops at once.
- Bad: the longest honest step is an estimate. A connection to Supabase may take 5 seconds for each address of its host, but no timeout limits the name lookup. A very slow lookup, or a host with very many silent addresses, can still look like a hang ([numbers](../../specs/order-intake/2.design.md#health-check)).
- Bad: on macOS, the start does not notice a program that uses the port on all addresses.
- Bad: nothing asks yet. Until a monitor or supervisor is set up, the owner asks by hand.
- Bad: `/readyz` does not see a hosted model's wrong name (ADR-0032). The `pipeline_state` log line does.
- Bad: to run in a container, the address must become a setting, because the probe comes from outside.
