-- order-assistant task 8.2 (ADR-0041, docs/specs/order-assistant/2.design-worker-failures.md): the queue counts failed
-- tries and keeps the events that were given up. Additive: a caller that knows none of this sees no change.
--
-- The four outcomes of AMQP 1.0: ack is `accepted`, nack is `released`, nack with p_delivery_failed is `modified` with
-- `delivery-failed`, and reject is `rejected`. The queue counts; the consumer decides when to give up.

alter table public.event_queue
  add column attempts integer not null default 0, -- failed tries so far: AMQP's delivery-count
  add column rejected_at timestamptz,             -- when it was given up; null in every other queue
  add column reject_reason text,                  -- a fixed label from the consumer, never the event's words
  -- a queue name of 100 characters, the API's limit, must still fit with `dead.` before it
  drop constraint event_queue_queue_check,
  add constraint event_queue_queue_check check (length(queue) between 1 and 105);

-- consume: as before, and the answer gains `attempts`. A head that is still leased but whose lease ran out was never
-- settled: its consumer crashed or was too slow, so that counts as a failed try.
create or replace function public.queue_consume(p_restaurant_id uuid, p_queues text[], p_lease interval default interval '2 minutes')
returns jsonb language plpgsql security definer set search_path = public as $$
declare v_queue text; v_row event_queue;
begin
  foreach v_queue in array p_queues loop
    perform pg_advisory_xact_lock(hashtextextended(p_restaurant_id::text || '|' || v_queue, 0));
    select * into v_row from event_queue where restaurant_id = p_restaurant_id and queue = v_queue order by seq limit 1;
    if not found then continue; end if;
    if v_row.leased_until > now() then return null; end if;
    update event_queue set lease_id = gen_random_uuid(), leased_until = now() + p_lease,
      attempts = attempts + case when lease_id is null then 0 else 1 end
    where seq = v_row.seq returning * into v_row;
    return jsonb_build_object('seq', v_row.seq, 'lease', v_row.lease_id, 'attempts', v_row.attempts, 'event',
      jsonb_strip_nulls(jsonb_build_object('specversion', '1.0', 'id', v_row.id, 'source', v_row.source,
        'type', v_row.type, 'datacontenttype', 'application/json', 'time', v_row.time, 'subject', v_row.subject,
        'traceparent', v_row.traceparent, 'replyto', v_row.replyto)) -- only the attributes: `data` keeps its own nulls
      || case when v_row.data is null then '{}'::jsonb else jsonb_build_object('data', v_row.data) end
      || v_row.extensions);
  end loop;
  return null;
end $$;

-- nack: as before; with p_delivery_failed the try counts. Dropped first: a new parameter would make a second function,
-- and a call that leaves it out would fit both.
drop function public.queue_nack(uuid, bigint, uuid, boolean);
create function public.queue_nack(p_restaurant_id uuid, p_seq bigint, p_lease uuid, p_requeue boolean default true,
  p_delivery_failed boolean default false)
returns boolean language plpgsql security definer set search_path = public as $$
begin
  if p_requeue then
    update event_queue set lease_id = null, leased_until = null,
      attempts = attempts + case when p_delivery_failed then 1 else 0 end
    where seq = p_seq and restaurant_id = p_restaurant_id and lease_id = p_lease;
  else
    delete from event_queue where seq = p_seq and restaurant_id = p_restaurant_id and lease_id = p_lease;
  end if;
  return found;
end $$;

-- reject: give the event up. It moves to the queue `dead.<its queue>` in one statement, so it is never lost or
-- doubled. False when the lease is not held.
create function public.queue_reject(p_restaurant_id uuid, p_seq bigint, p_lease uuid, p_reason text) returns boolean
language plpgsql security definer set search_path = public as $$
begin
  update event_queue set queue = 'dead.' || queue, rejected_at = now(), reject_reason = p_reason,
    lease_id = null, leased_until = null
  where seq = p_seq and restaurant_id = p_restaurant_id and lease_id = p_lease;
  return found;
end $$;

-- purge: a dead letter holds a customer's words, so it is kept 14 days (Q-SEC-10, order-intake 2.6). Returns how many
-- it removed. An event published straight into a dead queue counts from when it was stored.
create function public.queue_purge_dead(p_keep interval default interval '14 days') returns bigint
language plpgsql security definer set search_path = public as $$
declare v_removed bigint;
begin
  delete from event_queue where starts_with(queue, 'dead.') and coalesce(rejected_at, created_at) < now() - p_keep;
  get diagnostics v_removed = row_count;
  return v_removed;
end $$;

revoke all on function public.queue_nack(uuid, bigint, uuid, boolean, boolean),
  public.queue_reject(uuid, bigint, uuid, text), public.queue_purge_dead(interval) from public, anon, authenticated;
grant execute on function public.queue_nack(uuid, bigint, uuid, boolean, boolean),
  public.queue_reject(uuid, bigint, uuid, text) to service_role;
revoke all on function public.queue_purge_dead(interval) from service_role; -- only the schedule below runs it

create extension if not exists pg_cron with schema pg_catalog;
select cron.schedule('purge-dead-letters', '0 20 * * *', 'select public.queue_purge_dead()'); -- 03:00 in Vietnam
