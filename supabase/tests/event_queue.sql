-- order-assistant slice 1 (ADR-0026): the event queue in Supabase. Run: supabase test db
begin;
select plan(32);

insert into public.restaurants (id, name) values ('00000000-0000-0000-0000-000000000002', 'Quán Hai');
insert into auth.users (id, email) values
  ('00000000-0000-0000-0000-0000000000c5', 'chef1@test'), ('00000000-0000-0000-0000-0000000000c6', 'chef2@test'),
  ('00000000-0000-0000-0000-0000000000c7', 'nobody@test');
insert into public.restaurant_members (user_id, restaurant_id) values
  ('00000000-0000-0000-0000-0000000000c5', '00000000-0000-0000-0000-000000000001'),
  ('00000000-0000-0000-0000-0000000000c6', '00000000-0000-0000-0000-000000000002');
delete from public.event_queue; -- isolate from local data

create function pg_temp.as_user(sub text) returns void language sql as $$
  select set_config('request.jwt.claims', json_build_object('role', 'authenticated', 'sub', sub)::text, true)
$$;
create function pg_temp.ev(id text, type text default 'x.v1') returns jsonb language sql as $$
  select jsonb_build_object('specversion', '1.0', 'id', id, 'source', 'test', 'type', type)
$$;
create function pg_temp.r(n int) returns uuid language sql as $$
  select ('00000000-0000-0000-0000-00000000000' || n)::uuid
$$;
create temp table got (name text primary key, v jsonb);
grant all on got to authenticated, service_role;

-- Main scenario: the oldest event of a queue comes first, and it comes back as it was published.
select public.queue_publish(pg_temp.r(1), 'inbox.a', pg_temp.ev('a1') || '{"time":"2030-01-01T10:00:00+07:00",
  "traceparent":"00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01","tracestate":"k=v",
  "data":{"text":"hi","note":null}}');
