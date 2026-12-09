-- Clients get only the table privileges they use. Local Supabase grants every privilege on new public tables to anon
-- and authenticated by default (hosted projects may not), so orders, order_lines and api_keys carried UPDATE, DELETE,
-- TRUNCATE and more. RLS blocked every row change, but TRUNCATE ignores RLS. Revoke everything, then grant back what the
-- staff app reads: the read model, through RLS (order-ledger design). api_keys stays service role only.
-- voice_commands, restaurants and restaurant_members already have exact grants.
revoke all on public.orders, public.order_lines, public.api_keys from anon, authenticated;
grant select on public.orders, public.order_lines to anon, authenticated; -- RLS returns only the caller's restaurant
