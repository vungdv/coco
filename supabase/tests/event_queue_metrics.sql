-- monitoring task 5 (ADR-0042, monitoring 2.5): how many events wait in each queue, and since when.
-- Run: supabase test db
begin;
select plan(12);

insert into public.restaurants (id, name) values ('00000000-0000-0000-0000-000000000002', 'Quán Hai');
delete from public.event_queue; -- isolate from local data

create function pg_temp.r(n int) returns uuid language sql as $$
  select ('00000000-0000-0000-0000-00000000000' || n)::uuid
$$;
-- An event stored at a given time
create function pg_temp.put(r int, queue text, id text, stored timestamptz) returns void language sql as $$
  select public.queue_publish(pg_temp.r(r), queue,
    jsonb_build_object('specversion', '1.0', 'id', id, 'source', 'test', 'type', 'x.v1', 'time', '2020-01-01T00:00:00Z'));
  update public.event_queue set created_at = stored where event_queue.id = put.id;
$$;
-- What the Event Queue API asks for, as `queue|messages|oldest_time`
create function pg_temp.metrics(r int) returns text[] language sql as $$
  select array_agg(concat_ws('|', m.queue, m.messages, m.oldest_time))
  from public.queue_metrics(pg_temp.r(r), array['inbox.zalo', 'inbox.voice', 'dead.inbox.zalo', 'dead.inbox.voice']) m
$$;

-- Edge: nothing waits. Every queue still says so, or a quiet hour would look like missing data (2.7).
select is(pg_temp.metrics(1), array['inbox.zalo|0', 'inbox.voice|0', 'dead.inbox.zalo|0', 'dead.inbox.voice|0'],
  'empty queues count zero and have no oldest time');

-- Main scenario: the count and the oldest time, also when the oldest was not published first. 1798185799 is 2026-12-25.
select pg_temp.put(1, 'inbox.zalo', 'z1', to_timestamp(1798185900));
select pg_temp.put(1, 'inbox.zalo', 'z2', to_timestamp(1798185799));
select pg_temp.put(1, 'inbox.voice', 'v1', to_timestamp(1798186000));
select pg_temp.put(1, 'replies.voice.x', 'a1', to_timestamp(1798000000));
select is(pg_temp.metrics(1),
  array['inbox.zalo|2|1798185799', 'inbox.voice|1|1798186000', 'dead.inbox.zalo|0', 'dead.inbox.voice|0'],
  'each queue has its count and when its oldest event was stored, not when it was written; other queues are left out');
select is((select messages from public.queue_metrics(pg_temp.r(1), array['inbox.zalo'])),
  public.queue_depth(pg_temp.r(1), 'inbox.zalo'), 'the count is the one depth gives');

-- Main scenario: an event that is being handled still waits, and one that is given up moves to the dead letters.
create temp table held as select public.queue_consume(pg_temp.r(1), array['inbox.zalo']) as v;
select is((pg_temp.metrics(1))[1], 'inbox.zalo|2|1798185799', 'a leased event still counts');
select is(public.queue_reject(pg_temp.r(1), (v ->> 'seq')::bigint, (v ->> 'lease')::uuid, 'x'), true, 'an event is given up')
  from held;
select is(pg_temp.metrics(1),
  array['inbox.zalo|1|1798185799', 'inbox.voice|1|1798186000', 'dead.inbox.zalo|1|1798185900', 'dead.inbox.voice|0'],
  'it leaves the inbox, and the dead letter keeps the time it was stored');

-- Isolation (Q-SEC-8): an older event of another restaurant changes neither number.
select pg_temp.put(2, 'inbox.zalo', 'other', to_timestamp(1700000000));
select is((pg_temp.metrics(1))[1], 'inbox.zalo|1|1798185799', 'restaurant 1 sees nothing of restaurant 2');
select is(pg_temp.metrics(2), array['inbox.zalo|1|1700000000', 'inbox.voice|0', 'dead.inbox.zalo|0', 'dead.inbox.voice|0'],
  'and restaurant 2 only its own');

-- Only the API's role may ask: a browser must not name a restaurant.
set local role anon;
select throws_ok($$select * from public.queue_metrics('00000000-0000-0000-0000-000000000001', array['inbox.zalo'])$$,
  '42501', null, 'anon cannot read the numbers');
reset role;
set local role authenticated;
select throws_ok($$select * from public.queue_metrics('00000000-0000-0000-0000-000000000001', array['inbox.zalo'])$$,
  '42501', null, 'nor can staff');
reset role;
set local role service_role;
select lives_ok($$select * from public.queue_metrics('00000000-0000-0000-0000-000000000001', array['inbox.zalo'])$$,
  'the API can');
reset role;
select is((select row(prosecdef, proconfig, provolatile)::text from pg_proc where proname = 'queue_metrics'),
  row(true, array['search_path=public'], 's'::"char")::text, 'it runs as its owner with a fixed search path, and only reads');

select * from finish();
rollback;
