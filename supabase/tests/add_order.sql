-- spec v3.2 A2: add_order creates walk-in orders for staff. Run: supabase test db
begin;
select plan(18);

insert into auth.users (id, email) values ('00000000-0000-0000-0000-0000000000c2', 'chef-v32@test');
insert into public.restaurant_members (user_id, restaurant_id) values ('00000000-0000-0000-0000-0000000000c2', '00000000-0000-0000-0000-000000000001');
create function pg_temp.add(name text, q int, k int, d date default '2030-04-01') returns jsonb language sql as
  $$ select public.add_order(d, name, q, ('00000000-0000-0000-0001-' || lpad(k::text, 12, '0'))::uuid) $$;

set local role authenticated;
select set_config('request.jwt.claims',
  '{"role":"authenticated","sub":"00000000-0000-0000-0000-0000000000c2","app_metadata":{"role":"staff"}}', true);

-- Main scenario: a new walk-in order
create temp table first as select pg_temp.add('  Lê Hương ', 4, 1) as r;
select is((select r->>'status' from first), 'created', 'Given no order, When added, Then created');
select is((select r->'order'->>'customer_name' from first), 'Lê Hương', 'the name is trimmed');
select is((select r->'order'->>'quantity' from first), '4', 'total 4');
reset role;
select results_eq(
  $$ select source, op, created_by, message from public.order_lines where external_id = '00000000-0000-0000-0001-000000000001' $$,
  $$ values ('staff', 'add', '00000000-0000-0000-0000-0000000000c2'::uuid, '') $$, 'A1: source staff, created_by the chef');
set local role authenticated;

-- U2: retry
select is(pg_temp.add('Lê Hương', 4, 1)->>'status', 'replayed', 'U2: the same command again is a replay');
select is(pg_temp.add('Lê Hương', 5, 1)->>'status', 'conflict', 'U2: the same command id with other content → conflict');

-- U3: an open order exists
select is(pg_temp.add('lê hương', 2, 2)->>'status', 'exists', 'U3: same key, any case → exists');
select is(pg_temp.add('Lê Hương', 2, 2)->'order'->>'quantity', '4', 'U3: returns that order, unchanged');
select is((select count(*)::int from public.order_lines l join public.orders o on o.id = l.order_id
  where o.delivery_date = '2030-04-01' and o.customer_id = 'lê hương'), 1, 'U3: nothing stored');
select is(pg_temp.add('Lê Hương', 2, 3, '2030-04-02')->>'status', 'created', 'another day is another order');

-- A cancelled order is still open; a delivered one is not
reset role;
select public.place_order_line('2030-04-01', 'cancel', null, 'Lê Hương', p_restaurant_id => '00000000-0000-0000-0000-000000000001');
set local role authenticated;
select is(pg_temp.add('Lê Hương', 2, 4)->>'status', 'exists', 'a cancelled order still exists');
reset role;
update public.orders set delivered = true where delivery_date = '2030-04-01' and customer_id = 'lê hương';
set local role authenticated;
select is(pg_temp.add('Lê Hương', 2, 5)->>'status', 'created', 'v2 D2: after delivery, a new order');

-- Bad input and access
select throws_ok($$ select pg_temp.add('   ', 1, 6) $$, '22023', null, 'a name is required');
select throws_ok($$ select pg_temp.add('An', 0, 6) $$, '22023', null, 'at least 1 portion');
select throws_ok($$ select pg_temp.add('An', 1000, 6) $$, '22023', null, 'at most 999 portions');
select throws_ok($$ select pg_temp.add('An', null, 6) $$, '22023', null, 'a quantity is required');
select set_config('request.jwt.claims',
  '{"role":"authenticated","sub":"00000000-0000-0000-0000-0000000000c9","app_metadata":{"role":"staff"}}', true);
select throws_ok($$ select pg_temp.add('An', 1, 7) $$, '42501', null, 'restaurants 1.3: a non-member is forbidden, whatever their role');
reset role;
set local role anon;
select throws_ok($$ select public.add_order('2030-04-01', 'An', 1, gen_random_uuid()) $$, '42501', null, 'anon cannot call it');
reset role;

select * from finish();
rollback;
