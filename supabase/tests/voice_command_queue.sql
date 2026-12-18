-- order-assistant slice 3 (ADR-0026): a spoken command goes into the event queue, and is taken back from it.
-- Run: supabase test db
begin;
select plan(22);

insert into public.restaurants (id, name) values ('00000000-0000-0000-0000-000000000002', 'Quán Hai');
insert into auth.users (id, email) values
  ('00000000-0000-0000-0000-0000000000d5', 'chef1@test'), ('00000000-0000-0000-0000-0000000000d6', 'chef2@test'),
  ('00000000-0000-0000-0000-0000000000d7', 'nobody@test');
insert into public.restaurant_members (user_id, restaurant_id) values
  ('00000000-0000-0000-0000-0000000000d5', '00000000-0000-0000-0000-000000000001'),
  ('00000000-0000-0000-0000-0000000000d6', '00000000-0000-0000-0000-000000000002');
delete from public.event_queue; -- isolate from local data

create function pg_temp.as_user(sub text) returns void language sql as $$
  select set_config('request.jwt.claims', json_build_object('role', 'authenticated', 'sub', sub)::text, true)
$$;
create temp table sent (name text primary key, v jsonb);
grant all on sent to authenticated;

-- The context for name matching: restaurant 1's orders of the day, and nobody else's.
select public.place_order_line('2030-12-01', p_customer_name => 'Hương', p_quantity => 3,
  p_restaurant_id => '00000000-0000-0000-0000-000000000001');
select public.place_order_line('2030-12-01', p_customer_name => 'Lan', p_quantity => 2,
  p_restaurant_id => '00000000-0000-0000-0000-000000000001');
select public.place_order_line('2030-12-01', p_op => 'delete', p_customer_name => 'Lan',
  p_restaurant_id => '00000000-0000-0000-0000-000000000001');
select public.place_order_line('2030-12-02', p_customer_name => 'Mai', p_quantity => 1,
  p_restaurant_id => '00000000-0000-0000-0000-000000000001');
select public.place_order_line('2030-12-01', p_customer_name => 'Quán', p_quantity => 9,
  p_restaurant_id => '00000000-0000-0000-0000-000000000002');

set local role authenticated;
select pg_temp.as_user('00000000-0000-0000-0000-0000000000d5');
insert into sent select 'one', public.send_voice_command('  Hương thêm 2  ', '2030-12-01');
reset role;

-- Main scenario: the command is in the chef's restaurant's voice inbox, as the event the Assistant reads.
select is((select v ->> 'status' from sent where name = 'one'), 'queued', 'the board gets the command back, queued');
select is((select count(*) from public.event_queue where queue = 'inbox.voice' and restaurant_id = '00000000-0000-0000-0000-000000000001'),
  1::bigint, 'it is one event in the chef''s restaurant''s voice inbox');
select is((select id from public.event_queue where queue = 'inbox.voice'), (select v ->> 'id' from sent where name = 'one'),
  'its id is the command''s id, which is also the Order API''s key');
select is((select (type, source, replyto)::text from public.event_queue where queue = 'inbox.voice'),
  '(intake.voice.command.v1,/channels/voice,replies.voice.00000000-0000-0000-0000-0000000000d5)',
  'it has the voice type, the voice source, and the chef''s own reply queue');
select is((select data ->> 'transcript' from public.event_queue where queue = 'inbox.voice'), 'Hương thêm 2', 'the transcript is trimmed');
select ok((select (data ->> 'deadline')::float8 - extract(epoch from now()) between 100 and 106 from public.event_queue where queue = 'inbox.voice'),
  'the deadline is about 105 seconds away');
select is((select jsonb_agg(o ->> 'customer_name' order by o ->> 'customer_name') from public.event_queue, jsonb_array_elements(data -> 'orders') o
  where queue = 'inbox.voice'), '["Hương"]'::jsonb,
  'the orders are that day''s, in that restaurant, and not deleted');
select ok((select time is not null and traceparent ~ '^00-[0-9a-f]{32}-[0-9a-f]{16}-01$' from public.event_queue where queue = 'inbox.voice'),
  'it has a time and a W3C trace context');

