-- order-assistant, slice 3 (ADR-0026): a spoken command goes into the event queue, and its answer comes back on the
-- chef's own reply queue. Additive: voice_commands and the Voice Command API keep working for an Assistant that has
-- not switched; both go in slice 5.
--
-- The browser no longer builds an event. It says what the chef said, and the database makes the event: the id, the
-- time, the reply queue and the deadline are not the browser's to choose, and the day's orders for name matching come
-- from the ledger, as claim_voice_command gave them.

drop function public.publish_voice_event(jsonb); -- slice 1; nothing calls it

-- Send a command: store it as an event in the restaurant's voice inbox. Returns the command as the board shows it.
-- The deadline is when the Assistant must have settled it: the old claim's lease of 120 s less 15 s to answer
-- (order-intake 3.2). Old answers are removed here, because the browser cannot delete them and the queue does not read
-- an expiry.
create function public.send_voice_command(p_transcript text, p_delivery_date date) returns jsonb
language plpgsql security definer set search_path = public as $$
declare
  v_restaurant uuid := public.my_restaurant_id();
  v_reply text := 'replies.voice.' || auth.uid()::text;
  v_id uuid := gen_random_uuid();
  v_transcript text := trim(p_transcript);
begin
  if v_restaurant is null then raise exception 'not a member of a restaurant' using errcode = '42501'; end if;
  if length(v_transcript) not between 1 and 500 or p_delivery_date is null then
    raise exception 'transcript of 1 to 500 characters and a delivery date are required' using errcode = '22023'; end if;

  delete from event_queue where restaurant_id = v_restaurant and queue = v_reply and created_at < now() - interval '1 hour';

  perform queue_publish(v_restaurant, 'inbox.voice', jsonb_build_object(
    'specversion', '1.0', 'id', v_id::text, 'source', '/channels/voice', 'type', 'intake.voice.command.v1',
    'time', to_char(now() at time zone 'utc', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
    'traceparent', '00-' || replace(gen_random_uuid()::text, '-', '') || '-' || substr(replace(gen_random_uuid()::text, '-', ''), 1, 16) || '-01',
    'replyto', v_reply,
    'data', jsonb_build_object(
      'transcript', v_transcript, 'delivery_date', p_delivery_date,
      'deadline', extract(epoch from now() + interval '105 seconds'),
      -- the context for name matching (E7): that day's orders of the restaurant that are not deleted
      'orders', coalesce((
        select jsonb_agg(jsonb_build_object('customer_id', o.customer_id, 'customer_name', o.customer_name,
          'quantity', (select coalesce(sum(l.quantity), 0) from order_lines l where l.order_id = o.id),
          'delivered', o.delivered) order by o.created_at)
        from orders o
        where o.restaurant_id = v_restaurant and o.delivery_date = p_delivery_date and o.deleted_at is null),
        '[]'::jsonb))));

  return jsonb_build_object('id', v_id, 'transcript', v_transcript, 'delivery_date', p_delivery_date,
    'status', 'queued', 'result', null);
end $$;

-- Take back a command that has not been picked up (E10). True when it will not run: removed now, or already gone
-- (it ran out of time). False when the Assistant has it, or has answered: the board then shows that answer.
create function public.cancel_voice_command(p_id uuid) returns boolean
language plpgsql security definer set search_path = public as $$
declare
  v_restaurant uuid := public.my_restaurant_id();
  v_reply text := 'replies.voice.' || auth.uid()::text;
begin
  if v_restaurant is null then raise exception 'not a member of a restaurant' using errcode = '42501'; end if;
  if exists (select 1 from event_queue where restaurant_id = v_restaurant and queue = v_reply and subject = p_id::text)
  then return false; end if; -- answered
  delete from event_queue
  where restaurant_id = v_restaurant and queue = 'inbox.voice' and id = p_id::text and replyto = v_reply
    and (leased_until is null or leased_until <= now());
  if found then return true; end if;
  return not exists ( -- held by the Assistant, or gone
    select 1 from event_queue
    where restaurant_id = v_restaurant and queue = 'inbox.voice' and id = p_id::text and replyto = v_reply);
end $$;

revoke all on function public.send_voice_command(text, date), public.cancel_voice_command(uuid)
  from public, anon, authenticated;
grant execute on function public.send_voice_command(text, date), public.cancel_voice_command(uuid)
  to authenticated, service_role;
