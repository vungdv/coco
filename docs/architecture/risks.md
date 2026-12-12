# Risks and technical debt

arc42 §11, for whoever plans work across capabilities. A risk may happen; technical debt is a known gap against the [quality requirements](quality/README.md) or [AGENTS.md](../../AGENTS.md). Each item stays here until it is met or accepted for good.

## Risks

| ID | Risk | Likelihood, impact | Mitigation | Owner |
|---|---|---|---|---|
| R-1 | Zalo changes its web page, and the Assistant can no longer read messages or find the group. The search result selector was never verified on live Zalo Web. | Medium, high | All selectors in `selectors.json`; `SELECTOR_DRIFT` and `CHAT_NOT_FOUND` are shown and logged; nothing is acked while it lasts, so nothing is lost. Verify the search result selector (zalo-intake task 11). | Developer |
| R-2 | Automating Zalo Web breaks Zalo's terms and the account is restricted. | Low, high | Read only, never sends, reads every 2 s ([ADR-0011](decisions/0011-read-zalo-through-zalo-web.md)). Accepted by the owner. | Owner |
| R-3 | The model misreads a message: a wrong number, op or day. | Medium, medium | The day comes from code; op words, numbers and names are checked in code ([ADR-0009](decisions/0009-local-language-model-checked-by-code.md)); 99 % and 0 wrong actions on the fixture sets; unsaved messages are in the audit log. Set a pass mark from real chat data. | Developer |
| R-4 | The shop's computer is off, asleep or offline: Zalo orders wait and spoken commands show "Trợ lý chưa nhận". | Medium, medium | Nothing is lost (Q-REL-1, Q-REL-3); the walk-in form and row commands work without the Assistant ([ADR-0014](decisions/0014-structured-staff-commands-skip-the-assistant.md)). | Owner |
| R-5 | Zalo backfill and spoken commands share one local model, so a command waits behind a backfill. | Medium, low | Not measured (voice-commands task 7). If too slow: more local parallelism, a smaller model for voice, or route voice to the hosted model (`VOICE_LLM_PROVIDER`, [ADR-0018](decisions/0018-one-model-adapter-for-every-use-of-the-model.md)). | Developer |
| R-6 | A lasting failure (revoked key, the local model provider stopped) holds the Zalo queue until the owner looks at the status line. | Medium, medium | Pipeline state on the console, an ERROR log every 60 s, nothing acked. A push alert is the fix (TD-5). | Owner |
| R-7 | Speech recognition and touch gestures were tested only with a fake recogniser and in a desktop browser; real phones in a noisy kitchen may do worse. | Medium, medium | Strict matching turns a mishearing into a failure, not a wrong order. Check on Chrome Android and iOS Safari (voice-commands task 6, row-commands task 5, walk-in task 3). | Developer |
| R-8 | With several restaurants ([ADR-0016](decisions/0016-multi-tenant-in-one-database.md)), the operator holds other businesses' customer data, with duties under the data protection rules that were not assessed. | High, high | Assess the duties and agree them with each restaurant before the second one joins. | Owner |
| R-9 | With the hosted model provider, customers' message text (and, if voice is routed there too, the chef's transcripts, which can name customers) goes to a third party abroad, without their notice or consent (duties as in R-8); the hosted model's accuracy, latency against the 20 s timeout, cost and quota are not measured; an internet outage stops Zalo intake. | Medium, high | The local provider stays the default ([ADR-0017](decisions/0017-order-extractor-model-is-configurable.md)); the owner tells customers first; only text and day are sent (Q-SEC-9); code checks apply to both providers; a quota or outage holds the queue and loses nothing (Q-REL-3). Measure before relying on it (zalo-intake task 15; gaps in [LLM routing](llm-routing.md#5-gaps)). | Owner |

## Technical debt

| ID | Debt | Principle | Plan |
|---|---|---|---|
| TD-1 | Tests and code comments cite the IDs of the retired versioned specs (`V5`, `R14`, `AC-4`, "spec v3 E7"), not the capability IDs. | WRITING-RULES §3, Q-MNT-4 | Each criterion lists its old ID ("was v2 V5"). Rename a test to the new ID when it is next touched. |
| TD-2 | The Assistant's voice worker imports helpers of the Zalo extractor: `order_extractor.day_words` (`plain`, `resolve`), `order_extractor.llm` (`chat_json`, `LlmInvalid`, `LlmTimeout`, `LlmUnavailable`; the hosted-model client uses the same module and follows the facade) and `order_extractor.extractor.REPLY_WORDS`. | AGENTS.md P2.2 (boundary isolation) | Move the model clients into `shared/model_adapter/` ([ADR-0018](decisions/0018-one-model-adapter-for-every-use-of-the-model.md), zalo-intake task 12, voice-commands task 10), and the Vietnamese text helpers into `shared/` too, and keep `order_extractor` re-exporting them (a facade, AGENTS.md P3.3). |
| TD-3 | The Order API's idempotency key is `(source, external_id)` in the body, not an `Idempotency-Key` header. | AGENTS.md P1.1 | Kept on purpose ([ADR-0005](decisions/0005-integrations-write-through-the-order-api.md)). Accept the header as an alias if a third-party caller arrives. |
| TD-4 | Staff RPC transport errors are PostgREST JSON, not RFC 9457 Problem Details. | AGENTS.md P1.1 | Accepted while the only caller is our own web app ([ADR-0006](decisions/0006-staff-app-uses-postgrest-and-rpcs.md)). |
| TD-5 | No metrics are exported (OTLP or Prometheus) and nothing alerts on the SLOs or on a lasting pipeline failure. | AGENTS.md P3.1, Q-MNT-1, reliability SLOs | Export invocations, latency and errors from the Edge Functions and the Assistant; alert the owner's phone on a pipeline state other than OK for 10 minutes. |
| TD-6 | Mobile quality checks are manual: Lighthouse, axe and viewport screenshots are not in CI. | Q-PERF-1, Q-INT-1, Q-INT-3 | order-board task 12. |
| TD-7 | The v1 compatibility functions `quantity(orders)`, `message(orders)`, `placed_at(orders)` are still in the database. | Q-MNT-2 | Drop them in a forward-only migration (order-ledger task 7). |
| TD-8 | The Assistant's end-to-end test has no voice queue stand-in; the voice fixture set is not split 70/30 into few-shot and test. | Q-MNT-3 | voice-commands task 8. |
| TD-10 | The Assistant's Zalo pipeline sends no `traceparent` and its logs carry no `trace_id`; logs are key=value text, not JSON. | AGENTS.md P3.1 | Start a trace per message in the Coordinator, send it with the Order API call, and add a JSON log formatter. |
| TD-11 | The API rate limit is counted per Edge Function isolate, so it is best effort. | order-ledger 8.3 | Acceptable for one shop; move to a database counter if abuse appears. |

Met and removed: TD-9 (Edge Functions were deployed by hand), met on 2026-12-09 when the deploy workflow began deploying them ([restaurants](../specs/restaurants/3.tasks.md) task 1). A removed ID is never reused.
