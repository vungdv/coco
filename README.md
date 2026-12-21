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
| [`apps/assistant`](apps/assistant) | The Assistant: turns the queued messages into orders and carries out spoken commands. Python 3.12, uv, local Ollama model. [Operator manual](apps/assistant/README.md). | The shop's computer |
| [`supabase`](supabase) | Database migrations, seed, pgTAP tests; Edge Functions `orders` ([Order API](supabase/functions/orders/openapi.yaml)) and `voice-commands` ([Voice Command API](supabase/functions/voice-commands/openapi.yaml)) | Hosted Supabase |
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
cd apps/assistant && uv sync   # likewise apps/zalo-reader
uv run ruff check . && uv run mypy && uv run pytest
```

CI ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs the checks of every app a pull request touches. A change follows [WRITING-RULES §6](docs/WRITING-RULES.md#6-changing-the-system): update the capability's spec in the same PR as the code.

## Go live with Supabase

1. Repo → Settings → Secrets → Actions: set these, so that every deploy from `main` runs `supabase db push`, then `supabase functions deploy orders voice-commands`, then publishes the web.
   - Secret `SUPABASE_DB_URL`: the **Session pooler** connection string (Supabase dashboard → Connect; port 5432, password percent-encoded).
   - Secret `SUPABASE_ACCESS_TOKEN`: a Supabase access token for this project only, with `edge_functions_write`, `edge_functions_read` and `projects_read`.
   - Variable `SUPABASE_PROJECT_REF`: the project ref, which is the subdomain of `VITE_SUPABASE_URL`.
2. Repo → Settings → Variables: set `VITE_SUPABASE_URL`, `VITE_SUPABASE_ANON_KEY`, and `VITE_VOICE=1` once the Assistant's voice worker is live. Then re-run the deploy workflow.
3. Add staff to the restaurant ([restaurants](docs/specs/restaurants/2.design.md#rollout)). The running shop is the first restaurant, id `00000000-0000-0000-0000-000000000001`. A new restaurant is one row in `restaurants`; then add its people and its key as below.
   - Invite the person (Auth dashboard or admin API). They get an invitation link and choose a password.
   - Make them a member, in the SQL editor: `insert into restaurant_members (user_id, restaurant_id) values ('<their user id>', '00000000-0000-0000-0000-000000000001');`. Membership is what lets them see and change orders. Delete the row to take their access away; it ends on their next request.
4. Create an API key for the Assistant, and a second one for the Zalo reader, named for it.
   - In the SQL editor, insert `encode(sha256('<secret>'::bytea),'hex')` into `api_keys.key_hash`, and set `restaurant_id` to the restaurant the key acts for (required).
   - Check the key: `curl -X POST $URL/functions/v1/orders -H "x-api-key: <secret>" -d '{"customer_name":"A","quantity":2,"delivery_date":"2026-11-22"}'`.
   - The [Order API contract](supabase/functions/orders/openapi.yaml) lists every op and response.
5. Run the Assistant and the Zalo reader on the shop's computer, each from its own manual: [apps/assistant/README.md](apps/assistant/README.md), [apps/zalo-reader/README.md](apps/zalo-reader/README.md).

## Moving a running Assistant into this repo (once)

The Assistant used to live in its own repository. Its runtime state is not in git: `.env` (the API key) and `data/` (the Zalo login, which belongs to the Zalo reader now, and the old lists of handled messages, which nothing reads any more: see [its manual](apps/assistant/README.md#7-files-of-older-versions)).

```bash
# 1. Stop the old copy (Ctrl+C in its terminal), and close its Chrome window.
# 2. Copy its state into this repo (both are git-ignored here):
cp    ~/projects/zalo/assistant/.env  apps/assistant/.env
cp -R ~/projects/zalo/assistant/data  apps/assistant/data
# 3. Start it from here:
cd apps/assistant && uv sync && ./start.sh
```

Keep the old folder until the new copy has run for a day.
