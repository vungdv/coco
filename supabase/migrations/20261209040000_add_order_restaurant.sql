-- restaurants task 6, the walk-in delta (ADR-0016): add_order finds, locks and creates within the caller's restaurant.
-- Another restaurant's open order for the same name is not seen: this restaurant gets its own (restaurants 2.1), and
-- a command id is a repeat only within the restaurant (2.2). Same signature and grants, so the deployed web keeps
-- working.
--
-- Locks: until restaurants task 8 the ledger takes the restaurant-less customer-day lock, then the restaurant's.
-- This takes both in the same order, as apply_order_command does.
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

  -- The same customer-day locks as place_order_line, taken before looking, so two phones can't both create.
  perform pg_advisory_xact_lock(hashtext(v_key || '|' || p_delivery_date)); -- dropped in task 8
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
revoke all on function public.add_order(date, text, int, uuid) from public, anon, authenticated;
grant execute on function public.add_order(date, text, int, uuid) to authenticated;
