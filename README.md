# Bếp Phương Bắc: pre-order management

A small kitchen's order book. Customers pre-order in a Zalo group, and the Zalo Order Assistant reads the chat and records each order. Staff see the day's orders on their phones. They tick an order delivered, fix it by sliding its row, and add counter orders by voice. Live: https://vungdv.github.io/coco/

This page is for whoever develops the product or sets it up.

- **What and why**: [docs/specs/README.md](docs/specs/README.md), the big picture and story map, with one folder per capability.
- **How it is built**: [docs/architecture/README.md](docs/architecture/README.md) (arc42), with [decisions](docs/architecture/decisions/README.md), [quality requirements](docs/architecture/quality/README.md) and [risks](docs/architecture/risks.md).
- **How we work**: [AGENTS.md](AGENTS.md) (engineering principles) and [docs/WRITING-RULES.md](docs/WRITING-RULES.md) (how we write and change specs).

## Layout

| Folder | What | Runs on |
|---|---|---|
| [`apps/web`](apps/web) | Staff web app: Vue 3, Vite, TypeScript | GitHub Pages |
| [`apps/zalo-reader`](apps/zalo-reader) | The Zalo reader: reads the Zalo group in Zalo Web and puts each message in the queue. Python 3.12, uv, playwright-cli. [Operator manual](apps/zalo-reader/README.md). | The shop's computer |
| [`apps/chaos-zalo-reader`](apps/chaos-zalo-reader) | Puts hostile messages in the event queue, none of them an order, to find what breaks the pipeline. Python 3.12, uv. [How to use it](apps/chaos-zalo-reader/README.md). | A developer's computer |
| [`apps/assistant-v2`](apps/assistant-v2) | The Assistant: turns the queued Zalo messages and spoken commands into order lines, and answers the chef. Python 3.12, uv, Pydantic AI, local Ollama model. [Manual](apps/assistant-v2/README.md). | The shop's computer |
| [`apps/assistant`](apps/assistant) | The first assistant, retired ([ADR-0040](docs/architecture/decisions/0040-the-shop-runs-assistant-v2-before-its-resilience-step.md)). Its code stays until a later change deletes it | Nowhere |
| [`supabase`](supabase) | Database migrations, seed, pgTAP tests; Edge Functions `orders` ([Order API](supabase/functions/orders/openapi.yaml)), `event-queue` ([Event Queue API](supabase/functions/event-queue/openapi.yaml)) and `zalo-login` ([Zalo Login API](supabase/functions/zalo-login/openapi.yaml)) | Hosted Supabase |
| [`local/obs`](local/obs) | Local observability stack: OpenTelemetry Collector, Tempo, Loki, Prometheus and Grafana. [How to use it](local/obs/README.md). | A developer's computer, in Docker |
| [`docs`](docs) | Specs and architecture | |

## Develop

```bash
# Web (without VITE_SUPABASE_URL / VITE_SUPABASE_ANON_KEY it runs in demo mode, with data on the device)
cd apps/web && npm ci && npm run dev
npm run lint && npm test && npm run build && npm run size

# Database and Edge Functions (from the repo root; needs Docker)
supabase db start && supabase test db
deno test supabase/functions          # or: npx deno test supabase/functions

# Assistant and Zalo reader
cd apps/assistant-v2 && uv sync   # likewise apps/zalo-reader
uv run ruff check . && uv run mypy && uv run pytest
```

CI ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs the checks of every app a pull request touches. A change follows [WRITING-RULES §6](docs/WRITING-RULES.md#6-changing-the-system): update the capability's spec in the same PR as the code.

## Go live with Supabase

1. Repo → Settings → Secrets → Actions: set these, so that every deploy from `main` runs `supabase db push`, then `supabase functions deploy orders event-queue zalo-login`, then publishes the web.
   - Secret `SUPABASE_DB_URL`: the **Session pooler** connection string (Supabase dashboard → Connect; port 5432, password percent-encoded).
   - Secret `SUPABASE_ACCESS_TOKEN`: a Supabase access token for this project only, with `edge_functions_write`, `edge_functions_read` and `projects_read`.
   - Variable `SUPABASE_PROJECT_REF`: the project ref, which is the subdomain of `VITE_SUPABASE_URL`.
2. Repo → Settings → Variables: set `VITE_SUPABASE_URL`, `VITE_SUPABASE_ANON_KEY`, and `VITE_VOICE=1` once an Assistant with spoken commands runs at the shop. Then re-run the deploy workflow.
3. Add staff to the restaurant ([restaurants](docs/specs/restaurants/2.design.md#setting-up-a-restaurant)). The running shop is the first restaurant, id `00000000-0000-0000-0000-000000000001`. A new restaurant is one row in `restaurants`; then add its people and its key as below.
   - Invite the person (Auth dashboard or admin API). They get an invitation link and choose a password.
   - Make them a member, in the SQL editor: `insert into restaurant_members (user_id, restaurant_id) values ('<their user id>', '00000000-0000-0000-0000-000000000001');`. Membership is what lets them see and change orders. Delete the row to take their access away; it ends on their next request.
4. Create an API key for the Assistant, and a second one for the Zalo reader, named for it. [Monitoring](local/obs/README.md#read-the-event-queue) has a third one.
   - In the SQL editor, insert `encode(sha256('<secret>'::bytea),'hex')` into `api_keys.key_hash`, and set `restaurant_id` to the restaurant the key acts for (required).
   - Check the key: `curl -X POST $URL/functions/v1/orders -H "x-api-key: <secret>" -d '{"customer_name":"A","quantity":2,"delivery_date":"2026-11-22"}'`.
   - The [Order API contract](supabase/functions/orders/openapi.yaml) lists every op and response.
5. Run the Assistant and the Zalo reader on the shop's computer, each from its own manual: [apps/assistant-v2/README.md](apps/assistant-v2/README.md), [apps/zalo-reader/README.md](apps/zalo-reader/README.md). The Assistant needs Ollama with the model pulled, `SUPABASE_URL` and its key in `SUPABASE_API_KEY`.

## Switching from the first assistant (once)

The shop ran the first assistant (`apps/assistant`) until 2026-12-23 ([ADR-0040](docs/architecture/decisions/0040-the-shop-runs-assistant-v2-before-its-resilience-step.md)). Both read the same queue, so only one may run.

1. Stop the first assistant: Ctrl+C in its terminal.
2. Start assistant v2 with the same `SUPABASE_URL` and key, from [its manual](apps/assistant-v2/README.md#run). The events left in the queue are taken by v2.
3. Keep `apps/assistant/.env` and `apps/assistant/data/` until the later change that deletes the first assistant; neither is in git.
