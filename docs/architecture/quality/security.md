# Security (ISO/IEC 25010: security)

How the product keeps orders and chat private and refuses whoever may not act, for whoever changes access, keys, logs or data handling. Each capability's `1.requirements.md` lists the IDs that constrain it; the [25010 walk](README.md#the-25010-walk) shows them all.

Baseline: [OWASP ASVS 5.0](https://owasp.org/www-project-application-security-verification-standard/) Level 1 for the web app and the Edge Functions. Privacy: Vietnam's personal data protection rules (Decree 13/2023/ND-CP and the 2025 Personal Data Protection Law); the data are customers' display names, Zalo user ids and order messages.

## Threat model (STRIDE)

| Threat | Where | Mitigation | Requirement |
|---|---|---|---|
| Spoofing | Order and Voice Command APIs | API key per integration, stored hashed, revocable | Q-SEC-2 |
| Spoofing | Staff app | Supabase Auth; access from a restaurant membership that only the operator can create | Q-SEC-1 |
| Tampering | Order history | Lines immutable; writes only through `place_order_line()` and staff remote procedure calls (RPCs) | Q-SEC-5 |
| Tampering | Model answers steered by chat text (prompt injection) | Text is data; code checks every answer | Q-SEC-6 |
| Repudiation | Who changed an order | `source`, `created_by`, `delivered_by` on every line or order | Q-SEC-5 |
| Information disclosure | Logs, the web bundle, third parties | No content in logs; only the anon key in the bundle; chat understood locally unless the owner opts in to a hosted model | Q-SEC-3, Q-SEC-4, Q-SEC-7, Q-SEC-9 |
| Denial of service | Order API | Per-key rate limit (best effort) | order-ledger 8.3 |
| Information disclosure, tampering | One restaurant to another | `restaurant_id` on every row; Row Level Security (RLS) and every `security definer` function filter by `my_restaurant_id()`, the APIs by the key's restaurant; no default restaurant; a two-restaurant test of every table, function and key | Q-SEC-8 |
| Elevation of privilege | Staff to service role | `security definer` functions require a membership (`my_restaurant_id()`) and act only within it; browsers hold only `select` on the read model and the column grants of `voice_commands`, so no direct write or `truncate` | Q-SEC-1, Q-SEC-8 |

## Scenarios

| ID | Source | Stimulus | Environment | Response | Response measure | Capabilities | Verified by |
|---|---|---|---|---|---|---|---|
| Q-SEC-1 | A visitor who is not signed in, or a signed-in non-staff user | Reads or writes orders, lines or commands | Production | Row Level Security returns nothing and refuses writes; staff write only through RPCs | 0 rows for anon and non-staff; 0 direct writes to `order_lines` by staff | order-ledger, order-board, row-commands, walk-in, voice-commands, restaurants | pgTAP `supabase/tests/rls.sql`, `grants.sql`, `restaurants.sql`, `set_delivered.sql`, `order_commands_restaurant.sql`, `add_order_restaurant.sql`, `voice_commands_restaurant.sql`, `order_commands.sql` (R11), `voice_commands.sql` (W15), `add_order.sql` |
| Q-SEC-2 | An integration | Calls an API with a missing, unknown or revoked key | Production | `401`, nothing stored; keys are stored as SHA-256 only | The next call after revocation fails | order-ledger, voice-commands, zalo-intake, restaurants | `functions/_shared/auth.ts`; review of `api_keys` grants |
| Q-SEC-3 | Anyone | Downloads the web app | Production | The bundle holds no secret but the public anon key; the service role key and API keys exist only in Supabase secrets and the Assistant's `.env` | 0 secrets in `apps/web/dist` | order-board | CI builds from repository variables only; review |
| Q-SEC-4 | An operator or a log platform | Reads any log | Production | Logs hold ids, codes, statuses, latencies and trace ids, never a message, transcript, note, customer name or key | 0 occurrences | order-ledger, voice-commands, zalo-intake, restaurants | `functions/_shared/trace_test.ts`; Assistant `test_main.py` (redaction), `test_worker.py` (VC-12) |
| Q-SEC-5 | Anyone, the service role included | Updates a stored order line | Any | The database refuses | 0 changed lines | order-ledger, row-commands | pgTAP V13, R13 |
| Q-SEC-6 | A chat message or a transcript | Contains instructions or the model's reply words | Production | The model is not called, or its answer is refused by code checks; nothing is stored | 0 orders from injected text in the fixture sets | zalo-intake, voice-commands | `test_extractor.py` (injection), `test_understanding.py`; fixture sets |
| Q-SEC-7 | A customer's chat or the chef's voice | Is processed | Production | By default chat text and the chef's commands are understood by the model on the shop's computer and sent only to the shop's order book (hosted model: Q-SEC-9); the chef's audio goes only to the browser's speech service (Google or Apple) | No other third party, except the hosted model provider for a use whose owner opted in (Q-SEC-9) | zalo-intake, voice-commands, row-commands, walk-in | Design review ([ADR-0008](../decisions/0008-speech-to-text-in-the-browser.md), [ADR-0009](../decisions/0009-local-language-model-checked-by-code.md), [ADR-0017](../decisions/0017-order-extractor-model-is-configurable.md), [ADR-0018](../decisions/0018-one-model-adapter-for-every-use-of-the-model.md)) |
| Q-SEC-8 | A member or integration of one restaurant | Reads or changes another restaurant's data | Production, several restaurants | Nothing is returned or changed | 0 rows and 0 changes across restaurants, for every table, function and key | restaurants, order-ledger, order-board, row-commands, walk-in, voice-commands | pgTAP `supabase/tests/isolation.sql`, and each capability's `*_restaurant*.sql`; Deno `auth_test.ts`, `place_test.ts`, `store_test.ts` |
| Q-SEC-9 | A customer's Zalo message, or the chef's transcript | Is understood by the hosted model provider | The owner set the provider of that use to hosted | Only the message text and the day it was written (Zalo), or only the transcript (voice), are sent, over HTTPS; the token is never logged | 0 sender names or ids in a request; 0 customer lists in a voice request; 0 token occurrences in logs | zalo-intake, voice-commands | Code and unit tests done (zalo-intake task 12, voice-commands task 10); live check planned (zalo-intake task 15, voice-commands task 10): contract tests of the model adapter; unit tests on the request body and on log redaction; the owner's notice to customers ([R-9](../risks.md)) |
