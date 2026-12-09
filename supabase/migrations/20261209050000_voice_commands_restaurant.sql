-- restaurants task 7, the voice-commands delta (ADR-0016): every spoken command belongs to the restaurant of the chef
-- who said it, and the Assistant claims and finishes only its key's restaurant's commands, with only that
-- restaurant's orders as context (restaurants 1.1, 1.2, 3.2).
--
-- Rollout steps 1–2 (restaurants design): the column is added with the first restaurant as a constant default, which
-- fills existing rows without an UPDATE; then its default becomes the caller's restaurant, so the deployed web, which
-- inserts only transcript and delivery_date, keeps working. The new p_restaurant_id of claim and finish defaults to
-- the first restaurant, so the deployed Voice Command API keeps working until the new one is deployed.
-- Task 8 removes those two parameter defaults.
alter table public.voice_commands
  add column restaurant_id uuid not null default '00000000-0000-0000-0000-000000000001'
    references public.restaurants (id);
alter table public.voice_commands alter column restaurant_id set default public.my_restaurant_id();
-- The browser may still insert only transcript and delivery_date (column grants unchanged): it cannot choose a
-- restaurant.

drop index public.voice_commands_claim_idx;
create index voice_commands_claim_idx on public.voice_commands (restaurant_id, created_at)
  where status in ('queued', 'processing');

-- A member inserts, reads and dismisses only their own commands, and only while they belong to that restaurant (1.4).
drop policy staff_insert on public.voice_commands;
drop policy staff_select_own on public.voice_commands;
drop policy staff_dismiss on public.voice_commands;
create policy staff_insert on public.voice_commands for insert to authenticated
  with check (restaurant_id = (select public.my_restaurant_id()) and created_by = auth.uid());
create policy staff_select_own on public.voice_commands for select to authenticated
  using (restaurant_id = (select public.my_restaurant_id()) and created_by = auth.uid());
create policy staff_dismiss on public.voice_commands for update to authenticated
  using (restaurant_id = (select public.my_restaurant_id()) and created_by = auth.uid() and status = 'queued')
  with check (status = 'dismissed');

-- Voice Command API (Edge Function, service role), for the key's restaurant. Claim the oldest queued command, or one
-- whose claim is older than 2 minutes (W14). `skip locked` hands each command to one caller only (W13).
-- Returns {command, orders} or null when there is nothing to do.
drop function public.claim_voice_command();
create function public.claim_voice_command(
  p_restaurant_id uuid default '00000000-0000-0000-0000-000000000001' -- temporary default: restaurants task 8
) returns jsonb language plpgsql security definer set search_path = public as $$
declare v voice_commands;
begin
  if p_restaurant_id is null then raise exception 'restaurant_id is required' using errcode = '22023'; end if;
  update voice_commands set status = 'processing', claimed_at = now()
  where id = (
    select id from voice_commands
    where restaurant_id = p_restaurant_id
      and (status = 'queued' or (status = 'processing' and claimed_at < now() - interval '2 minutes'))
    order by created_at, id limit 1 for update skip locked)
  returning * into v;
  if not found then return null; end if;
  return jsonb_build_object(
    'command', jsonb_build_object('id', v.id, 'transcript', v.transcript, 'delivery_date', v.delivery_date,
      'created_at', v.created_at),
    -- the context for name matching (E7): that day's orders of the restaurant that are not deleted
    'orders', coalesce((
      select jsonb_agg(jsonb_build_object('customer_id', o.customer_id, 'customer_name', o.customer_name,
        'quantity', (select coalesce(sum(l.quantity), 0) from order_lines l where l.order_id = o.id),
        'delivered', o.delivered) order by o.created_at)
      from orders o where o.restaurant_id = p_restaurant_id and o.delivery_date = v.delivery_date
        and (o.deleted_at is null
          -- a re-claimed delete must still find its customer, so the replay is reported as done (W11)
          or exists (select 1 from order_lines l
                     where l.order_id = o.id and l.source = 'voice' and l.external_id = v.id::text))), '[]'::jsonb));
end $$;

-- Record the outcome of a claimed command of the key's restaurant. Returns the command, or null when it is not
-- processing or belongs to another restaurant (→ 409, the same answer: restaurants 1.2).
drop function public.finish_voice_command(uuid, text, jsonb);
create function public.finish_voice_command(
  p_id uuid, p_status text, p_result jsonb,
  p_restaurant_id uuid default '00000000-0000-0000-0000-000000000001' -- temporary default: restaurants task 8
) returns jsonb language plpgsql security definer set search_path = public as $$
declare v voice_commands;
begin
  if p_restaurant_id is null then raise exception 'restaurant_id is required' using errcode = '22023'; end if;
  if p_status not in ('done', 'failed') then
    raise exception 'status must be done or failed' using errcode = '22023'; end if;
  update voice_commands set status = p_status, result = p_result
  where id = p_id and restaurant_id = p_restaurant_id and status = 'processing' returning * into v;
  if not found then return null; end if;
  return to_jsonb(v) - 'created_by' - 'restaurant_id';
end $$;

revoke all on function public.claim_voice_command(uuid) from public, anon, authenticated;
revoke all on function public.finish_voice_command(uuid, text, jsonb, uuid) from public, anon, authenticated;
grant execute on function public.claim_voice_command(uuid) to service_role;
grant execute on function public.finish_voice_command(uuid, text, jsonb, uuid) to service_role;
