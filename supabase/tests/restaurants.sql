-- restaurants 1.3, 1.4, 4.1–4.3: restaurants, members and the caller's restaurant. Run: supabase test db
begin;
select plan(26);

-- Fixtures: a member of the first restaurant, a person with an account but no membership, and an order.
insert into auth.users (id, email, raw_app_meta_data) values
  ('00000000-0000-0000-0000-0000000000d1', 'member@test', '{}'),
  ('00000000-0000-0000-0000-0000000000d2', 'outsider@test', '{"role":"staff"}'); -- the old role, no membership
insert into public.restaurant_members (user_id, restaurant_id)
  values ('00000000-0000-0000-0000-0000000000d1', '00000000-0000-0000-0000-000000000001');
create temp table o as
  select (public.place_order_line('2030-06-01', 'add', 3, 'Lan', null, 'zalo', 'r1', p_restaurant_id => '00000000-0000-0000-0000-000000000001') -> 'order' ->> 'id')::uuid as id;
grant select on o to authenticated;

create function pg_temp.as_user(sub text) returns void language sql as $$
  select set_config('request.jwt.claims', json_build_object('role', 'authenticated', 'sub', sub)::text, true)
$$;

-- 4.3: the running shop is the first restaurant
select is((select name from public.restaurants where id = '00000000-0000-0000-0000-000000000001'), 'Bếp Phương Bắc',
  '4.3: Given the migration ran, Then the first restaurant exists with its fixed id');

-- Main scenario: a member works in their restaurant
set local role authenticated;
select pg_temp.as_user('00000000-0000-0000-0000-0000000000d1');
select is(public.my_restaurant_id(), '00000000-0000-0000-0000-000000000001'::uuid,
  'Given a member, When they ask for their restaurant, Then they get it');
select ok(public.is_staff(), 'a member is staff');
select ok((select count(*) from public.orders where id = (select id from o)) = 1, 'a member sees the order');
select ok((select count(*) from public.order_lines where order_id = (select id from o)) = 1, 'a member sees its lines');
select lives_ok($$ select public.set_delivered((select id from o), true) $$, 'a member can tick an order delivered');

-- 1.3: a signed-in person who is not a member sees nothing and can change nothing,
-- even with the staff role that granted access before
select pg_temp.as_user('00000000-0000-0000-0000-0000000000d2');
select is(public.my_restaurant_id(), null, '1.3: Given a non-member, Then they have no restaurant');
select ok(not public.is_staff(), '1.3: app_metadata.role = staff no longer grants access');
select is((select count(*)::int from public.orders), 0, '1.3: a non-member sees zero orders');
select is((select count(*)::int from public.order_lines), 0, '1.3: a non-member sees zero order lines');
select throws_ok($$ select public.set_delivered((select id from o), false) $$, '42501', null,
  '1.3: a non-member cannot tick an order');
select throws_ok($$ select public.add_order('2030-06-01', 'An', 1, gen_random_uuid()) $$, '42501', null,
  '1.3: a non-member cannot add an order');
select throws_ok($$ insert into public.voice_commands (transcript, delivery_date) values ('An 1 suất', '2030-06-01') $$,
  '42501', null, '1.3: a non-member cannot queue a voice command');

-- 4.2: staff cannot read or change restaurants or memberships
select pg_temp.as_user('00000000-0000-0000-0000-0000000000d1');
select throws_ok($$ select * from public.restaurant_members $$, '42501', null, '4.2: a member cannot read memberships');
select throws_ok($$ select * from public.restaurants $$, '42501', null, '4.2: a member cannot read restaurants');
select throws_ok($$ insert into public.restaurants (name) values ('Mine') $$, '42501', null,
  '4.2: a member cannot create a restaurant');
select throws_ok($$ insert into public.restaurant_members (user_id, restaurant_id) values
  ('00000000-0000-0000-0000-0000000000d2', '00000000-0000-0000-0000-000000000001') $$, '42501', null,
  '4.2: a member cannot add a member');
select throws_ok($$ update public.restaurant_members set restaurant_id = restaurant_id $$, '42501', null,
  '4.2: a member cannot move a membership');
select throws_ok($$ delete from public.restaurant_members $$, '42501', null, '4.2: a member cannot remove a membership');
reset role;
set local role anon;
select throws_ok($$ select * from public.restaurants $$, '42501', null, '4.2: the public cannot read restaurants');
select throws_ok($$ select public.my_restaurant_id() $$, '42501', null, '4.2: the public cannot call my_restaurant_id');
reset role;

-- 4.1: the operator sets up a restaurant and its members with data changes only
insert into public.restaurants (id, name) values ('00000000-0000-0000-0000-000000000002', 'Quán Hai');
select lives_ok($$ insert into public.restaurant_members (user_id, restaurant_id) values
  ('00000000-0000-0000-0000-0000000000d2', '00000000-0000-0000-0000-000000000002') $$,
  '4.1: Given a new restaurant, When the operator adds a member, Then it is stored');
select throws_ok($$ insert into public.restaurant_members (user_id, restaurant_id) values
  ('00000000-0000-0000-0000-0000000000d2', '00000000-0000-0000-0000-000000000001') $$, '23505', null,
  'one person belongs to one restaurant only');

-- 1.4: a removed member is refused on their next request
delete from public.restaurant_members where user_id = '00000000-0000-0000-0000-0000000000d1';
set local role authenticated;
select pg_temp.as_user('00000000-0000-0000-0000-0000000000d1');
select is((select count(*)::int from public.orders), 0, '1.4: Given a member was removed, Then their next read sees nothing');
select throws_ok($$ select public.set_delivered((select id from o), false) $$, '42501', null,
  '1.4: and their next write is refused');
reset role;

-- Deleting an account deletes its membership
delete from auth.users where id = '00000000-0000-0000-0000-0000000000d2';
select is((select count(*)::int from public.restaurant_members where user_id = '00000000-0000-0000-0000-0000000000d2'), 0,
  'a deleted account leaves no membership behind');

select * from finish();
rollback;
