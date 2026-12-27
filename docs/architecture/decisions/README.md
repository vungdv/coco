# Architecture decisions

arc42 §9, for whoever needs to know why the system is built as it is. One architecture decision record (ADR) per decision, in [MADR](https://adr.github.io/madr/) format. ADRs are immutable: supersede one with a new ADR and change only the old one's Status line.

| ADR | Decision | Status |
|---|---|---|
| [0001](0001-record-architecture-decisions.md) | Record architecture decisions | Accepted |
| [0002](0002-supabase-backend-and-static-web.md) | Supabase as the backend, a static web app on GitHub Pages | Accepted |
| [0003](0003-orders-as-an-append-only-ledger.md) | Orders as an append-only ledger of immutable lines | Accepted |
| [0004](0004-customer-key.md) | A customer is the caller's customer id, or the normalised name | Accepted |
| [0005](0005-integrations-write-through-the-order-api.md) | Integrations write through the Order API with an API key and a body idempotency key | Accepted |
| [0006](0006-staff-app-uses-postgrest-and-rpcs.md) | The staff app reads through PostgREST and writes through staff RPCs | Accepted |
| [0007](0007-voice-commands-go-through-a-queue-and-the-assistant.md) | Spoken commands go through a queue and the Assistant | Accepted; queue superseded by 0026 |
| [0008](0008-speech-to-text-in-the-browser.md) | Speech to text runs in the browser | Accepted |
| [0009](0009-local-language-model-checked-by-code.md) | A local language model understands messages; code checks every answer | Accepted; amended by 0017 and 0018; its "one answer, no tools" rule is superseded by 0019 only for an intent that passes the gates for tools |
| [0010](0010-assistant-as-mediator-with-a-separate-voice-worker.md) | The Assistant is a mediator; voice runs its own worker | Superseded by 0019 |
| [0011](0011-read-zalo-through-zalo-web.md) | Read the Zalo group through Zalo Web, read only | Accepted |
| [0012](0012-monorepo.md) | One repository for the whole product | Accepted |
| [0013](0013-living-specs-per-capability.md) | Living specs per capability replace versioned spec files | Accepted |
| [0014](0014-structured-staff-commands-skip-the-assistant.md) | Structured staff commands go straight to the ledger | Accepted |
| [0015](0015-delete-is-separate-from-cancel.md) | Delete is a soft delete, separate from cancel | Accepted |
| [0016](0016-multi-tenant-in-one-database.md) | Several restaurants share one database, separated by `restaurant_id` and Row Level Security | Accepted |
| [0017](0017-order-extractor-model-is-configurable.md) | The order extractor's model is a setting: local Ollama or Cloudflare Workers AI | Accepted; its voice clause is superseded by 0018 |
| [0018](0018-one-model-adapter-for-every-use-of-the-model.md) | One model adapter serves every use of the language model, routed per use | Accepted; amended by 0019 and 0034 |
| [0019](0019-order-assistant-reads-an-internal-message-queue.md) | One Order Assistant reads an internal message queue; channels such as Zalo and voice commands feed it | Accepted; amended by 0021, 0023 and 0024 |
| [0020](0020-one-name-per-idea-and-one-job-per-module-in-the-assistant.md) | One name per idea, and one job per module, in the Assistant's code | Accepted; amended by 0034 |
| [0021](0021-intake-queue-is-a-generic-event-queue.md) | Apply event-driven architecture to the Assistant | Accepted; amended by 0022, 0023, 0024, 0025, 0026 and 0030 |
| [0022](0022-voice-is-always-on.md) | Voice is always on in the Assistant | Accepted |
| [0023](0023-the-queue-is-a-standard-queue-and-the-worker-owns-its-state.md) | The queue is a standard queue, and the worker owns its state | Accepted; amended by 0025 and 0041 |
| [0024](0024-the-readers-state-travels-in-the-queue.md) | The reader's state travels in the queue | Superseded by 0029 (the Assistant's side) and 0038 (the reader's side) |
| [0025](0025-a-delivery-carries-no-receipt.md) | A delivery carries no receipt | Accepted |
| [0026](0026-the-event-queue-lives-in-supabase-and-voice-uses-it.md) | The event queue lives in Supabase, and voice commands use it | Accepted; amended by 0030 |
| [0027](0027-the-zalo-reader-runs-as-its-own-app.md) | The Zalo reader runs as its own app | Accepted; amended by 0029, 0035 and 0038 |
| [0028](0028-the-assistant-runs-on-one-thread.md) | The Assistant runs on one thread | Accepted; amended by 0029 and 0033 |
| [0029](0029-the-assistant-does-not-follow-the-zalo-reader.md) | The Assistant does not follow the Zalo reader's state | Accepted; amended by 0031 |
| [0030](0030-the-assistant-keeps-no-journal.md) | The Assistant keeps no journal: the log is the only record of an input that made no order | Accepted |
| [0031](0031-one-status-per-intent.md) | One status per intent, and the status line does not ask the queue | Accepted; amended by 0032 |
| [0032](0032-the-start-logs-what-was-wired-and-what-answers.md) | The start logs what was wired and which systems answer | Accepted; amended by 0033 |
| [0033](0033-the-assistant-answers-liveness-and-readiness.md) | The Assistant answers liveness and readiness over HTTP | Accepted |
| [0034](0034-an-intent-asks-the-model-through-a-neutral-contract.md) | An intent asks the model through a provider-neutral contract | Accepted |
| [0035](0035-the-zalo-reader-talks-to-the-event-queue-only.md) | The Zalo reader talks to the event queue only | Accepted; amended by 0038 |
| [0036](0036-the-zalo-login-qr-is-a-latest-value-in-supabase.md) | The Zalo login QR code is a latest value in Supabase | Proposed |
| [0037](0037-pydantic-evals-grades-the-redesigned-assistant.md) | Pydantic Evals grades the redesigned assistant | Accepted |
| [0038](0038-the-zalo-reader-publishes-only-messages.md) | The Zalo reader publishes only messages | Accepted |
| [0039](0039-assistant-v2-reads-a-message-with-the-customers-open-orders.md) | Assistant v2 reads a Zalo message with the customer's open orders, as the Order API answers them at the message's time | Accepted |
| [0040](0040-the-shop-runs-assistant-v2-before-its-resilience-step.md) | The shop runs assistant v2 before its resilience step, and the first assistant is retired | Accepted |
| [0041](0041-the-worker-settles-each-event-with-an-amqp-outcome.md) | The worker settles each event with an AMQP outcome, and the queue counts failed deliveries | Accepted; amends 0023 |
| [0042](0042-prometheus-reads-queue-depth-from-the-event-queue-api.md) | Prometheus reads the queue's depth from the Event Queue API | Accepted |
| [0043](0043-the-correction-review-reads-orders-as-staff.md) | The review of corrected orders reads them as a signed-in member of staff | Accepted |
