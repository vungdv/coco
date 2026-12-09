-- restaurants task 8, rollout step 4 (restaurants design): no restaurant is assumed any more. Every temporary default
-- to the first restaurant goes, and so does the customer-day lock without a restaurant. Every caller now passes or
-- derives its restaurant: the Order and Voice Command APIs pass the key's (deployed by restaurants tasks 3 and 7), the
-- staff functions use my_restaurant_id() (tasks 4–6). voice_commands.restaurant_id keeps its default,
-- my_restaurant_id(): it is how the browser's insert gets the chef's restaurant.
alter table public.orders alter column restaurant_id drop default;
alter table public.order_lines alter column restaurant_id drop default;
alter table public.api_keys alter column restaurant_id drop default; -- the operator names the restaurant of each key

-- The ledger: p_restaurant_id must stay last with a default, because every parameter before it has one; a null is
-- refused (22023). Only the restaurant's customer-day lock is taken: every caller now takes that one.
create or replace function public.place_order_line(
  p_delivery_date date,
  p_op text default 'add',
  p_quantity int default null,       -- add/reduce: > 0, set: >= 0, cancel/delete/note: null
  p_customer_name text default null, -- required for add
  p_customer_id text default null,   -- caller's id (e.g. Zalo user id); defaults to the normalised name
  p_source text default 'api',
  p_external_id text default null,
  p_message text default '',
  p_placed_at timestamptz default null,
  p_created_by uuid default null,
  p_restaurant_id uuid default null -- required: the defaults before it force a default here; null is refused
) returns jsonb language plpgsql security definer set search_path = public as $$
declare
  v_customer_id text := coalesce(nullif(trim(p_customer_id), ''), lower(nullif(trim(p_customer_name), '')));
  v_line order_lines;
  v_order orders;
  v_sum int;
  v_delta int;
begin
  if p_restaurant_id is null then raise exception 'restaurant_id is required' using errcode = '22023'; end if;
  if v_customer_id is null then raise exception 'customer_id or customer_name is required' using errcode = '22023'; end if;
  if p_op = 'add' and nullif(trim(p_customer_name), '') is null then
    raise exception 'customer_name is required for add' using errcode = '22023'; end if;
  if not coalesce(p_op in ('add', 'reduce') and p_quantity > 0 or p_op = 'set' and p_quantity >= 0
          or p_op in ('cancel', 'delete') and p_quantity is null
          or p_op = 'note' and p_quantity is null and p_message ~ '\S', false) then
    raise exception 'invalid op/quantity: % %', p_op, p_quantity using errcode = '22023'; end if;

  -- Serialise one customer-day of one restaurant (order-ledger 2.5) and one idempotency key.
  perform pg_advisory_xact_lock(hashtext(p_restaurant_id || '|' || v_customer_id || '|' || p_delivery_date));
  if p_external_id is not null then
    perform pg_advisory_xact_lock(hashtext(p_restaurant_id || '|' || p_source || '|' || p_external_id));
    select * into v_line from order_lines
    where restaurant_id = p_restaurant_id and source = p_source and external_id = p_external_id;
    if found then -- 6.1, 6.2
      select * into v_order from orders where id = v_line.order_id;
      return jsonb_build_object(
        'status', case when v_line.op = p_op and v_line.requested_quantity is not distinct from p_quantity
          and v_line.message = coalesce(p_message, '') and v_order.delivery_date = p_delivery_date
          and v_order.customer_id = v_customer_id and (p_placed_at is null or v_line.placed_at = p_placed_at)
          then 'replayed' else 'conflict' end,
        'order', order_json(v_order.id), 'line', to_jsonb(v_line) - 'restaurant_id');
    end if;
  end if;

  select * into v_order from orders
  where restaurant_id = p_restaurant_id and customer_id = v_customer_id and delivery_date = p_delivery_date
    and not delivered and deleted_at is null;
  if not found then
    if p_op <> 'add' then -- 2.4: nothing open to adjust
      return jsonb_build_object('status', 'no_open_order', 'order', null, 'line', null);
    end if;
    insert into orders (restaurant_id, customer_id, customer_name, delivery_date) -- 1.3: also after a delivered order
    values (p_restaurant_id, v_customer_id, trim(p_customer_name), p_delivery_date) returning * into v_order;
  elsif nullif(trim(p_customer_name), '') is not null and v_order.customer_name <> trim(p_customer_name) then
    update orders set customer_name = trim(p_customer_name) where id = v_order.id; -- 5.4: latest name seen
  end if;

  select coalesce(sum(quantity), 0) into v_sum from order_lines where order_id = v_order.id;
  v_delta := case p_op
    when 'add' then p_quantity
    when 'reduce' then -least(p_quantity, v_sum) -- 2.1: clamp at 0
    when 'set' then p_quantity - v_sum
    when 'note' then 0                           -- 4.1: a note never changes the total
    else -v_sum                                  -- cancel, delete
  end;

  insert into order_lines (restaurant_id, order_id, source, external_id, op, requested_quantity, quantity, message,
                           placed_at, created_by)
  values (p_restaurant_id, v_order.id, p_source, p_external_id, p_op, p_quantity, v_delta, coalesce(p_message, ''),
          coalesce(p_placed_at, now()), p_created_by)
  returning * into v_line;
  if p_op = 'delete' then -- 3.1: hidden from the list and counts; the lines stay
    update orders set deleted_at = now(), deleted_by = p_source where id = v_order.id;
  end if;
  return jsonb_build_object('status', 'created', 'order', order_json(v_order.id), 'line', to_jsonb(v_line) - 'restaurant_id');