-- Isolation: the restaurant is the chef's, not the browser's choice.
set local role authenticated;
select pg_temp.as_user('00000000-0000-0000-0000-0000000000d6');
select public.send_voice_command('Quán 4', '2030-12-01');
reset role;
select is((select restaurant_id from public.event_queue where data ->> 'transcript' = 'Quán 4'),
  '00000000-0000-0000-0000-000000000002'::uuid, 'another chef''s command goes to their own restaurant');

-- Errors
set local role authenticated;
select pg_temp.as_user('00000000-0000-0000-0000-0000000000d7');
select throws_ok($$select public.send_voice_command('x', '2030-12-01')$$, '42501', null, 'a user with no restaurant cannot send');
select throws_ok($$select public.cancel_voice_command(gen_random_uuid())$$, '42501', null, 'or cancel');
select pg_temp.as_user('00000000-0000-0000-0000-0000000000d5');
select throws_ok($$select public.send_voice_command('   ', '2030-12-01')$$, '22023', null, 'an empty transcript is refused');
select throws_ok($$select public.send_voice_command(repeat('a', 501), '2030-12-01')$$, '22023', null, 'and one over 500 characters');
select throws_ok($$select public.send_voice_command('x', null)$$, '22023', null, 'and one with no date');
reset role;

-- Old answers are removed at the next send; recent ones stay.
select public.queue_publish('00000000-0000-0000-0000-000000000001', 'replies.voice.00000000-0000-0000-0000-0000000000d5',
  '{"id":"old","source":"/assistant","type":"t"}');
select public.queue_publish('00000000-0000-0000-0000-000000000001', 'replies.voice.00000000-0000-0000-0000-0000000000d5',
  '{"id":"new","source":"/assistant","type":"t"}');
update public.event_queue set created_at = now() - interval '2 hours' where id = 'old';
set local role authenticated;
select pg_temp.as_user('00000000-0000-0000-0000-0000000000d5');
select public.send_voice_command('again', '2030-12-01');
reset role;
select is((select array_agg(id order by id) from public.event_queue where queue like 'replies.voice.%'), array['new'],
  'an answer older than an hour is removed at the next send');

-- Cancel: only what has not been picked up.
select is(public.queue_consume('00000000-0000-0000-0000-000000000001', array['inbox.voice']) #>> '{event,data,transcript}', 'Hương thêm 2',
  'setup: the Assistant takes the first command');
set local role authenticated;
select pg_temp.as_user('00000000-0000-0000-0000-0000000000d5');
select is(public.cancel_voice_command((select (v ->> 'id')::uuid from sent where name = 'one')), false,
  'a command the Assistant holds cannot be cancelled');
reset role;
select is((select count(*) from public.event_queue where id = (select v ->> 'id' from sent where name = 'one')), 1::bigint, 'and it stays');

set local role authenticated;
select is(public.cancel_voice_command((select (id)::uuid from public.event_queue where data ->> 'transcript' = 'again')), true,
  'a command nobody has taken can be cancelled');
select is((select count(*) from public.event_queue where data ->> 'transcript' = 'again'), 0::bigint, 'and it is gone');
select is(public.cancel_voice_command(gen_random_uuid()), true, 'a command that is already gone will not run: true');
reset role;

-- The answer is in: nothing to cancel.
select public.queue_publish('00000000-0000-0000-0000-000000000001', 'replies.voice.00000000-0000-0000-0000-0000000000d5',
  jsonb_build_object('id', 'r|1', 'source', '/assistant', 'type', 't', 'subject', (select v ->> 'id' from sent where name = 'one')));
update public.event_queue set leased_until = now() - interval '1 second' where id = (select v ->> 'id' from sent where name = 'one');
set local role authenticated;
select is(public.cancel_voice_command((select (v ->> 'id')::uuid from sent where name = 'one')), false,
  'a command whose answer is in is not cancelled, even when its lease ran out');

select * from finish();
rollback;
