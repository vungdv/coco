# Architecture

The architecture view of Bếp Phương Bắc, in [arc42](https://arc42.org/) order, for whoever works across capabilities. Decisions are architecture decision records (ADRs); diagrams follow the [C4 model](https://c4model.com/). For what the product does and for whom, start with the [big picture](../specs/README.md). How these docs are written: [WRITING-RULES.md](../WRITING-RULES.md). Engineering principles: [AGENTS.md](../../AGENTS.md).

## 1. Introduction and goals

The product turns pre-orders from a Zalo group, and the chef's spoken and typed commands, into one order book that staff read and tick on their phones. Goals: [big picture §2](../specs/README.md#2-goals).

Top quality goals, in order:

1. **Reliability**: no order lost or doubled, whatever is down ([Q-REL-1](quality/reliability.md), [Q-REL-2](quality/reliability.md)).
2. **Privacy and security**: chat text and spoken commands are understood at the shop, by the local model ([ADR-0009](decisions/0009-local-language-model-checked-by-code.md)); only staff see orders ([Q-SEC-1](quality/security.md), [Q-SEC-7](quality/security.md)).
3. **Interaction**: usable one-handed, on a phone, on a weak connection ([Q-INT-1](quality/interaction.md) to [Q-INT-7](quality/interaction.md), [Q-PERF-1](quality/performance.md)).

Stakeholders: the operator (runs the product, sets up restaurants, staff and keys), the shop owner (runs the Assistant, owns the restaurant's data), the chef and staff (daily users), customers (write in Zalo; their data is processed), the developer.

## 2. Constraints

- A very small budget: hosted Supabase and GitHub Pages, no server to run ([ADR-0002](decisions/0002-supabase-backend-and-static-web.md)).
- Zalo has no API for a personal group: read it through Zalo Web ([ADR-0011](decisions/0011-read-zalo-through-zalo-web.md)).
- Chat content is personal data: by default understood by a local model ([ADR-0009](decisions/0009-local-language-model-checked-by-code.md)); the owner may route Zalo messages or voice commands to a hosted model ([ADR-0017](decisions/0017-order-extractor-model-is-configurable.md), [ADR-0018](decisions/0018-one-model-adapter-for-every-use-of-the-model.md)).
- The day of an order is a date in `Asia/Ho_Chi_Minh`.
- The web app is static, under a sub-path, holding only the public anon key.
- [AGENTS.md](../../AGENTS.md): standard protocols (HTTP semantics, RFC 9457, OpenAPI, W3C Trace Context, OAuth/JWT), bounded contexts with published contracts, vertical slices, tests for every change.

## 3. Context and scope

Who and what the product talks to (C4 level 1, system context). People are stick figures, the product is dark blue, and grey dashed boxes are systems outside this repo.

```mermaid
usecase-beta
direction LR
actor customer("Customer"):::human
actor staff("Chef and staff"):::human
actor owner("Shop owner"):::human
actor operator("Operator"):::human

systemBoundary hereBox["Built in this repo"]:::hereGroup
  product["`Bếp Phương Bắc order book
*apps/, supabase/*`"]:::key
end

systemBoundary outsideBox["Outside this repo"]:::outsideGroup
  zalo["`Zalo
*group chat*`"]:::outside
  speech["`Speech service
*Google, Apple via the browser*`"]:::outside
  supa["`Hosting: Supabase
*Postgres, Auth, Realtime, Edge runtime*`"]:::outside
  pages["`Hosting: GitHub
*Pages, Actions*`"]:::outside
end

customer -- "writes pre-orders" --> zalo
product -- "reads the group" --> zalo
staff -- "uses on a phone" --> product
owner -- "runs the Assistant" --> product
operator -- "creates restaurants, staff and keys" --> product
product -- "audio of the chef" --> speech
product --> supa
product --> pages

classDef human fill:#fff4d6,stroke:#c98a00
classDef key fill:#2f6fcf,stroke:#163d7a,stroke-width:3px,color:#ffffff
classDef outside fill:#f3f3f3,stroke:#888888,stroke-dasharray:5 5,color:#333333
classDef hereGroup fill:none,stroke:#2f6fcf
classDef outsideGroup fill:none,stroke:#999999,stroke-dasharray:5 5
```

## 4. Solution strategy

- **One order book, many writers.** An append-only ledger with one write function, `place_order_line()`, and an idempotency key on every line ([ADR-0003](decisions/0003-orders-as-an-append-only-ledger.md)). Every path in (Zalo, voice, row commands, walk-in) is a different capability that writes through a published contract.
- **Free text goes to the Assistant; structured commands go straight to the ledger** ([ADR-0007](decisions/0007-voice-commands-go-through-a-queue-and-the-assistant.md), [ADR-0014](decisions/0014-structured-staff-commands-skip-the-assistant.md)).
- **A model proposes, code decides** ([ADR-0009](decisions/0009-local-language-model-checked-by-code.md)).
- **Fail visibly, never silently**: hold and retry what cannot work yet, record what will never work, and show the state ([Q-REL-3](quality/reliability.md)).
- **Platform features over custom code**: Supabase Auth and Row Level Security (RLS) for access, Realtime for live updates, PostgREST for staff reads and remote procedure calls (RPCs) ([ADR-0006](decisions/0006-staff-app-uses-postgrest-and-rpcs.md)).

## 5. Building block view

The deployables and how they talk (C4 level 2, containers). Blue boxes are built in this repo, the dark blue box is the order book every writer goes through, grey dashed boxes run outside it, and the dotted arrow is a Realtime event.

```mermaid
usecase-beta
direction LR
actor customer("Customer"):::human
actor staff("Chef and staff"):::human

systemBoundary svcBox["Services (shop's computer)"]:::hereGroup
  ch["`Message channel
*apps/zalo-reader, Python: Playwright*`"]:::here
  asst["`Assistant
*apps/assistant-v2, Python: Zalo messages, spoken commands*`"]:::here
end

systemBoundary webBox["apps/web (GitHub Pages)"]:::hereGroup
  web["`Staff web app
*Vue 3*`"]:::here
end

systemBoundary supaBox["supabase/ (hosted Supabase)"]:::hereGroup
  orderapi["`Order API
*functions/orders*`"]:::here
  queueapi["`Event Queue API
*functions/event-queue*`"]:::here
  db["`Postgres: ledger, queue, staff RPCs, RLS
*migrations/*`"]:::key
end

systemBoundary outsideBox["Outside this repo"]:::outsideGroup
  zaloweb["Zalo Web in Chrome"]:::outside
  platform["PostgREST, Realtime, Auth"]:::outside
  llm["`Language model
*local: Ollama*`"]:::outside
end

customer -- "messages the shop" --> zaloweb
ch -- "reads" --> zaloweb
ch -- "publish, x-api-key" --> queueapi
asst -- "consume, ack, x-api-key" --> queueapi
asst -- "Pydantic AI" --> llm
asst -- "GET and POST /orders, x-api-key" --> orderapi
orderapi --> db
queueapi --> db
staff --> web
web -- "reads, RPCs, commands, staff JWT" --> platform
platform --> db
db live@-- "Realtime" --> web

classDef human fill:#fff4d6,stroke:#c98a00
classDef here fill:#e3f0ff,stroke:#2f6fcf,color:#0b2a5c
classDef key fill:#2f6fcf,stroke:#163d7a,stroke-width:3px,color:#ffffff
classDef outside fill:#f3f3f3,stroke:#888888,stroke-dasharray:5 5,color:#333333
classDef hereGroup fill:none,stroke:#2f6fcf
classDef outsideGroup fill:none,stroke:#999999,stroke-dasharray:5 5
classDef dotted stroke-dasharray:3 3
class live dotted
```

| Container | Folder | Capabilities | Contracts it publishes |
|---|---|---|---|
| Staff web app | [`apps/web`](../../apps/web) | [order-board](../specs/order-board/2.design.md), [row-commands](../specs/row-commands/2.design.md), [walk-in](../specs/walk-in/2.design.md), [voice-commands](../specs/voice-commands/2.design.md) (talk bar) | none |
| Database | [`supabase/migrations`](../../supabase/migrations) | [order-ledger](../specs/order-ledger/2.design.md), [restaurants](../specs/restaurants/2.design.md), and the staff RPCs and queue of the capabilities above | `place_order_line()`; `my_restaurant_id()`; staff RPCs `set_delivered`, `apply_order_command`, `add_order`; read model `orders` + `order_lines` |
| Order API | [`supabase/functions/orders`](../../supabase/functions/orders) | order-ledger; the key check of restaurants | [openapi.yaml](../../supabase/functions/orders/openapi.yaml) |
| Event Queue API | [`supabase/functions/event-queue`](../../supabase/functions/event-queue) | order-assistant (the queue); the key check of restaurants | [openapi.yaml](../../supabase/functions/event-queue/openapi.yaml) |
| Message channel | [`apps/zalo-reader`](../../apps/zalo-reader) | [preorder](../specs/preorder/2.design.md) (the Zalo reader), [order-intake](../specs/order-intake/2.design.md) (the event it publishes) | The `intake.zalo.message.v1` [schema](../../apps/zalo-reader/contracts/intake.zalo.message.v1.schema.json); publishes to the Event Queue API |
| Assistant | [`apps/assistant-v2`](../../apps/assistant-v2) ([ADR-0040](decisions/0040-the-shop-runs-assistant-v2-before-its-resilience-step.md)); the first assistant, [`apps/assistant`](../../apps/assistant), is retired and runs nowhere | [order-assistant](../specs/order-assistant/2.design.md) (the Assistant), [preorder](../specs/preorder/2.design.md) (Zalo messages), [voice-commands](../specs/voice-commands/2.design.md) (spoken commands) | none; consumes the Event Queue API and calls the Order API |

Inside each container, modules follow the capability boundaries; each capability's `2.design.md` has its component view.

## 6. Runtime view

Key scenarios, each drawn in its capability's design:

- A Zalo message becomes an order line: [order-intake design](../specs/order-intake/2.design.md#components) (into the queue and out), [Order Assistant design](../specs/order-assistant/2.design.md#2-one-event-from-the-queue-to-the-order-book) (one event), [preorder design](../specs/preorder/2.design.md#order-rules) (what becomes of it).
- A spoken command, from the talk bar to the result bar: [voice-commands design](../specs/voice-commands/2.design.md#components).
- A row command or a walk-in, straight to the ledger: [row-commands design](../specs/row-commands/2.design.md#contracts), [walk-in design](../specs/walk-in/2.design.md#contracts).
- Every write, with its lock and line math: [order-ledger design](../specs/order-ledger/2.design.md#line-math).

## 7. Deployment view

| Node | What runs | How it is deployed |
|---|---|---|
| GitHub Pages | `apps/web/dist` at `https://vungdv.github.io/coco/` | `.github/workflows/deploy.yml` on push to `main` (web, migration or function changes): build, `supabase db push`, `supabase functions deploy`, then publish. The web never goes live before its schema and functions. |
| Supabase (hosted, region ap-southeast-1) | Postgres, Auth, Realtime, PostgREST, Edge Functions `orders`, `event-queue`, `zalo-login` | Migrations and functions by the deploy workflow (`SUPABASE_DB_URL` and `SUPABASE_ACCESS_TOKEN` secrets, `SUPABASE_PROJECT_REF` variable). |
| The shop's computer (Mac or Linux) | Two services: the Message channel (`apps/zalo-reader`) with Chrome and Zalo Web, and the Assistant (`apps/assistant-v2`) with Ollama and its model ([LLM routing](llm-routing.md)). Optionally the [local observability stack](../../local/obs/README.md) in Docker, which receives the Assistant's traces and scores. | Each app is started and stopped on its own, in its own terminal: the Message channel with its `start.sh`, `.env` and `data/` (the Zalo login); the Assistant with `uv run assistant` and its settings in the environment. Each has its own API key ([ADR-0027](decisions/0027-the-zalo-reader-runs-as-its-own-app.md)). |

Checks before merge: `.github/workflows/ci.yml` runs each changed app's tests ([Q-MNT-3](quality/maintainability.md)).

## 8. Cross-cutting concepts

- **Identity and access**: staff sign in with Supabase Auth (email and password; a JSON Web Token, JWT, on each request). Staff access is membership of a restaurant, set by the operator and read on every request through `my_restaurant_id()` ([ADR-0016](decisions/0016-multi-tenant-in-one-database.md)). Integrations use an API key per integration, stored hashed, that acts for one restaurant ([ADR-0005](decisions/0005-integrations-write-through-the-order-api.md)).
- **Tenancy**: several restaurants share one database ([ADR-0016](decisions/0016-multi-tenant-in-one-database.md)). Every row of restaurant data has a required `restaurant_id`. Row Level Security on every table filters reads by `my_restaurant_id()`; every `security definer` function and the ledger find, lock and write within the caller's restaurant, or the key's. Nothing assumes a restaurant. `supabase/tests/isolation.sql` checks every table, function and key across two restaurants ([Q-SEC-8](quality/security.md)).
- **Idempotency**: every line has `(source, external_id)`: the Zalo message key, the voice command id, or a staff command id made by the browser. A replay stores nothing; other content with the same key is a conflict.
- **Time**: days are `Asia/Ho_Chi_Minh` dates; times are RFC 3339 with an offset; the Assistant resolves day words from the message's created date, never the clock.
- **Errors**: HTTP APIs answer RFC 9457 Problem Details with an `error` code; staff RPCs answer a `status` in the body.
- **Observability**: W3C Trace Context at every HTTP entrypoint and on every event in the queue; one JSON log line per request; the Assistant's traces, token metrics and scores over OTLP; no content in logs or traces ([Q-MNT-1](quality/maintainability.md), [Q-SEC-4](quality/security.md); gaps TD-5, TD-10).
- **Configuration**: from the environment (12-factor): `VITE_*` build variables for the web, Supabase secrets for functions, `.env` for the Message channel, environment variables for the Assistant.
- **Language**: the web UI in Vietnamese and English; order data never translated; Vietnamese matched with and without accents where the rules say so.
- **Language model**: the Assistant asks the local model through Pydantic AI, and its guard, plain code, checks every answer ([ADR-0009](decisions/0009-local-language-model-checked-by-code.md)). A hosted route per use ([ADR-0017](decisions/0017-order-extractor-model-is-configurable.md), [ADR-0018](decisions/0018-one-model-adapter-for-every-use-of-the-model.md)) is not in the running Assistant ([ADR-0040](decisions/0040-the-shop-runs-assistant-v2-before-its-resilience-step.md)). Providers, models, contracts, prompts, accuracy reports and gaps: [LLM routing](llm-routing.md). How the redesigned assistant is checked, before a release and on live messages: [evals for the order assistant](agent-evals.md).
- **Feature switches**: `VITE_VOICE` (talk bar and walk-in). The Assistant always takes spoken commands, but does not carry them out yet ([order-assistant task 6](../specs/order-assistant/3.tasks.md#gaps-since-the-switch)).

## 9. Architecture decisions

[decisions/](decisions/README.md).

## 10. Quality requirements

[quality/](quality/README.md), with the ISO/IEC 25010 walk per capability.

## 11. Risks and technical debt

[risks.md](risks.md).

## 12. Glossary

Each capability's `1.requirements.md` holds its own glossary (one ubiquitous language per bounded context). Terms used across capabilities:

| Term | Meaning | Defined in |
|---|---|---|
| Order, line, open order, total | The order book's vocabulary | [order-ledger](../specs/order-ledger/1.requirements.md#glossary) |
| Board, row, live update | The staff app's main screen | [order-board](../specs/order-board/1.requirements.md#glossary) |
| Result bar | Where command outcomes show | [row-commands](../specs/row-commands/1.requirements.md#glossary), [voice-commands](../specs/voice-commands/1.requirements.md#glossary) |
| Talk bar | The hold-to-talk button | [voice-commands](../specs/voice-commands/1.requirements.md#glossary) |
| The Assistant | The Zalo Order Assistant, on the shop's computer: turns the queued Zalo messages and spoken commands into orders. It is assistant v2, `apps/assistant-v2` ([ADR-0040](decisions/0040-the-shop-runs-assistant-v2-before-its-resilience-step.md)); the first assistant is retired. The Zalo reader is a second program next to it ([ADR-0027](decisions/0027-the-zalo-reader-runs-as-its-own-app.md)) | [big picture](../specs/README.md#3-product-flow) |
| Restaurant, member, operator, key | Who owns which data, and who may act for it | [restaurants](../specs/restaurants/1.requirements.md#glossary) |
