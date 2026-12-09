-- Hotfix: the board's read embeds order_lines in orders (order-ledger read model). Restaurants task 3 added the key
-- (order_id, restaurant_id) -> orders (id, restaurant_id) beside the old order_id -> orders (id), and PostgREST refuses
-- to embed when two keys join the same tables (PGRST201, HTTP 300), so the board could not load its list.
-- The composite key already guarantees what the old one did (both columns are not null; same on delete cascade),
-- so the old one goes and the embed has one relationship again. No change for the web.
alter table public.order_lines drop constraint order_lines_order_id_fkey;