end $$;
revoke all on function public.place_order_line(date, text, int, text, text, text, text, text, timestamptz, uuid, uuid)
  from public, anon, authenticated;
grant execute on function public.place_order_line(date, text, int, text, text, text, text, text, timestamptz, uuid, uuid)
  to service_role;

-- Staff functions: the same bodies without the old lock.
create or replace function public.apply_order_command(
  p_order_id uuid, p_op text, p_quantity int, p_command_id uuid,
  p_note text default null -- op 'note' only: 1–500 characters
) returns jsonb language plpgsql security definer set search_path = public as $$
declare
  v_restaurant_id uuid := public.my_restaurant_id();
  v_order orders;
  v_note text := regexp_replace(p_note, '^\s+|\s+$', '', 'g');
begin
  if v_restaurant_id is null then raise exception 'forbidden' using errcode = '42501'; end if;
  if p_command_id is null or not coalesce(
       p_op = 'set' and p_quantity >= 0 and p_note is null
       or p_op in ('cancel', 'delete') and p_quantity is null and p_note is null
       or p_op = 'note' and p_quantity is null and length(v_note) between 1 and 500, false) then
    raise exception 'invalid command: % %', p_op, p_quantity using errcode = '22023'; end if;

  select * into v_order from orders where id = p_order_id and restaurant_id = v_restaurant_id;
  if not found then return jsonb_build_object('status', 'not_open', 'order', null, 'line', null); end if;

  -- A retry of a stored command is a replay (or a conflict) even if the order has since been deleted (F4, R10).
  if not exists (select 1 from order_lines
                 where restaurant_id = v_restaurant_id and source = 'staff' and external_id = p_command_id::text) then
    -- Take the restaurant's customer-day lock before checking the state, so a concurrent delivery can't slip in between
    -- and send the change to another open order of the same customer.
    perform pg_advisory_xact_lock(
      hashtext(v_restaurant_id || '|' || v_order.customer_id || '|' || v_order.delivery_date));
    select * into v_order from orders where id = p_order_id;
    if v_order.delivered or v_order.deleted_at is not null then -- F7
      return jsonb_build_object('status', 'not_open', 'order', null, 'line', null);
    end if;
  end if;

  return public.place_order_line(
    p_delivery_date => v_order.delivery_date, p_op => p_op, p_quantity => p_quantity,
    p_customer_id => v_order.customer_id, p_source => 'staff', p_external_id => p_command_id::text,
    p_message => coalesce(v_note, ''), p_created_by => auth.uid(), p_restaurant_id => v_restaurant_id);
end $$;

create or replace function public.add_order(p_delivery_date date, p_customer_name text, p_quantity int, p_command_id uuid)
returns jsonb language plpgsql security definer set search_path = public as $$
declare
  v_restaurant_id uuid := public.my_restaurant_id();
  v_name text := nullif(trim(p_customer_name), '');
  v_key text := lower(nullif(trim(p_customer_name), '')); -- the key place_order_line derives from a name (v2 D1)
  v_id uuid;
begin
  if v_restaurant_id is null then raise exception 'forbidden' using errcode = '42501'; end if;
  if p_delivery_date is null or p_command_id is null or v_name is null
      or not coalesce(p_quantity between 1 and 999, false) then
    raise exception 'invalid order: % %', p_delivery_date, p_quantity using errcode = '22023'; end if;

  -- The same customer-day lock as place_order_line, taken before looking, so two phones can't both create.
  perform pg_advisory_xact_lock(hashtext(v_restaurant_id || '|' || v_key || '|' || p_delivery_date));

  -- A retry of a stored command goes straight to place_order_line, which answers replayed or conflict (U2).
  if not exists (select 1 from order_lines
                 where restaurant_id = v_restaurant_id and source = 'staff' and external_id = p_command_id::text) then
    select id into v_id from orders
    where restaurant_id = v_restaurant_id and customer_id = v_key and delivery_date = p_delivery_date
      and not delivered and deleted_at is null;
    if found then
      return jsonb_build_object('status', 'exists', 'order', order_json(v_id), 'line', null);
    end if;
  end if;

  return public.place_order_line(
    p_delivery_date => p_delivery_date, p_op => 'add', p_quantity => p_quantity, p_customer_name => v_name,
    p_customer_id => v_key, p_source => 'staff', p_external_id => p_command_id::text,
    p_message => '', p_created_by => auth.uid(), p_restaurant_id => v_restaurant_id);
end $$;

-- Voice Command API: the restaurant is required.
drop function public.claim_voice_command(uuid);
create function public.claim_voice_command(
  p_restaurant_id uuid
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

drop function public.finish_voice_command(uuid, text, jsonb, uuid);
create function public.finish_voice_command(
  p_id uuid, p_status text, p_result jsonb,
  p_restaurant_id uuid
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
