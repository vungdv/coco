-- monitoring task 5 (ADR-0042, docs/specs/monitoring/2.design.md): how many events wait, and since when, so that a
-- backlog shows while the Assistant is stopped. Additive: queue_depth stays as it is.

-- metrics: one row for each queue asked for, also an empty one. `oldest_time` is when its oldest event was stored, in
-- Unix time, or null when it is empty. A dead letter counts from when it was stored too, not from when it was given up.
create function public.queue_metrics(p_restaurant_id uuid, p_queues text[])
returns table (queue text, messages bigint, oldest_time double precision)
language sql stable security definer set search_path = public as $$
  select q.name, count(e.seq), extract(epoch from min(e.created_at))::double precision
  from unnest(p_queues) with ordinality as q (name, place)
  left join event_queue e on e.restaurant_id = p_restaurant_id and e.queue = q.name
  group by q.name, q.place
  order by q.place
$$;

revoke all on function public.queue_metrics(uuid, text[]) from public, anon, authenticated;
grant execute on function public.queue_metrics(uuid, text[]) to service_role;
