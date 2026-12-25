# Maintainability (ISO/IEC 25010: maintainability, including observability)

How easily a developer follows, changes and checks the system, for whoever works on any capability. Each capability's `1.requirements.md` lists the IDs that constrain it; the [25010 walk](README.md#the-25010-walk) shows them all.

Baseline: [OpenTelemetry](https://opentelemetry.io/docs/specs/otel/) and [W3C Trace Context](https://www.w3.org/TR/trace-context/); [AGENTS.md](../../../AGENTS.md) P2 and P3.

## Scenarios

| ID | Source | Stimulus | Environment | Response | Response measure | Capabilities | Verified by |
|---|---|---|---|---|---|---|---|
| Q-MNT-1 | A developer | Follows one request across systems | Production logs | Every external entrypoint accepts `traceparent` (or starts a trace) and writes one structured log line per request with `trace_id` and `span_id` | Order API and Event Queue API: done; the Assistant: done, one trace and one JSON log line per input; metrics export: not yet (risks TD-5) | order-ledger, voice-commands, preorder, monitoring | `functions/_shared/trace_test.ts`; assistant v2 `tests/telemetry/test_log.py` |
| Q-MNT-2 | A developer | Changes one capability | Any | The change stays inside its bounded context; other capabilities are reached only through published contracts (Order API, Event Queue API, `place_order_line`, the read model) | 0 imports or table writes across contexts | all | Review; inside the Assistant, `tests/order_assistant/test_intents.py` holds the dependency direction between channels, the Order Assistant and the intents |
| Q-MNT-3 | A pull request | Changes code | CI | Each changed app's checks run: web lint, tests, build, size; Edge Function tests; pgTAP on a fresh database; ruff, mypy and pytest for each Python app; `promtool` tests of the monitoring rules | 100 % of PRs; no Assistant function has a cyclomatic complexity (the number of paths through it) above 12 | all | `.github/workflows/ci.yml`. The complexity limit is the Assistant's fitness function: ruff's `C901` rule with `max-complexity = 12` in `apps/assistant/pyproject.toml`, so `ruff check` fails on a more complex function ([ADR-0020](../decisions/0020-one-name-per-idea-and-one-job-per-module-in-the-assistant.md#4-local-cleanups)) |
| Q-MNT-4 | A developer | Looks for the test of a criterion | Any | Tests name the criterion they verify | Today through the "was" IDs in each `1.requirements.md` (risks TD-1) | all | Review |
