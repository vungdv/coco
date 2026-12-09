-- row-commands 6.2, 7.1, 7.4 per restaurant, and restaurants 1.2: apply_order_command acts only within the caller's
-- restaurant. Run: supabase test db
begin;
select plan(14);

-- Two restaurants with one member each, and the same customer with an order of 7 in each.
insert into public.restaurants (id, name) values ('00000000-0000-0000-0000-000000000002', 'Quán Hai');
insert into auth.users (id, email) values
  ('00000000-0000-0000-0000-0000000000d1', 'one@test'), ('00000000-0000-0000-0000-0000000000d2', 'two@test'),
  ('00000000-0000-0000-0000-0000000000d9', 'nobody@test');
insert into public.restaurant_members (user_id, restaurant_id) values
  ('00000000-0000-0000-0000-0000000000d1', '00000000-0000-0000-0000-000000000001'),
  ('00000000-0000-0000-0000-0000000000d2', '00000000-0000-0000-0000-000000000002');
create temp table o as select
  (public.place_order_line('2030-10-01', 'add', 7, 'Lan', p_restaurant_id => '00000000-0000-0000-0000-000000000001')
    -> 'order' ->> 'id')::uuid as r1,
  (public.place_order_line('2030-10-01', 'add', 7, 'Lan', p_restaurant_id => '00000000-0000-0000-0000-000000000002')
    -> 'order' ->> 'id')::uuid as r2;
grant select on o to authenticated;

create function pg_temp.cmd(r int, op text, q int, k int) returns jsonb language sql as $$
  select public.apply_order_command(case r when 1 then (select r1 from o) else (select r2 from o) end, op, q,
    ('00000000-0000-0000-0000-' || lpad(k::text, 12, '0'))::uuid)
$$;
create function pg_temp.lines(r int) returns table (n int, total int) language sql security definer as $$
  select count(*)::int, coalesce(sum(quantity), 0)::int from public.order_lines
  where restaurant_id = ('00000000-0000-0000-0000-00000000000' || r)::uuid
    and order_id in ((select r1 from o), (select r2 from o))
$$;
create function pg_temp.as_user(sub text) returns void language sql as $$
  select set_config('request.jwt.claims', json_build_object('role', 'authenticated', 'sub', sub)::text, true)
$$;

set local role authenticated;

-- Main scenario: a member changes an order of their restaurant; the line is stored in it.
select pg_temp.as_user('00000000-0000-0000-0000-0000000000d1');
select is(pg_temp.cmd(1, 'set', 4, 1) ->> 'status', 'created', 'a member sets their restaurant''s order: created');
select is((select total from pg_temp.lines(1)), 4, 'its total is 4');
select is((select restaurant_id from public.order_lines where external_id = '00000000-0000-0000-0000-000000000001'),
  '00000000-0000-0000-0000-000000000001'::uuid, 'the line belongs to the member''s restaurant');
select is(pg_temp.cmd(1, 'set', 4, 1) ->> 'status', 'replayed', '7.1: the same command again is a replay');

-- Given an order of restaurant 2, when a member of restaurant 1 sends a command for it, then nothing is stored and
-- the answer is the one for a missing order (restaurants 1.2).
select is(pg_temp.cmd(2, 'set', 1, 2) ->> 'status', 'not_open', 'restaurants 1.2: another restaurant''s order: not_open');
select is(pg_temp.cmd(2, 'delete', null, 3) ->> 'status', 'not_open', 'restaurants 1.2: deleting it: not_open');
select is((select (n, total)::text from pg_temp.lines(2)), '(1,7)', 'restaurants 1.2: its lines are unchanged');
select is(pg_temp.cmd(1, 'set', 1, 99) ->> 'status', 'created', 'control: the same member can still change their own');
select is(pg_temp.cmd(1, 'set', 4, 1) ->> 'status', 'replayed', 'control: their stored command still replays');

-- Given restaurant 1 used a command id, when restaurant 2 sends the same id for its own order, then it is a new
-- command (restaurants 2.2), and restaurant 1's line is not revealed.
select pg_temp.as_user('00000000-0000-0000-0000-0000000000d2');
select is(pg_temp.cmd(2, 'set', 5, 1) ->> 'status', 'created', 'restaurants 2.2: the same command id in another restaurant is new');
select is((select total from pg_temp.lines(2)), 5, 'restaurants 2.2: restaurant 2''s order is 5');
select is(pg_temp.cmd(1, 'set', 4, 1) ->> 'status', 'not_open',
  'restaurants 1.2: retrying restaurant 1''s command on its order reveals nothing');
select is((select total from pg_temp.lines(1)), 1, 'restaurant 1''s order is unchanged');

-- Given a signed-in person who is not a member, when they send a command, then it is refused (7.4, restaurants 1.3).
select pg_temp.as_user('00000000-0000-0000-0000-0000000000d9');
select throws_ok($$ select pg_temp.cmd(1, 'set', 2, 7) $$, '42501', 'forbidden', '7.4: a non-member is refused');

select * from finish();
rollback;
