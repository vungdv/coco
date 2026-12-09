-- voice-commands per restaurant, and restaurants 1.1, 1.2, 1.4, 3.2: a spoken command belongs to the chef's restaurant,
-- and the Assistant claims and finishes only its key's restaurant's commands. Run: supabase test db
begin;
select plan(18);

insert into public.restaurants (id, name) values ('00000000-0000-0000-0000-000000000002', 'Quán Hai');
insert into auth.users (id, email) values
  ('00000000-0000-0000-0000-0000000000b5', 'chef1@test'), ('00000000-0000-0000-0000-0000000000b6', 'chef2@test');
insert into public.restaurant_members (user_id, restaurant_id) values
  ('00000000-0000-0000-0000-0000000000b5', '00000000-0000-0000-0000-000000000001'),
  ('00000000-0000-0000-0000-0000000000b6', '00000000-0000-0000-0000-000000000002');
update public.voice_commands set status = 'done' where status in ('queued', 'processing'); -- isolate from local data

-- The same customer in both restaurants that day, so the claim's context shows whose orders it carries.
select public.place_order_line('2030-12-01', p_customer_name => 'Hương', p_quantity => 3,
  p_restaurant_id => '00000000-0000-0000-0000-000000000001');
select public.place_order_line('2030-12-01', p_customer_name => 'Hương', p_quantity => 8,
  p_restaurant_id => '00000000-0000-0000-0000-000000000002');

create temp table ids (name text primary key, id uuid);
grant all on ids to authenticated;
create function pg_temp.as_user(sub text) returns void language sql as $$
  select set_config('request.jwt.claims', json_build_object('role', 'authenticated', 'sub', sub)::text, true)
$$;
create function pg_temp.claim(r int) returns jsonb language sql as $$
  select public.claim_voice_command(('00000000-0000-0000-0000-00000000000' || r)::uuid)
$$;
create function pg_temp.finish(r int, name text) returns jsonb language sql as $$
  select public.finish_voice_command((select id from ids where ids.name = $2), 'failed', '{"error":"not_found"}',
    ('00000000-0000-0000-0000-00000000000' || r)::uuid)
$$;

-- Restaurant 2's chef speaks first, so restaurant 2's command is the oldest in the whole queue.
set local role authenticated;
select pg_temp.as_user('00000000-0000-0000-0000-0000000000b6');
insert into public.voice_commands (transcript, delivery_date) values ('Hương 9 suất', '2030-12-01');
insert into ids select 'r2', id from public.voice_commands where transcript = 'Hương 9 suất';
select pg_temp.as_user('00000000-0000-0000-0000-0000000000b5');
insert into public.voice_commands (transcript, delivery_date) values ('Hương 4 suất', '2030-12-01');
insert into ids select 'r1', id from public.voice_commands where transcript = 'Hương 4 suất';
reset role;
update public.voice_commands set created_at = now() + interval '1 second' where id = (select id from ids where name = 'r1');

-- Main scenario: each command belongs to its chef's restaurant, without the browser saying which.
select is((select restaurant_id from public.voice_commands where id = (select id from ids where name = 'r1')),
  '00000000-0000-0000-0000-000000000001'::uuid, 'a command belongs to the chef''s restaurant');
select is((select restaurant_id from public.voice_commands where id = (select id from ids where name = 'r2')),
  '00000000-0000-0000-0000-000000000002'::uuid, 'and the other chef''s to theirs');

-- Main scenario: restaurant 1's Assistant gets restaurant 1's command, though restaurant 2's is older (3.2), with only
-- restaurant 1's orders as context.
create temp table c1 as select pg_temp.claim(1) as v;
select is((select v -> 'command' ->> 'id' from c1), (select id::text from ids where name = 'r1'),
  '3.2: the Assistant claims its own restaurant''s command, not an older one of another');
select is((select jsonb_array_length(v -> 'orders') from c1), 1, '3.2: the context has one Hương order');
select is((select (v -> 'orders' -> 0 ->> 'quantity')::int from c1), 3, '3.2: and it is restaurant 1''s (3, not 8)');
select ok(not ((select v -> 'command' from c1) ? 'restaurant_id'), 'the claim does not show the restaurant id');
select is(pg_temp.claim(1), null, 'restaurant 1 has nothing else queued');

-- Given restaurant 1's Assistant, when it reports an outcome for restaurant 2's command, then nothing is recorded and
-- the answer is the one for a command that is not processing (1.2).
create temp table c2 as select pg_temp.claim(2) as v;
select is((select v -> 'command' ->> 'id' from c2), (select id::text from ids where name = 'r2'),
  'restaurant 2''s Assistant claims restaurant 2''s command');
select is((select (v -> 'orders' -> 0 ->> 'quantity')::int from c2), 8, 'with restaurant 2''s orders');
select is(pg_temp.finish(1, 'r2'), null, '1.2: finishing another restaurant''s command records nothing');
select is((select status from public.voice_commands where id = (select id from ids where name = 'r2')), 'processing',
  '1.2: it is still processing');
select is(pg_temp.finish(2, 'r2') ->> 'status', 'failed', 'its own Assistant records the outcome');
select ok(not (pg_temp.finish(1, 'r1') ? 'restaurant_id'), 'the finished command does not show the restaurant id');

-- Browser rules: the restaurant cannot be chosen, and a chef sees only their commands of their restaurant.
set local role authenticated;
select pg_temp.as_user('00000000-0000-0000-0000-0000000000b5');
select throws_ok($$ insert into public.voice_commands (transcript, delivery_date, restaurant_id)
  values ('x', '2030-12-01', '00000000-0000-0000-0000-000000000002') $$, '42501', null,
  'a chef cannot put a command in another restaurant');
select is((select count(*)::int from public.voice_commands), 1, '1.1: chef 1 sees their one command');
insert into public.voice_commands (transcript, delivery_date) values ('Lan 2 suất', '2030-12-01');
reset role;
-- Given chef 1 moves to restaurant 2, then their restaurant 1 commands are no longer theirs to read or dismiss (1.4).
update public.restaurant_members set restaurant_id = '00000000-0000-0000-0000-000000000002'
where user_id = '00000000-0000-0000-0000-0000000000b5';
set local role authenticated;
select pg_temp.as_user('00000000-0000-0000-0000-0000000000b5');
select is((select count(*)::int from public.voice_commands), 0, '1.4: after leaving, restaurant 1''s commands are hidden');
update public.voice_commands set status = 'dismissed' where transcript = 'Lan 2 suất';
reset role;
select is((select status from public.voice_commands where transcript = 'Lan 2 suất'), 'queued',
  '1.4: and cannot be dismissed');

select throws_ok($$ select public.claim_voice_command(null) $$, '22023', null, 'a claim without a restaurant is refused');

select * from finish();
rollback;
