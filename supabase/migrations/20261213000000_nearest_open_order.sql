-- order-ledger task 8 (requirements 9.1, 9.2): when the caller opts in (p_nearest_open), a reduce, set or cancel for a
-- day on which the customer has no open order goes to the customer's nearest open order after that day, in the same
-- restaurant; the answer's order carries that order's delivery_date. With none on or after that day, the answer stays
-- no_open_order. delete and note are never redirected. Without the opt-in the behaviour is unchanged, so the voice
-- commands keep their no_open_order answer (voice-commands 3.2, 4.6); the Zalo publisher opts in (zalo-intake 4.8).
-- A new trailing argument changes the signature, so the old function is dropped and the grants set again.
-- A replay of a line that went to a later day is still a replay (the stored order is on a later day than asked).
drop function public.place_order_line(date, text, int, text, text, text, text, text, timestamptz, uuid, uuid);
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
  p_restaurant_id uuid default null, -- required: the defaults before it force a default here; null is refused
  p_nearest_open boolean default false -- 9.1: reduce, set, cancel with no open order that day go to the next open one
) returns jsonb language plpgsql security definer set search_path = public as $$
declare
  v_customer_id text := coalesce(nullif(trim(p_customer_id), ''), lower(nullif(trim(p_customer_name), '')));
  v_line order_lines;
  v_order orders;
  v_next orders;
  v_day date := p_delivery_date;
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

  -- Lock order, for every caller: the requested day, then (9.1) later days in ascending order, then the idempotency
  -- key. The key is last because add_order and apply_order_command take the day first and reach the key from there.
  perform pg_advisory_xact_lock(hashtext(p_restaurant_id || '|' || v_customer_id || '|' || p_delivery_date)); -- 2.5

  select * into v_order from orders
  where restaurant_id = p_restaurant_id and customer_id = v_customer_id and delivery_date = p_delivery_date
    and not delivered and deleted_at is null;
  if not found and p_nearest_open and p_op in ('reduce', 'set', 'cancel') then
    -- 9.1: nothing open that day, so look for the customer's nearest open order after it. Each later day's lock is
    -- taken in ascending day order (never back), and the order is read again under the lock: one delivered or
    -- deleted meanwhile is skipped. Nothing found leaves v_order unset: the replay check and 9.2 answer below.
    loop
      select * into v_next from orders
      where restaurant_id = p_restaurant_id and customer_id = v_customer_id and delivery_date > v_day
        and not delivered and deleted_at is null
      order by delivery_date limit 1;
      exit when not found;
      perform pg_advisory_xact_lock(hashtext(p_restaurant_id || '|' || v_customer_id || '|' || v_next.delivery_date));
      select * into v_order from orders where id = v_next.id and not delivered and deleted_at is null;
      exit when found;
      v_day := v_next.delivery_date;
    end loop;
  end if;

  if p_external_id is not null then -- one idempotency key at a time
    perform pg_advisory_xact_lock(hashtext(p_restaurant_id || '|' || p_source || '|' || p_external_id));
    select * into v_line from order_lines
    where restaurant_id = p_restaurant_id and source = p_source and external_id = p_external_id;
    if found then -- 6.1, 6.2
      select * into v_order from orders where id = v_line.order_id;
      return jsonb_build_object(
        'status', case when v_line.op = p_op and v_line.requested_quantity is not distinct from p_quantity
          and v_line.message = coalesce(p_message, '') and (v_order.delivery_date = p_delivery_date
          or p_nearest_open and p_op in ('reduce', 'set', 'cancel') and v_order.delivery_date > p_delivery_date) -- 9.1
          and v_order.customer_id = v_customer_id and (p_placed_at is null or v_line.placed_at = p_placed_at)
          then 'replayed' else 'conflict' end,
        'order', order_json(v_order.id), 'line', to_jsonb(v_line) - 'restaurant_id');
    end if;
  end if;

  if v_order.id is null then
    if p_op <> 'add' then -- 2.4, 9.2: nothing open to adjust
      return jsonb_build_object('status', 'no_open_order', 'order', null, 'line', null);
    end if;
    insert into orders (restaurant_id, customer_id, customer_name, delivery_date) -- 1.3: also after a delivered order
    values (p_restaurant_id, v_customer_id, trim(p_customer_name), p_delivery_date) returning * into v_order;
  end if;
  if nullif(trim(p_customer_name), '') is not null and v_order.customer_name <> trim(p_customer_name) then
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
revoke all on function public.place_order_line(date, text, int, text, text, text, text, text, timestamptz, uuid, uuid, boolean)
  from public, anon, authenticated;
grant execute on function public.place_order_line(date, text, int, text, text, text, text, text, timestamptz, uuid, uuid, boolean)
  to service_role;