select public.queue_publish(pg_temp.r(1), 'inbox.a', pg_temp.ev('a2'));
insert into got select 'c1', public.queue_consume(pg_temp.r(1), array['inbox.a']);
select is(v #>> '{event,id}', 'a1', 'the oldest event comes first') from got where name = 'c1';
select is((v -> 'event') - 'time', pg_temp.ev('a1') || '{"datacontenttype":"application/json",
  "traceparent":"00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01","tracestate":"k=v",
  "data":{"text":"hi","note":null}}', 'it carries its attributes, a named extension and its null data field as published')
  from got where name = 'c1';
select is((v #>> '{event,time}')::timestamptz, '2030-01-01T03:00:00Z'::timestamptz, 'and its time')
  from got where name = 'c1';

-- Main scenario: the head is in flight, so the same queue serves nothing until it is settled (order within a queue).
select is(public.queue_consume(pg_temp.r(1), array['inbox.a']), null, 'a leased head blocks its queue');

-- Main scenario: ack removes it, and the next event is served.
select is(public.queue_ack(pg_temp.r(1), (v ->> 'seq')::bigint, (v ->> 'lease')::uuid), true, 'ack with the lease removes the event')
  from got where name = 'c1';
select is(public.queue_consume(pg_temp.r(1), array['inbox.a']) #>> '{event,id}', 'a2', 'then the next event is served');

-- Edge: nack with requeue keeps the place.
select public.queue_publish(pg_temp.r(1), 'inbox.a', pg_temp.ev('a3'));
select is(public.queue_nack(pg_temp.r(1), (select seq from public.event_queue where id = 'a2'),
  (select lease_id from public.event_queue where id = 'a2')), true, 'nack with requeue ends the lease');
select is(public.queue_consume(pg_temp.r(1), array['inbox.a']) #>> '{event,id}', 'a2', 'and the event is served again before a later one');

-- Edge: nack without requeue drops it.
select is(public.queue_nack(pg_temp.r(1), (select seq from public.event_queue where id = 'a2'),
  (select lease_id from public.event_queue where id = 'a2'), false), true, 'nack without requeue drops the event');
select is((select count(*) from public.event_queue where id = 'a2'), 0::bigint, 'and it is gone');

-- Edge: queues are served in priority order, and an earlier queue holds back a later one while its head is in flight.
delete from public.event_queue;
select public.queue_publish(pg_temp.r(1), 'low', pg_temp.ev('l1'));
select public.queue_publish(pg_temp.r(1), 'high', pg_temp.ev('h1'));
select public.queue_publish(pg_temp.r(1), 'high', pg_temp.ev('h2'));
select is(public.queue_consume(pg_temp.r(1), array['high', 'low']) #>> '{event,id}', 'h1', 'the first queue is served first');
select is(public.queue_consume(pg_temp.r(1), array['high', 'low']), null, 'while its head is in flight, a later queue waits');
select is(public.queue_consume(pg_temp.r(1), array['low']) #>> '{event,id}', 'l1', 'a caller that names only the later queue is served');

-- Edge: a lease that ran out is handed out again, and the first holder is refused.
delete from public.event_queue;
select public.queue_publish(pg_temp.r(1), 'q', pg_temp.ev('e1'));
insert into got select 'old', public.queue_consume(pg_temp.r(1), array['q']);
update public.event_queue set leased_until = now() - interval '1 second';
insert into got select 'new', public.queue_consume(pg_temp.r(1), array['q']);
select is(v #>> '{event,id}', 'e1', 'an event whose lease ran out is handed out again') from got where name = 'new';
select isnt((select v ->> 'lease' from got where name = 'new'), (select v ->> 'lease' from got where name = 'old'), 'under a new lease');
select is(public.queue_ack(pg_temp.r(1), (v ->> 'seq')::bigint, (v ->> 'lease')::uuid), false, 'the first holder''s late ack is refused')
  from got where name = 'old';
select is((select count(*) from public.event_queue), 1::bigint, 'and the event is still there');

-- Edge: a lease that ran out but was not taken over still lets its holder finish.
update public.event_queue set leased_until = now() - interval '1 second';
select is(public.queue_ack(pg_temp.r(1), (v ->> 'seq')::bigint, (v ->> 'lease')::uuid), true, 'a slow holder can ack if nobody took over')
  from got where name = 'new';

-- Edge: the queue drops no duplicate.
delete from public.event_queue;
select public.queue_publish(pg_temp.r(1), 'q', pg_temp.ev('same'));
select public.queue_publish(pg_temp.r(1), 'q', pg_temp.ev('same'));
select is(public.queue_depth(pg_temp.r(1), 'q'), 2::bigint, 'the same event published twice is kept twice');

-- Error: an event with no type, or a time with no zone, is refused.
select throws_ok($$select public.queue_publish(pg_temp.r(1), 'q', '{"id":"x","source":"s"}')$$, '23502', null, 'an event with no type is refused');
select throws_ok($$select public.queue_publish(pg_temp.r(1), 'q', pg_temp.ev('x') || '{"time":"2030-01-01T10:00:00"}')$$, '22023', null, 'a time with no zone is refused');

-- Isolation: a restaurant sees and removes only its own events.
delete from public.event_queue;
select public.queue_publish(pg_temp.r(1), 'q', pg_temp.ev('one'));
select is(public.queue_consume(pg_temp.r(2), array['q']), null, 'another restaurant is served nothing');
select is(public.queue_depth(pg_temp.r(2), 'q'), 0::bigint, 'and sees no depth');
insert into got select 'iso', public.queue_consume(pg_temp.r(1), array['q']);
select is(public.queue_ack(pg_temp.r(2), (v ->> 'seq')::bigint, (v ->> 'lease')::uuid), false, 'and cannot ack it even with its lease')
  from got where name = 'iso';

-- The browser's way in: restaurant from the JWT, only voice commands, only its own reply queue.
delete from public.event_queue;
set local role authenticated;
select pg_temp.as_user('00000000-0000-0000-0000-0000000000c5');
select public.publish_voice_event(pg_temp.ev('v1', 'intake.voice.command.v1')
  || '{"replyto":"replies.voice.00000000-0000-0000-0000-0000000000c5"}');
reset role;
select is((select restaurant_id from public.event_queue where id = 'v1'), pg_temp.r(1),
  'a voice event belongs to the chef''s restaurant, in the voice inbox');

set local role authenticated;
select throws_ok($$select public.publish_voice_event(pg_temp.ev('v2', 'intake.zalo.message.v1'))$$, '42501', null, 'staff cannot publish a Zalo message');
select throws_ok($$select public.publish_voice_event(pg_temp.ev('v3', 'intake.voice.command.v1')
  || '{"replyto":"replies.voice.00000000-0000-0000-0000-0000000000c6"}')$$, '42501', null, 'or ask for another chef''s reply queue');
select throws_ok($$select public.queue_publish(pg_temp.r(2), 'inbox.voice', pg_temp.ev('v4'))$$, '42501', null, 'and cannot call the queue functions directly');
select pg_temp.as_user('00000000-0000-0000-0000-0000000000c7');
select throws_ok($$select public.publish_voice_event(pg_temp.ev('v5', 'intake.voice.command.v1'))$$, '42501', null, 'a signed-in user with no restaurant is refused');
select is((select count(*) from public.event_queue), 0::bigint, 'and the browser cannot read the inbox');
reset role;

-- The answer comes back to the chef who asked, and to nobody else.
select public.queue_publish(pg_temp.r(1), 'replies.voice.00000000-0000-0000-0000-0000000000c5', pg_temp.ev('r1'));
set local role authenticated;
select pg_temp.as_user('00000000-0000-0000-0000-0000000000c5');
select is((select count(*) from public.event_queue), 1::bigint, 'a chef reads their own reply');
select pg_temp.as_user('00000000-0000-0000-0000-0000000000c6');
select is((select count(*) from public.event_queue), 0::bigint, 'another chef reads none');
reset role;

select * from finish();
rollback;
