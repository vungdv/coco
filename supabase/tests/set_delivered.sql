-- order-board 4.1, 4.2 and restaurants 1.2, 1.3: set_delivered changes only an order of the caller's restaurant.
-- Run: supabase test db
begin;
select plan(9);

-- Two restaurants with one member each, one order each. R1 is the first restaurant (the running shop).
insert into public.restaurants (id, name) values ('00000000-0000-0000-0000-000000000002', 'Quán Hai');
insert into auth.users (id, email) values
  ('00000000-0000-0000-0000-0000000000f1', 'one@test'), ('00000000-0000-0000-0000-0000000000f2', 'two@test'),
  ('00000000-0000-0000-0000-0000000000f9', 'nobody@test');
insert into public.restaurant_members (user_id, restaurant_id) values
  ('00000000-0000-0000-0000-0000000000f1', '00000000-0000-0000-0000-000000000001'),
  ('00000000-0000-0000-0000-0000000000f2', '00000000-0000-0000-0000-000000000002');
create temp table o as select
  (public.place_order_line('2030-08-01', p_customer_name => 'Lan', p_quantity => 1,
    p_restaurant_id => '00000000-0000-0000-0000-000000000001') -> 'order' ->> 'id')::uuid as r1,
  (public.place_order_line('2030-08-01', p_customer_name => 'Lan', p_quantity => 1,
    p_restaurant_id => '00000000-0000-0000-0000-000000000002') -> 'order' ->> 'id')::uuid as r2;
grant select on o to authenticated;
create function pg_temp.delivered(id uuid) returns boolean language sql security definer as $$
  select delivered from public.orders where orders.id = $1
$$;
create function pg_temp.as_user(sub text) returns void language sql as $$
  select set_config('request.jwt.claims', json_build_object('role', 'authenticated', 'sub', sub)::text, true)
$$;

set local role authenticated;

-- Main scenario: a member ticks and unticks an order of their restaurant.
select pg_temp.as_user('00000000-0000-0000-0000-0000000000f1');
select lives_ok($$ select public.set_delivered((select r1 from o), true) $$, '4.1: a member ticks an order of their restaurant');
select ok(pg_temp.delivered((select r1 from o)), '4.1: the order is delivered');
select is((select delivered_by from public.orders where id = (select r1 from o)),
  '00000000-0000-0000-0000-0000000000f1'::uuid, '4.1: who ticked it is recorded');
select lives_ok($$ select public.set_delivered((select r1 from o), false) $$, '4.2: a member unticks it');
select ok(not pg_temp.delivered((select r1 from o)), '4.2: the order is undelivered again');

-- Given an order of restaurant 2, when a member of restaurant 1 ticks it, then nothing changes and no error says
-- it exists (restaurants 1.2): the same answer as for an id that does not exist.
select lives_ok($$ select public.set_delivered((select r2 from o), true) $$,
  'restaurants 1.2: ticking another restaurant''s order answers like a missing one');
select ok(not pg_temp.delivered((select r2 from o)), 'restaurants 1.2: the other restaurant''s order is unchanged');
select lives_ok($$ select public.set_delivered(gen_random_uuid(), true) $$, 'a missing order: no error, nothing changed');

-- Given a signed-in person who is not a member, when they tick, then they are refused (restaurants 1.3).
select pg_temp.as_user('00000000-0000-0000-0000-0000000000f9');
select throws_ok($$ select public.set_delivered((select r1 from o), true) $$, '42501', 'forbidden',
  'restaurants 1.3: a non-member cannot tick');

select * from finish();
rollback;
