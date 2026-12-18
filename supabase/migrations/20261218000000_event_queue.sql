-- order-assistant, slice 1 of the Supabase event queue (ADR-0026, docs/specs/order-assistant/2.design-supabase-queue.md).
-- Additive: nothing reads this table yet. The Assistant's SQLite queue and the voice_commands queue keep running.
--
-- One table of CloudEvents, reached only through the functions below. The queue reads an event's id, source, type and
-- time, and stores the rest unread: `data` and every attribute it does not name (the expiry, tracestate...) are kept
-- as they came. It drops no duplicate (the port's rule), so a repeated publish is delivered twice.

create table public.event_queue (
  seq bigint generated always as identity primary key,            -- the order within a queue; a requeued event keeps it
  restaurant_id uuid not null references public.restaurants (id), -- from the credential, never from the caller (ADR-0016)
  queue text not null check (length(queue) between 1 and 100),
  id text not null check (length(id) > 0),                        -- CloudEvents: with source, identifies the event
  source text not null check (length(source) > 0),
  type text not null check (length(type) > 0),
  time timestamptz,
  subject text,
  traceparent text,                                               -- W3C Trace Context
  replyto text,                                                   -- the queue that wants the answer; never read here
  data jsonb,
  extensions jsonb not null default '{}',                         -- every other attribute, written back unchanged
  lease_id uuid,                                                  -- who holds it now; null while ready
  leased_until timestamptz,
  created_at timestamptz not null default now()
);
create index event_queue_head_idx on public.event_queue (restaurant_id, queue, seq);

-- Only the staff's own reply queue is readable, and only through RLS; Realtime applies the same policy. Every other
-- way in or out of the table is a function.
alter table public.event_queue enable row level security;
create policy staff_select_own_replies on public.event_queue for select to authenticated
  using (restaurant_id = (select public.my_restaurant_id()) and queue = 'replies.voice.' || (select auth.uid())::text);
revoke all on public.event_queue from anon, authenticated; -- default privileges would grant every column
grant select on public.event_queue to authenticated;
grant all on public.event_queue to service_role;
alter publication supabase_realtime add table public.event_queue;

-- publish: store the event, ready. Returns its seq.
create function public.queue_publish(p_restaurant_id uuid, p_queue text, p_event jsonb) returns bigint
language plpgsql security definer set search_path = public as $$
declare v_seq bigint;
begin
  if jsonb_typeof(p_event) is distinct from 'object' then
    raise exception 'event must be a JSON object' using errcode = '22023'; end if;
  if coalesce(p_event ->> 'specversion', '1.0') <> '1.0' then
    raise exception 'specversion must be 1.0' using errcode = '22023'; end if;
  if (p_event ->> 'time') is not null and (p_event ->> 'time') !~ '(Z|z|[+-][0-9]{2}:[0-9]{2})$' then
    raise exception 'time must carry a time zone' using errcode = '22023'; end if;
  insert into event_queue (restaurant_id, queue, id, source, type, time, subject, traceparent, replyto, data, extensions)
  values (p_restaurant_id, p_queue, p_event ->> 'id', p_event ->> 'source', p_event ->> 'type',
    (p_event ->> 'time')::timestamptz, p_event ->> 'subject', p_event ->> 'traceparent', p_event ->> 'replyto',
    p_event -> 'data',
    p_event - array['specversion', 'id', 'source', 'type', 'datacontenttype', 'time', 'subject', 'traceparent',
      'replyto', 'data'])
  returning seq into v_seq;
  return v_seq;
end $$;

-- consume: the oldest event of the first queue that has one, under a lease. While that queue's head is leased, later
-- queues are not served. A head whose lease ran out is handed out again, under a new lease. Returns
-- {seq, lease, event} or null. The lock makes two consumers take turns on one queue.
create function public.queue_consume(p_restaurant_id uuid, p_queues text[], p_lease interval default interval '2 minutes')
returns jsonb language plpgsql security definer set search_path = public as $$
declare v_queue text; v_row event_queue;
begin
  foreach v_queue in array p_queues loop
    perform pg_advisory_xact_lock(hashtextextended(p_restaurant_id::text || '|' || v_queue, 0));
    select * into v_row from event_queue where restaurant_id = p_restaurant_id and queue = v_queue order by seq limit 1;
    if not found then continue; end if;
    if v_row.leased_until > now() then return null; end if;
    update event_queue set lease_id = gen_random_uuid(), leased_until = now() + p_lease
    where seq = v_row.seq returning * into v_row;
    return jsonb_build_object('seq', v_row.seq, 'lease', v_row.lease_id, 'event',
      jsonb_strip_nulls(jsonb_build_object('specversion', '1.0', 'id', v_row.id, 'source', v_row.source,
        'type', v_row.type, 'datacontenttype', 'application/json', 'time', v_row.time, 'subject', v_row.subject,
        'traceparent', v_row.traceparent, 'replyto', v_row.replyto)) -- only the attributes: `data` keeps its own nulls
      || case when v_row.data is null then '{}'::jsonb else jsonb_build_object('data', v_row.data) end
      || v_row.extensions);
  end loop;
  return null;
end $$;

-- ack: remove the event, if the caller still holds its lease. False when it does not: the event was handed out again,
-- or is gone. A lease that ran out but was not taken over still counts, so a slow worker can finish.
create function public.queue_ack(p_restaurant_id uuid, p_seq bigint, p_lease uuid) returns boolean
language plpgsql security definer set search_path = public as $$
begin
  delete from event_queue where seq = p_seq and restaurant_id = p_restaurant_id and lease_id = p_lease;
  return found;
end $$;

-- nack: end the lease and keep the event's place, or with p_requeue false remove it. False when the lease is not held.
create function public.queue_nack(p_restaurant_id uuid, p_seq bigint, p_lease uuid, p_requeue boolean default true)
returns boolean language plpgsql security definer set search_path = public as $$
begin
  if p_requeue then
    update event_queue set lease_id = null, leased_until = null
    where seq = p_seq and restaurant_id = p_restaurant_id and lease_id = p_lease;
  else
    delete from event_queue where seq = p_seq and restaurant_id = p_restaurant_id and lease_id = p_lease;
  end if;
  return found;
end $$;

-- depth: events of one queue that are ready or leased. For the status line and the voice back-pressure; not part of
-- the port.
create function public.queue_depth(p_restaurant_id uuid, p_queue text) returns bigint
language sql stable security definer set search_path = public as $$
  select count(*) from event_queue where restaurant_id = p_restaurant_id and queue = p_queue
$$;

-- The browser's way in: a staff member publishes a spoken command to their restaurant's voice inbox, and asks for the
-- answer on their own reply queue. The restaurant comes from the staff JWT. Only the voice command type, so staff
-- cannot put a Zalo message in front of the Assistant.
create function public.publish_voice_event(p_event jsonb) returns bigint
language plpgsql security definer set search_path = public as $$
declare v_restaurant uuid := public.my_restaurant_id();
begin
  if v_restaurant is null then raise exception 'not a member of a restaurant' using errcode = '42501'; end if;
  if jsonb_typeof(p_event) is distinct from 'object' or length(p_event::text) > 4000 then
    raise exception 'event must be a JSON object under 4000 characters' using errcode = '22023'; end if;
  if p_event ->> 'type' is distinct from 'intake.voice.command.v1' then
    raise exception 'only voice commands may be published here' using errcode = '42501'; end if;
  if p_event ->> 'replyto' is not null and p_event ->> 'replyto' <> 'replies.voice.' || auth.uid()::text then
    raise exception 'replyto must be your own reply queue' using errcode = '42501'; end if;
  return public.queue_publish(v_restaurant, 'inbox.voice', p_event);
end $$;

revoke all on function public.queue_publish(uuid, text, jsonb), public.queue_consume(uuid, text[], interval),
  public.queue_ack(uuid, bigint, uuid), public.queue_nack(uuid, bigint, uuid, boolean),
  public.queue_depth(uuid, text), public.publish_voice_event(jsonb) from public, anon, authenticated;
grant execute on function public.queue_publish(uuid, text, jsonb), public.queue_consume(uuid, text[], interval),
  public.queue_ack(uuid, bigint, uuid), public.queue_nack(uuid, bigint, uuid, boolean),
  public.queue_depth(uuid, text) to service_role;
grant execute on function public.publish_voice_event(jsonb) to authenticated, service_role;
