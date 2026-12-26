-- Q-SEC-8: restaurants are isolated. Two restaurants side by side; every table and every function, as anon, a
-- non-member, a member and the service role. Required before a second restaurant is created (restaurants task 8).
-- Covers restaurants 1.1–1.4, 2.1, 2.2, 3.2, 4.2. Run: supabase test db
begin;
select plan(45);

-- Given two restaurants, each with a member, the same customer, an order, its lines, a spoken command and a key
insert into public.restaurants (id, name) values ('00000000-0000-0000-0000-000000000002', 'Quán Hai');
insert into auth.users (id, email) values
  ('00000000-0000-0000-0000-0000000000f5', 'm1@iso.test'), ('00000000-0000-0000-0000-0000000000f6', 'm2@iso.test'),
  ('00000000-0000-0000-0000-0000000000f7', 'none@iso.test');
insert into public.restaurant_members (user_id, restaurant_id) values
  ('00000000-0000-0000-0000-0000000000f5', '00000000-0000-0000-0000-000000000001'),
  ('00000000-0000-0000-0000-0000000000f6', '00000000-0000-0000-0000-000000000002');
insert into public.api_keys (name, key_hash, restaurant_id) values
  ('iso r1', 'iso-h1', '00000000-0000-0000-0000-000000000001'),
  ('iso r2', 'iso-h2', '00000000-0000-0000-0000-000000000002');
delete from public.event_queue; -- isolate from local data

create function pg_temp.rid(r int) returns uuid language sql immutable as
  $$ select ('00000000-0000-0000-0000-00000000000' || r)::uuid $$;
-- The Order API path: service role, the key's restaurant
create function pg_temp.api(r int, op text, q int, ext text) returns jsonb language sql as
  $$ select public.place_order_line('2031-01-01', op, q, 'Lan', null, 'zalo', ext, p_restaurant_id => pg_temp.rid(r)) $$;
create function pg_temp.as_user(sub text) returns void language sql as $$
  select set_config('request.jwt.claims', json_build_object('role', 'authenticated', 'sub', sub)::text, true)
$$;
-- Rows the caller can read in a table; a refused read counts as none
create function pg_temp.visible(t text, r int default null) returns int language plpgsql as $$
declare n int;
begin
  execute format('select count(*) from public.%I %s', t,
    case when r is null then '' else format('where restaurant_id = %L', pg_temp.rid(r)) end) into n;
  return n;
exception when insufficient_privilege then return 0;
end $$;
-- Everything restaurant 2 owns, as one fingerprint, read as the table owner
create function pg_temp.r2() returns text language sql security definer as $$
  select md5(concat_ws('|',
    (select string_agg(to_jsonb(o)::text, ',' order by o.id) from public.orders o where o.restaurant_id = pg_temp.rid(2)),
    (select string_agg(to_jsonb(l)::text, ',' order by l.id) from public.order_lines l where l.restaurant_id = pg_temp.rid(2)),
    (select string_agg(to_jsonb(e)::text, ',' order by e.seq) from public.event_queue e
      where e.restaurant_id = pg_temp.rid(2)),
    (select string_agg(to_jsonb(k)::text, ',' order by k.id) from public.api_keys k where k.restaurant_id = pg_temp.rid(2)),
    (select string_agg(to_jsonb(m)::text, ',' order by m.user_id) from public.restaurant_members m
      where m.restaurant_id = pg_temp.rid(2))))
$$;
-- Restaurant 2's spoken command in the queue, as the table owner: members cannot read the inbox
create function pg_temp.r2cmd() returns public.event_queue language sql security definer as $$
  select * from public.event_queue where restaurant_id = pg_temp.rid(2) and queue = 'inbox.voice'
$$;
grant execute on all functions in schema pg_temp to anon, authenticated;

create temp table o as select
  (pg_temp.api(1, 'add', 3, 'iso-1') -> 'order' ->> 'id')::uuid as r1,
  (pg_temp.api(2, 'add', 8, 'iso-2') -> 'order' ->> 'id')::uuid as r2;
grant select on o to anon, authenticated;

set local role authenticated;
select pg_temp.as_user('00000000-0000-0000-0000-0000000000f5');
select public.send_voice_command('Lan 4 suất', '2031-01-01');
select pg_temp.as_user('00000000-0000-0000-0000-0000000000f6');
select public.send_voice_command('Lan 9 suất', '2031-01-01');
reset role;
create temp table before as select pg_temp.r2() as r2;

-- Structure: no table without row level security, no restaurant assumed, and a reviewed list of staff entry points
select is((select count(*)::int from pg_class c join pg_namespace n on n.oid = c.relnamespace
  where n.nspname = 'public' and c.relkind = 'r' and not c.relrowsecurity), 0,
  'Q-SEC-8: every public table has row level security');
