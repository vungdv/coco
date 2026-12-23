-- order-ledger story 11 (ADR-0039): an integration reads one customer's open orders from a day on, in the key's
-- restaurant, earliest day first. With p_placed_before it reads them as they stood just before that time: an order
-- counts if it was neither delivered nor deleted before it and had a line placed before it, and its total is the sum of
-- those lines' changes (11.2). Each order says how many of those lines change portions, so a caller can tell an order
-- that holds only notes (11.3). No line, message or name leaves the function.
--
-- Read only, so it runs as its caller; only service_role (the Order API) may call it, as for place_order_line.
create function public.customer_open_orders(
  p_restaurant_id uuid,
  p_customer_id text,
  p_from date,
  p_placed_before timestamptz default null -- null: as the orders are now
) returns jsonb language plpgsql stable security invoker set search_path = public as $$
begin
  if p_restaurant_id is null then raise exception 'restaurant_id is required' using errcode = '22023'; end if;
  if nullif(trim(p_customer_id), '') is null then raise exception 'customer_id is required' using errcode = '22023'; end if;
  if p_from is null then raise exception 'from is required' using errcode = '22023'; end if;

  return coalesce((
    select jsonb_agg(jsonb_build_object(
        'id', o.id, 'delivery_date', o.delivery_date, 'quantity', l.total, 'portion_lines', l.portion_lines)
      order by o.delivery_date)
    from orders o
    cross join lateral (
      select count(*) as lines, coalesce(sum(x.quantity), 0)::int as total,
             (count(*) filter (where x.op in ('add', 'reduce', 'set', 'cancel')))::int as portion_lines
      from order_lines x
      where x.order_id = o.id and x.restaurant_id = o.restaurant_id
        and (p_placed_before is null or x.placed_at < p_placed_before)
    ) l
    where o.restaurant_id = p_restaurant_id and o.customer_id = trim(p_customer_id) and o.delivery_date >= p_from
      and l.lines > 0
      and case when p_placed_before is null then not o.delivered and o.deleted_at is null
               -- 11.2: open at that time. A delivered order with no time is taken as delivered long before.
               else not (o.delivered and coalesce(o.delivered_at, '-infinity') < p_placed_before)
                    and (o.deleted_at is null or o.deleted_at >= p_placed_before) end
  ), '[]'::jsonb);
end $$;
revoke all on function public.customer_open_orders(uuid, text, date, timestamptz) from public, anon, authenticated;
grant execute on function public.customer_open_orders(uuid, text, date, timestamptz) to service_role;
