-- restaurants 1.1, 2.1, 2.2, 3.1 in the order ledger: orders, lines and keys belong to one restaurant. Run: supabase test db
begin;
select plan(25);

-- Two restaurants with one member each. R1 is the first restaurant (the running shop).
insert into public.restaurants (id, name) values ('00000000-0000-0000-0000-000000000002', 'Quán Hai');
insert into auth.users (id, email) values
  ('00000000-0000-0000-0000-0000000000b1', 'one@test'), ('00000000-0000-0000-0000-0000000000b2', 'two@test');
insert into public.restaurant_members (user_id, restaurant_id) values
  ('00000000-0000-0000-0000-0000000000b1', '00000000-0000-0000-0000-000000000001'),
  ('00000000-0000-0000-0000-0000000000b2', '00000000-0000-0000-0000-000000000002');

-- place_order_line as the Order API calls it: in the key's restaurant
create function pg_temp.place(r int, op text, q int, name text, ext text, cid text default null) returns jsonb
language sql as $$
  select public.place_order_line('2030-07-01', op, q, name, cid, 'zalo', ext, '', null, null,
    ('00000000-0000-0000-0000-00000000000' || r)::uuid)
$$;
create function pg_temp.orders(r int) returns int language sql as $$
  select count(*)::int from public.orders
  where delivery_date = '2030-07-01' and restaurant_id = ('00000000-0000-0000-0000-00000000000' || r)::uuid
$$;
create function pg_temp.total(r int, cid text default 'lan') returns int language sql as $$
  select coalesce(sum(l.quantity), 0)::int from public.order_lines l join public.orders o on o.id = l.order_id
  where o.delivery_date = '2030-07-01' and o.customer_id = cid and not o.delivered
    and o.restaurant_id = ('00000000-0000-0000-0000-00000000000' || r)::uuid
$$;
create function pg_temp.as_user(sub text) returns void language sql as $$
  select set_config('request.jwt.claims', json_build_object('role', 'authenticated', 'sub', sub)::text, true)
$$;

-- Main scenario 2.1: the same customer in two restaurants gets an order in each
create temp table a1 as select pg_temp.place(1, 'add', 3, 'Lan', 'm1') as r;
create temp table a2 as select pg_temp.place(2, 'add', 5, 'Lan', 'm2') as r;
select isnt((select r->'order'->>'id' from a1), (select r->'order'->>'id' from a2),
  '2.1: Given Lan orders in both restaurants, Then each restaurant has its own order');
select is((pg_temp.place(2, 'add', 1, 'lan', 'm3'))->'order'->>'id', (select r->'order'->>'id' from a2),
  '2.1: a second add in restaurant 2 goes to restaurant 2''s order');
select is(pg_temp.total(1), 3, '2.1: restaurant 1''s total is untouched');
select is(pg_temp.total(2), 6, '2.1: restaurant 2''s total is 6');
select pg_temp.place(1, 'add', 1, 'Hoa', null, 'zalo:9');
select pg_temp.place(2, 'add', 1, 'Hoa', null, 'zalo:9');
select is(pg_temp.orders(1) + pg_temp.orders(2), 4, '2.1: the same customer id in two restaurants → two orders');
select is((pg_temp.place(2, 'reduce', 1, 'Minh', 'm4'))->>'status', 'no_open_order', 'Given Minh has no order in restaurant 2');
select pg_temp.place(1, 'add', 2, 'Minh', 'm5');
select is((pg_temp.place(2, 'reduce', 1, 'Minh', 'm6'))->>'status', 'no_open_order',
  '2.1: an open order in restaurant 1 is not found from restaurant 2');
select is((pg_temp.place(2, 'cancel', null, 'Lan', 'm7'))->'line'->>'quantity', '-6', 'a cancel in restaurant 2 cancels its own order');
select is(pg_temp.total(1), 3, 'and restaurant 1''s Lan still has 3');

-- 2.2: the same idempotency key in two restaurants is unrelated
select is((pg_temp.place(1, 'add', 2, 'Bình', 'k1'))->>'status', 'created', 'Given restaurant 1 used key k1');
select is((pg_temp.place(2, 'add', 4, 'Cúc', 'k1'))->>'status', 'created',
  '2.2: restaurant 2 can use k1 for other content: created, not a conflict');
select is((pg_temp.place(2, 'add', 4, 'Cúc', 'k1'))->'order'->>'customer_name', 'Cúc',
  '2.2: a replay in restaurant 2 answers with restaurant 2''s order');
select is((pg_temp.place(1, 'add', 2, 'Bình', 'k1'))->>'status', 'replayed', '2.2: and restaurant 1''s replay is still a replay');

-- The order JSON is unchanged: the restaurant is not echoed
select ok(not ((select r->'order' from a1) ? 'restaurant_id') and not ((select r->'line' from a1) ? 'restaurant_id'),
  'the Order API''s order and line carry no restaurant_id');

-- No restaurant is ever assumed (restaurants task 8): a call without one is refused
select throws_ok($$ select public.place_order_line('2030-07-01', 'add', 1, 'Dũng') $$, '22023', null,
  'without p_restaurant_id, nothing is stored');
select throws_ok($$ select public.place_order_line('2030-07-01', 'add', 1, 'Dũng', p_restaurant_id => null) $$, '22023', null,
  'a null restaurant is refused');

-- The read model embeds order_lines in orders through PostgREST, which needs exactly one key between the two tables
-- (a second one makes every embed fail with PGRST201)
select is((select count(*)::int from pg_constraint
  where conrelid = 'public.order_lines'::regclass and confrelid = 'public.orders'::regclass and contype = 'f'), 1,
  'read model: exactly one foreign key joins order_lines to orders, so the board''s embed is unambiguous');

-- A line can only belong to an order of its own restaurant
select throws_ok(format($$ insert into public.order_lines (order_id, restaurant_id, op, quantity)
  values (%L, '00000000-0000-0000-0000-000000000002', 'add', 1) $$, (select r->'order'->>'id' from a1)), '23503', null,
  'a line cannot point at another restaurant''s order');

-- 3.1: every key belongs to a restaurant; one made without a restaurant is refused
select throws_ok($$ insert into public.api_keys (name, key_hash) values ('no restaurant', 'h-none') $$, '23502', null,
  '3.1: a key must name its restaurant');

-- 1.1: a member sees the orders and lines of their own restaurant only
set local role authenticated;
select pg_temp.as_user('00000000-0000-0000-0000-0000000000b2');
select is((select count(*)::int from public.orders where delivery_date = '2030-07-01'), pg_temp.orders(2),
  '1.1: a member of restaurant 2 sees exactly restaurant 2''s orders');
select is((select count(*)::int from public.orders o where o.restaurant_id <> '00000000-0000-0000-0000-000000000002'), 0,
  '1.1: and none of restaurant 1''s');
select is((select count(*)::int from public.order_lines where restaurant_id <> '00000000-0000-0000-0000-000000000002'), 0,
  '1.1: nor any of its lines');
select pg_temp.as_user('00000000-0000-0000-0000-0000000000b1');
select is((select count(*)::int from public.orders where delivery_date = '2030-07-01' and customer_name = 'Cúc'), 0,
  '1.1: a member of restaurant 1 does not see restaurant 2''s customer');

-- Staff never write orders directly
select throws_ok($$ insert into public.orders (customer_id, customer_name, delivery_date) values ('x', 'X', '2030-07-01') $$,
  '42501', null, 'staff cannot insert orders directly');
select throws_ok($$ delete from public.orders $$, '42501', null, 'staff cannot delete orders directly');
reset role;

select * from finish();
rollback;