select is((select array_agg(c.relname::text order by c.relname) from pg_attribute a
  join pg_class c on c.oid = a.attrelid join pg_namespace n on n.oid = c.relnamespace
  where n.nspname = 'public' and c.relkind = 'r' and a.attname = 'restaurant_id' and a.attnotnull),
  array['api_keys', 'event_queue', 'order_lines', 'orders', 'restaurant_members', 'zalo_login_qr'],
  'Q-SEC-8: every table of restaurant data has a required restaurant_id');
select is((select count(*)::int from pg_attrdef d join pg_class c on c.oid = d.adrelid
  join pg_namespace n on n.oid = c.relnamespace
  where n.nspname = 'public' and pg_get_expr(d.adbin, d.adrelid) like '%00000000-0000-0000-0000-000000000001%'), 0,
  'rollout step 4: no column defaults to the first restaurant');
select is((select count(*)::int from pg_proc p join pg_namespace n on n.oid = p.pronamespace
  where n.nspname = 'public' and pg_get_function_arguments(p.oid) like '%00000000-0000-0000-0000-000000000001%'), 0,
  'rollout step 4: no function parameter defaults to the first restaurant');
select is((select array_agg(p.proname::text order by p.proname) from pg_proc p
  join pg_namespace n on n.oid = p.pronamespace
  where n.nspname = 'public' and p.prosecdef and has_function_privilege('authenticated', p.oid, 'execute')),
  array['add_order', 'apply_order_command', 'cancel_voice_command', 'my_restaurant_id', 'send_voice_command', 'set_delivered'],
  'Q-SEC-8: the staff entry points that bypass RLS are exactly the reviewed ones (each tested below)');
select is((select array_agg(p.proname::text order by p.proname) from pg_proc p
  join pg_namespace n on n.oid = p.pronamespace
  where n.nspname = 'public' and p.prosecdef and has_function_privilege('anon', p.oid, 'execute')),
  null, 'Q-SEC-8: anon can run no function that bypasses RLS');

-- As anon: nothing (4.2)
set local role anon;
select is(pg_temp.visible('orders') + pg_temp.visible('order_lines') + pg_temp.visible('event_queue')
  + pg_temp.visible('restaurants') + pg_temp.visible('restaurant_members') + pg_temp.visible('api_keys'), 0,
  'anon reads nothing of any restaurant');
select throws_ok($$ select public.my_restaurant_id() $$, '42501', null, 'anon cannot ask for a restaurant');
reset role;

-- As a signed-in non-member: nothing, and every staff function refuses (1.3)
set local role authenticated;
select pg_temp.as_user('00000000-0000-0000-0000-0000000000f7');
select is(pg_temp.visible('orders') + pg_temp.visible('order_lines') + pg_temp.visible('event_queue')
  + pg_temp.visible('restaurants') + pg_temp.visible('restaurant_members') + pg_temp.visible('api_keys'), 0,
  '1.3: a non-member reads nothing');
select is(public.my_restaurant_id(), null, '1.3: a non-member has no restaurant');
select throws_ok($$ select public.set_delivered((select r1 from o), true) $$, '42501', null, '1.3: set_delivered refused');
select throws_ok($$ select public.apply_order_command((select r1 from o), 'set', 1, gen_random_uuid()) $$, '42501', null,
  '1.3: apply_order_command refused');
select throws_ok($$ select public.add_order('2031-01-01', 'Lan', 1, gen_random_uuid()) $$, '42501', null,
  '1.3: add_order refused');
select throws_ok($$ select public.send_voice_command('x', '2031-01-01') $$, '42501', null,
  '1.3: a non-member cannot send a command');

-- As a member of restaurant 1: only restaurant 1 (1.1)
select pg_temp.as_user('00000000-0000-0000-0000-0000000000f5');
select is(public.my_restaurant_id(), pg_temp.rid(1), 'a member''s restaurant');
select is(pg_temp.visible('orders', 2) + pg_temp.visible('order_lines', 2) + pg_temp.visible('event_queue', 2), 0,
  '1.1: a member reads none of restaurant 2''s orders, lines or queued events');
select ok(pg_temp.visible('orders', 1) > 0 and pg_temp.visible('order_lines', 1) > 0,
  '1.1: and does read restaurant 1''s orders and lines');
select is(pg_temp.visible('event_queue', 1), 0, '1.1: but not its own inbox: only the answers on its own reply queue');
select is(pg_temp.visible('restaurants') + pg_temp.visible('restaurant_members') + pg_temp.visible('api_keys'), 0,
  '4.2: a member reads no restaurant, membership or key');

-- … and changes nothing of restaurant 2 through any staff function (1.2, 2.1, 2.2)
select lives_ok($$ select public.set_delivered((select r2 from o), true) $$, '1.2: set_delivered on restaurant 2 answers');
select is(public.apply_order_command((select r2 from o), 'set', 1, gen_random_uuid()) ->> 'status', 'not_open',
  '1.2: apply_order_command on restaurant 2 answers not_open');
