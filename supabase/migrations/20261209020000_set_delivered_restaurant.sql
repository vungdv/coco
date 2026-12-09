-- restaurants task 4, the order-board delta (ADR-0016): set_delivered changes only an order of the caller's
-- restaurant. An order of another restaurant is left as is, with no error, exactly like an id that does not exist
-- (restaurants 1.2). Same signature and grants, so the deployed web keeps working.
create or replace function public.set_delivered(p_id uuid, p_delivered boolean) returns void
language plpgsql security definer set search_path = '' as $$
declare
  v_restaurant_id uuid := public.my_restaurant_id();
begin
  if v_restaurant_id is null then raise exception 'forbidden' using errcode = '42501'; end if;
  update public.orders set
    delivered = p_delivered,
    delivered_at = case when p_delivered then now() else null end,
    delivered_by = case when p_delivered then auth.uid() else null end
  where id = p_id and restaurant_id = v_restaurant_id;
end $$;
revoke all on function public.set_delivered(uuid, boolean) from public, anon;
grant execute on function public.set_delivered(uuid, boolean) to authenticated;
