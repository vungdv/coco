-- restaurants task 5, the row-commands delta (ADR-0016): apply_order_command finds the order and any replayed line
-- within the caller's restaurant, and places the line there. An order of another restaurant answers not_open, as one
-- that does not exist (restaurants 1.2). Same signature and grants, so the deployed web keeps working.
--
-- Locks: until restaurants task 8 the ledger takes the restaurant-less customer-day lock, then the restaurant's.
-- This takes both in the same order, so it never waits on add_order (which still takes only the old one) while
-- holding a lock add_order needs next.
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
    -- Take the customer-day lock before checking the state, so a concurrent delivery can't slip in between
    -- and send the change to another open order of the same customer.
    perform pg_advisory_xact_lock(hashtext(v_order.customer_id || '|' || v_order.delivery_date)); -- dropped in task 8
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
revoke all on function public.apply_order_command(uuid, text, int, uuid, text) from public, anon, authenticated;
grant execute on function public.apply_order_command(uuid, text, int, uuid, text) to authenticated;