select is(public.apply_order_command((select r2 from o), 'delete', null, gen_random_uuid()) ->> 'status', 'not_open',
  '1.2: deleting restaurant 2''s order answers not_open');
select is(public.add_order('2031-01-01', 'Lan', 5, gen_random_uuid()) ->> 'status', 'exists',
  '2.1: add_order finds restaurant 1''s own Lan, not restaurant 2''s');
select is(public.add_order('2031-01-01', 'Mai', 2, gen_random_uuid()) ->> 'status', 'created',
  '2.1: a new customer is created in restaurant 1');
select is(public.cancel_voice_command((pg_temp.r2cmd()).id::uuid), true,
  '1.2: cancelling restaurant 2''s command answers true, as for one that is gone, and removes nothing');

-- … nor directly (4.2)
select throws_ok($$ update public.orders set delivered = true $$, '42501', null, 'a member cannot update orders');
select throws_ok($$ delete from public.orders $$, '42501', null, 'a member cannot delete orders');
select throws_ok($$ insert into public.order_lines (order_id, restaurant_id, op, quantity)
  values ((select r2 from o), '00000000-0000-0000-0000-000000000002', 'add', 1) $$, '42501', null,
  'a member cannot write order lines');
select throws_ok($$ insert into public.event_queue (restaurant_id, queue, id, source, type)
  values ('00000000-0000-0000-0000-000000000002', 'inbox.voice', 'x', 's', 't') $$, '42501', null,
  'a member cannot put an event in restaurant 2''s queue');
select throws_ok($$ insert into public.restaurant_members (user_id, restaurant_id)
  values ('00000000-0000-0000-0000-0000000000f5', '00000000-0000-0000-0000-000000000002') $$, '42501', null,
  '4.2: a member cannot join another restaurant');
select throws_ok($$ update public.restaurant_members set restaurant_id = '00000000-0000-0000-0000-000000000002' $$,
  '42501', null, '4.2: a member cannot move their membership');
select throws_ok($$ insert into public.api_keys (name, key_hash, restaurant_id)
  values ('x', 'x', '00000000-0000-0000-0000-000000000002') $$, '42501', null, '4.2: a member cannot make a key');
select throws_ok($$ select public.place_order_line('2031-01-01', 'add', 1, 'Lan',
  p_restaurant_id => '00000000-0000-0000-0000-000000000002') $$, '42501', null,
  'a member cannot call the ledger with another restaurant');
select throws_ok($$ select public.queue_consume('00000000-0000-0000-0000-000000000002', array['inbox.voice']) $$,
  '42501', null, 'a member cannot take restaurant 2''s events');
reset role;
select is(pg_temp.r2(), (select r2 from before), '1.2: after all that, restaurant 2''s data is exactly as it was');

-- As the service role, for restaurant 1's key (the Order and Event Queue APIs): only restaurant 1 (2.2, 3.2)
select is(pg_temp.api(1, 'add', 1, 'iso-2') ->> 'status', 'created',
  '2.2: restaurant 2''s idempotency key is a new line for restaurant 1');
select is(pg_temp.api(1, 'add', 1, 'iso-2') ->> 'status', 'replayed', '2.2: and replays within restaurant 1');
create temp table c as select public.queue_consume(pg_temp.rid(1), array['inbox.voice']) as v;
select is((select v #>> '{event,data,transcript}' from c), 'Lan 4 suất', '3.2: the queue gives restaurant 1''s command');
select is((select string_agg(e ->> 'customer_name' || ':' || (e ->> 'quantity'), ',')
  from c, jsonb_array_elements(v #> '{event,data,orders}') e), 'Lan:3', '3.2: with restaurant 1''s orders only (Lan, 3 not 8)');
select is(public.queue_depth(pg_temp.rid(1), 'inbox.voice'), 1::bigint, '3.2: and counts nothing of restaurant 2');
select is((select array_agg(messages) from public.queue_metrics(pg_temp.rid(1), array['inbox.voice', 'inbox.zalo'])),
  array[1, 0]::bigint[], '3.2: nor do its metrics');
select is(public.queue_ack(pg_temp.rid(1), (pg_temp.r2cmd()).seq, gen_random_uuid()), false,
  '1.2: restaurant 1''s key cannot ack restaurant 2''s command');
select is(pg_temp.r2(), (select r2 from before), '2.2, 3.2: restaurant 2''s data is still exactly as it was');

-- A removed member loses access on the next request (1.4)
delete from public.restaurant_members where user_id = '00000000-0000-0000-0000-0000000000f5';
set local role authenticated;
select pg_temp.as_user('00000000-0000-0000-0000-0000000000f5');
select is(pg_temp.visible('orders') + pg_temp.visible('event_queue'), 0, '1.4: a removed member reads nothing');
select throws_ok($$ select public.set_delivered((select r1 from o), true) $$, '42501', null,
  '1.4: and changes nothing');
reset role;

select * from finish();
rollback;
