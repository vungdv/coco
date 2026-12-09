-- restaurants task 3, the order-ledger delta (ADR-0016): every order, line and API key belongs to one restaurant, and
-- the ledger finds, locks and creates only within it (restaurants 1.1, 2.1, 2.2, 3.1).
--
-- Rollout steps 1–2 (restaurants design): the new columns and the new p_restaurant_id default to the first restaurant,
-- so the staff RPCs of row-commands, walk-in and voice-commands (not changed yet) keep working. A constant default
-- fills existing rows without an UPDATE, so the immutable order lines are not rewritten. Task 8 removes the defaults.
alter table public.orders
  add column restaurant_id uuid not null default '00000000-0000-0000-0000-000000000001' references public.restaurants (id);
alter table public.order_lines
  add column restaurant_id uuid not null default '00000000-0000-0000-0000-000000000001';
alter table public.api_keys
  add column restaurant_id uuid not null default '00000000-0000-0000-0000-000000000001' references public.restaurants (id);

-- A line always belongs to its order's restaurant.
alter table public.orders add constraint orders_id_restaurant_key unique (id, restaurant_id);
alter table public.order_lines add constraint order_lines_order_restaurant_fkey
  foreign key (order_id, restaurant_id) references public.orders (id, restaurant_id) on delete cascade;

-- 2.2: idempotency keys, and 2.1: open orders, are per restaurant. restaurant_id goes last, so the staff RPCs that
-- still look up without it (until tasks 5–7) keep using these indexes.
alter table public.order_lines drop constraint order_lines_source_external_id_key;
alter table public.order_lines add constraint order_lines_source_external_id_restaurant_key
  unique (source, external_id, restaurant_id);
drop index public.orders_one_open_idx;
create unique index orders_one_open_idx on public.orders (delivery_date, customer_id, restaurant_id)
  where not delivered and deleted_at is null;

-- 1.1: staff read only their restaurant. Staff never insert or delete orders directly (no caller), so those go.
drop policy staff_select on public.orders;
create policy staff_select on public.orders for select to authenticated
  using (restaurant_id = (select public.my_restaurant_id()));
drop policy staff_insert on public.orders;
drop policy staff_delete on public.orders;
revoke insert, delete on public.orders from authenticated;
drop policy staff_select on public.order_lines;
create policy staff_select on public.order_lines for select to authenticated
  using (restaurant_id = (select public.my_restaurant_id()));

-- The Order API's order JSON is unchanged: the restaurant comes from the key and is not echoed.
create or replace function public.order_json(p_id uuid) returns jsonb language sql stable set search_path = public as $$
  select (to_jsonb(o) - 'restaurant_id') || jsonb_build_object('quantity',
    (select coalesce(sum(l.quantity), 0) from order_lines l where l.order_id = o.id))
  from orders o where o.id = p_id
$$;

-- Same as the order-notes version, plus a trailing p_restaurant_id used in every lookup, lock and insert.
-- A new argument means a new signature, so the old one is dropped to keep named calls unambiguous.
drop function public.place_order_line(date, text, int, text, text, text, text, text, timestamptz, uuid);
create function public.place_order_line(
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
  p_restaurant_id uuid default '00000000-0000-0000-0000-000000000001' -- temporary default: restaurants task 8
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
  -- The restaurant-less customer-day lock is the one apply_order_command and add_order still take before calling
  -- here; it is kept until they take the restaurant's (restaurants tasks 5, 6), then dropped in task 8.
  perform pg_advisory_xact_lock(hashtext(v_customer_id || '|' || p_delivery_date));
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
