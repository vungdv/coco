-- order-assistant task 8.2 (ADR-0041): failed tries are counted, and given-up events are kept apart for 14 days.
-- Run: supabase test db
begin;
select plan(29);

insert into public.restaurants (id, name) values ('00000000-0000-0000-0000-000000000002', 'Quán Hai');
delete from public.event_queue; -- isolate from local data

create function pg_temp.ev(id text) returns jsonb language sql as $$
  select jsonb_build_object('specversion', '1.0', 'id', id, 'source', 'test', 'type', 'x.v1', 'data', '{"text":"hi"}'::jsonb)
$$;
create function pg_temp.r(n int) returns uuid language sql as $$
  select ('00000000-0000-0000-0000-00000000000' || n)::uuid
$$;
create function pg_temp.take(queue text default 'q') returns jsonb language sql as $$
  select public.queue_consume(pg_temp.r(1), array[queue])
$$;
create function pg_temp.seq() returns bigint language sql as $$ select seq from public.event_queue where id = 'e1' $$;
create function pg_temp.lease() returns uuid language sql as $$ select lease_id from public.event_queue where id = 'e1' $$;

-- Main scenario: only a failed try counts. An outage gives the event back uncounted, so it is never given up for it.
select public.queue_publish(pg_temp.r(1), 'q', pg_temp.ev('e1'));
select public.queue_publish(pg_temp.r(1), 'q', pg_temp.ev('e2'));
select is((pg_temp.take() ->> 'attempts')::int, 0, 'a new event has no failed try');
select is(public.queue_nack(pg_temp.r(1), pg_temp.seq(), pg_temp.lease()), true, 'an event is given back');
select is((pg_temp.take() ->> 'attempts')::int, 0, 'and that try does not count');
select is(public.queue_nack(pg_temp.r(1), pg_temp.seq(), pg_temp.lease(), p_delivery_failed => true), true, 'a failed try is given back');
create temp table again as select pg_temp.take() as v;
select is((select (v ->> 'attempts')::int from again), 1, 'and that try counts');
select is((select v #>> '{event,id}' from again), 'e1', 'and the event keeps its place before a later one');

-- Edge: a consumer that crashed settles nothing, so its lease runs out. That counts, or it would be tried forever.
update public.event_queue set leased_until = now() - interval '1 second' where id = 'e1';
select is((pg_temp.take() ->> 'attempts')::int, 2, 'a lease that ran out counts as a failed try');

-- Main scenario: a reject moves the event to the dead-letter queue, whole, and the next event is served.
create temp table held as select pg_temp.seq() as seq, pg_temp.lease() as lease;
select is(public.queue_reject(pg_temp.r(1), seq, lease, 'HTTP 422'), true, 'an event is given up') from held;
select is(pg_temp.take() #>> '{event,id}', 'e2', 'the next event is served');
select is(public.queue_depth(pg_temp.r(1), 'dead.q'), 1::bigint, 'the dead-letter queue counts one');
select is((select count(*) from public.event_queue where id = 'e1'), 1::bigint, 'the event is there once');
select is((select row(reject_reason, attempts, data, rejected_at = now())::text from public.event_queue where id = 'e1'),
  row('HTTP 422'::text, 2, '{"text":"hi"}'::jsonb, true)::text, 'with its reason, its tries, its data and the time');

-- Error: only the lease's holder can settle it, and only once.
select is(public.queue_reject(pg_temp.r(1), seq, lease, 'again'), false, 'a second reject is refused') from held;
select is(public.queue_ack(pg_temp.r(1), seq, lease), false, 'and so is a late ack') from held;
select is((select queue from public.event_queue where id = 'e1'), 'dead.q', 'and the dead letter stays where it is');
select is(public.queue_reject(pg_temp.r(1), (select seq from public.event_queue where id = 'e2'), gen_random_uuid(), 'x'),
  false, 'a reject under another lease is refused');
select is(public.queue_nack(pg_temp.r(1), (select seq from public.event_queue where id = 'e2'), gen_random_uuid(), true, true),
  false, 'and so is a failed try');
select is((select attempts from public.event_queue where id = 'e2'), 0, 'which then does not count');

-- Edge: the longest queue name the API takes still has a dead-letter queue.
select public.queue_publish(pg_temp.r(1), repeat('n', 100), pg_temp.ev('long'));
create temp table long as select pg_temp.take(repeat('n', 100)) as v;
select is(public.queue_reject(pg_temp.r(1), (v ->> 'seq')::bigint, (v ->> 'lease')::uuid, 'x'), true, 'a queue with the longest name can give up an event')
  from long;

-- Isolation: another restaurant can neither give up an event nor reach the dead letters.
create temp table e2 as select seq, lease_id as lease from public.event_queue where id = 'e2';
select is(public.queue_reject(pg_temp.r(2), seq, lease, 'x'), false, 'another restaurant cannot give up an event, even with its lease') from e2;
select is(public.queue_depth(pg_temp.r(2), 'dead.q'), 0::bigint, 'sees no dead letters');
select is(public.queue_consume(pg_temp.r(2), array['dead.q']), null, 'and is served none');

-- Retention: a dead letter goes 14 days after it was given up, however old the event; nothing else goes.
delete from public.event_queue where id = 'long';
update public.event_queue set created_at = now() - interval '30 days';
update public.event_queue set rejected_at = now() - interval '13 days 23 hours' where id = 'e1';
select is(public.queue_purge_dead(), 0::bigint, 'a dead letter under 14 days old is kept, and a waiting event of any age');
update public.event_queue set rejected_at = now() - interval '14 days 1 minute' where id = 'e1';
select is(public.queue_purge_dead(), 1::bigint, 'an older one is removed');
select is((select string_agg(id, ',') from public.event_queue), 'e2', 'and the waiting event is still there');
select is((select row(schedule, command, active)::text from cron.job where jobname = 'purge-dead-letters'),
  row('0 20 * * *'::text, 'select public.queue_purge_dead()'::text, true)::text, 'the purge is scheduled every day');

-- The browser has no way in, and the API's role cannot purge.
set local role authenticated;
select throws_ok($$select public.queue_reject(pg_temp.r(1), 1, gen_random_uuid(), 'x')$$, '42501', null, 'staff cannot give up an event');
select throws_ok($$select public.queue_nack(pg_temp.r(1), 1, gen_random_uuid(), true, true)$$, '42501', null, 'nor count a try');
reset role;
set local role service_role;
select throws_ok($$select public.queue_purge_dead(interval '0')$$, '42501', null, 'the API cannot purge dead letters');
reset role;

select * from finish();
rollback;
