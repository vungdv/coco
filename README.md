# Bếp Phương Bắc — Preorder Management

See [spec.md](spec.md). Live: https://vungdv.github.io/coco/

- `web/` Vue 3 + Vite app (`npm ci && npm run dev`). Without `VITE_SUPABASE_URL`/`VITE_SUPABASE_ANON_KEY` it runs in **demo mode** (localStorage data).
- `supabase/` migrations, seed, pgTAP tests, `orders` and `voice-commands` Edge Functions ([Voice Command API](supabase/functions/voice-commands/openapi.yaml), [spec.v3.md](spec.v3.md)). Tests: `supabase test db` and `npx deno test supabase/functions`.

## Go live with Supabase
1. Repo → Settings → Secrets → Actions: set `SUPABASE_DB_URL` to the **Session pooler** connection string (Supabase dashboard → Connect; port 5432, password percent-encoded). Every deploy from `main` then runs `supabase db push` before publishing the web.
   Edge Functions are still deployed by hand: `supabase link && supabase functions deploy orders voice-commands`.
2. Repo → Settings → Variables: set `VITE_SUPABASE_URL`, `VITE_SUPABASE_ANON_KEY`; re-run the deploy workflow.
3. Create staff users with `app_metadata: {"role":"staff"}` (Auth dashboard / admin API).
4. Create an API key: insert `encode(sha256('<secret>'::bytea),'hex')` into `api_keys.key_hash`, then
   `curl -X POST $URL/functions/v1/orders -H "x-api-key: <secret>" -d '{"customer_name":"A","quantity":2,"delivery_date":"2026-11-22"}'`.
   Adjust with `"op": "reduce" | "set" | "cancel"` (and optional `"customer_id"`); see [spec.v2.md](spec.v2.md) §4.
   Add a note to an open order with `"op": "note", "message": "…"` and no quantity ([spec.v3.3.md](spec.v3.3.md)).

Staff change an order from the list by sliding its row left (Sửa / Huỷ / Xoá, [spec.v4.md](spec.v4.md)); the web calls the `apply_order_command` RPC with the staff session.

Walk-in orders without the Assistant: hold the talk bar, say the name and swipe right ([spec.v3.2.md](spec.v3.2.md)); the web calls the `add_order` RPC with the staff session.

Order notes: slide a row left, tap 🎤 Ghi chú and say the note ([spec.v3.3.md](spec.v3.3.md)); the web calls `apply_order_command` with op `note`.
