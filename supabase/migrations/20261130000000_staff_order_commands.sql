-- spec v4 step 1: row commands. Staff change one order (picked by touch) through apply_order_command (F3).
-- Additive: the Order API, the Voice Command API and older web builds keep working.

-- F5: who made a line. Null for Order API lines and for every line before v4.
alter table public.order_lines add column created_by uuid references auth.users (id) on delete set null;

-- Same body as spec v3, plus a trailing p_created_by written in the INSERT (lines are never updated, v2 D3).
-- A new argument means a new signature, so the old one is dropped to keep named calls unambiguous.
drop function public.place_order_line(date, text, int, text, text, text, text, text, timestamptz);
create function public.place_order_line(
  p_delivery_date date,
  p_op text default 'add',
  p_quantity int default null,       -- add/reduce: > 0, set: >= 0, cancel/delete: null
  p_customer_name text default null, -- required for add
  p_customer_id text default null,   -- D1: caller's id (e.g. Zalo user id); defaults to the normalised name
  p_source text default 'api',
  p_external_id text default null,
  p_message text default '',
  p_placed_at timestamptz default null,
  p_created_by uuid default null     -- spec v4 F5
) returns jsonb language plpgsql security definer set search_path = public as $$
declare
  v_customer_id text := coalesce(nullif(trim(p_customer_id), ''), lower(nullif(trim(p_customer_name), '')));
  v_line order_lines;
  v_order orders;
  v_sum int;
  v_delta int;
begin
  if v_customer_id is null then raise exception 'customer_id or customer_name is required' using errcode = '22023'; end if;
  if p_op = 'add' and nullif(trim(p_customer_name), '') is null then
    raise exception 'customer_name is required for add' using errcode = '22023'; end if;
  if not coalesce(p_op in ('add', 'reduce') and p_quantity > 0 or p_op = 'set' and p_quantity >= 0
          or p_op in ('cancel', 'delete') and p_quantity is null, false) then
    raise exception 'invalid op/quantity: % %', p_op, p_quantity using errcode = '22023'; end if;

  -- Serialise one customer-day (V12) and one idempotency key.
  perform pg_advisory_xact_lock(hashtext(v_customer_id || '|' || p_delivery_date));
  if p_external_id is not null then
    perform pg_advisory_xact_lock(hashtext(p_source || '|' || p_external_id));
    select * into v_line from order_lines where source = p_source and external_id = p_external_id;
    if found then -- D4
      select * into v_order from orders where id = v_line.order_id;
      return jsonb_build_object(
        'status', case when v_line.op = p_op and v_line.requested_quantity is not distinct from p_quantity
          and v_line.message = coalesce(p_message, '') and v_order.delivery_date = p_delivery_date
          and v_order.customer_id = v_customer_id and (p_placed_at is null or v_line.placed_at = p_placed_at)
          then 'replayed' else 'conflict' end,
        'order', order_json(v_order.id), 'line', to_jsonb(v_line));
    end if;
  end if;

  select * into v_order from orders
  where customer_id = v_customer_id and delivery_date = p_delivery_date and not delivered and deleted_at is null;
  if not found then
    if p_op <> 'add' then -- D6: nothing open to adjust
      return jsonb_build_object('status', 'no_open_order', 'order', null, 'line', null);
    end if;
    insert into orders (customer_id, customer_name, delivery_date) -- D2: also after a delivered order (V8)
    values (v_customer_id, trim(p_customer_name), p_delivery_date) returning * into v_order;
  elsif nullif(trim(p_customer_name), '') is not null and v_order.customer_name <> trim(p_customer_name) then
    update orders set customer_name = trim(p_customer_name) where id = v_order.id; -- latest name seen
  end if;

  select coalesce(sum(quantity), 0) into v_sum from order_lines where order_id = v_order.id;
  v_delta := case p_op
    when 'add' then p_quantity
    when 'reduce' then -least(p_quantity, v_sum) -- D5: clamp at 0
    when 'set' then p_quantity - v_sum
    else -v_sum                                  -- cancel, delete
  end;

  insert into order_lines (order_id, source, external_id, op, requested_quantity, quantity, message, placed_at, created_by)
  values (v_order.id, p_source, p_external_id, p_op, p_quantity, v_delta, coalesce(p_message, ''),
          coalesce(p_placed_at, now()), p_created_by)
  returning * into v_line;
  if p_op = 'delete' then -- E8: hidden from the list and counts; the lines stay (D3)
    update orders set deleted_at = now(), deleted_by = p_source where id = v_order.id;
  end if;
  return jsonb_build_object('status', 'created', 'order', order_json(v_order.id), 'line', to_jsonb(v_line));
end $$;
revoke all on function public.place_order_line(date, text, int, text, text, text, text, text, timestamptz, uuid)
  from public, anon, authenticated;
grant execute on function public.place_order_line(date, text, int, text, text, text, text, text, timestamptz, uuid)
  to service_role;

-- spec v4 F1–F7: a staff command on one order, by id. Returns the place_order_line shape {status, order, line},
-- with status 'not_open' when the order is missing, delivered or deleted (nothing stored).
create function public.apply_order_command(p_order_id uuid, p_op text, p_quantity int, p_command_id uuid)
returns jsonb language plpgsql security definer set search_path = public as $$
declare
  v_order orders;
begin
  if not public.is_staff() then raise exception 'forbidden' using errcode = '42501'; end if;
  if p_command_id is null or not coalesce(p_op = 'set' and p_quantity >= 0
       or p_op in ('cancel', 'delete') and p_quantity is null, false) then
    raise exception 'invalid command: % %', p_op, p_quantity using errcode = '22023'; end if;

  select * into v_order from orders where id = p_order_id;
  if not found then return jsonb_build_object('status', 'not_open', 'order', null, 'line', null); end if;

  -- A retry of a stored command is a replay (or a conflict) even if the order has since been deleted (F4, R10).
  if not exists (select 1 from order_lines where source = 'staff' and external_id = p_command_id::text) then
    -- Take the customer-day lock before checking the state, so a concurrent delivery can't slip in between
    -- and send the change to another open order of the same customer.
    perform pg_advisory_xact_lock(hashtext(v_order.customer_id || '|' || v_order.delivery_date));
    select * into v_order from orders where id = p_order_id;
    if v_order.delivered or v_order.deleted_at is not null then -- F7
      return jsonb_build_object('status', 'not_open', 'order', null, 'line', null);
    end if;
  end if;

  return public.place_order_line(
    p_delivery_date => v_order.delivery_date, p_op => p_op, p_quantity => p_quantity,
    p_customer_id => v_order.customer_id, p_source => 'staff', p_external_id => p_command_id::text,
    p_message => '', p_created_by => auth.uid());
end $$;
revoke all on function public.apply_order_command(uuid, text, int, uuid) from public, anon, authenticated;
grant execute on function public.apply_order_command(uuid, text, int, uuid) to authenticated;
