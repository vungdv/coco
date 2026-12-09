-- walk-in 4.2, 4.3 per restaurant, and restaurants 2.1, 2.2: add_order finds and creates within the caller's
-- restaurant. Run: supabase test db
begin;
select plan(11);

insert into public.restaurants (id, name) values ('00000000-0000-0000-0000-000000000002', 'Quán Hai');
insert into auth.users (id, email) values
  ('00000000-0000-0000-0000-0000000000e1', 'one@test'), ('00000000-0000-0000-0000-0000000000e2', 'two@test'),
  ('00000000-0000-0000-0000-0000000000e8', 'nobody@test');
insert into public.restaurant_members (user_id, restaurant_id) values
  ('00000000-0000-0000-0000-0000000000e1', '00000000-0000-0000-0000-000000000001'),
  ('00000000-0000-0000-0000-0000000000e2', '00000000-0000-0000-0000-000000000002');

create function pg_temp.add(name text, q int, k int) returns jsonb language sql as $$
  select public.add_order('2030-11-01', name, q, ('00000000-0000-0000-0000-' || lpad(k::text, 12, '0'))::uuid)
$$;
create function pg_temp.open_orders(r int) returns table (n int, total int) language sql security definer as $$
  select count(distinct o.id)::int, coalesce(sum(l.quantity), 0)::int
  from public.orders o left join public.order_lines l on l.order_id = o.id
  where o.delivery_date = '2030-11-01' and o.customer_id = 'lan' and not o.delivered and o.deleted_at is null
    and o.restaurant_id = ('00000000-0000-0000-0000-00000000000' || r)::uuid
$$;
create function pg_temp.as_user(sub text) returns void language sql as $$
  select set_config('request.jwt.claims', json_build_object('role', 'authenticated', 'sub', sub)::text, true)
$$;

set local role authenticated;

-- Main scenario: a member adds a walk-in order; it is created in their restaurant.
select pg_temp.as_user('00000000-0000-0000-0000-0000000000e1');
select is(pg_temp.add('Lan', 3, 1) ->> 'status', 'created', 'a member adds a walk-in order: created');
select is((select (n, total)::text from pg_temp.open_orders(1)), '(1,3)', 'it is restaurant 1''s order of 3');
select is(pg_temp.add('Lan', 3, 1) ->> 'status', 'replayed', '4.2: the same command again is a replay');
select is(pg_temp.add('lan ', 5, 2) ->> 'status', 'exists', '4.3: an open order with the same name already exists');

-- Given restaurant 1 has an open order for Lan, when restaurant 2 adds Lan the same day, then restaurant 2 gets its
-- own order (restaurants 2.1), and restaurant 1's order is neither returned nor changed.
select pg_temp.as_user('00000000-0000-0000-0000-0000000000e2');
select is(pg_temp.add('Lan', 2, 3) ->> 'status', 'created', 'restaurants 2.1: the same name in another restaurant is a new order');
select is((select (n, total)::text from pg_temp.open_orders(2)), '(1,2)', 'restaurants 2.1: restaurant 2''s order of 2');
select is((select (n, total)::text from pg_temp.open_orders(1)), '(1,3)', 'restaurants 2.1: restaurant 1''s order is unchanged');

-- Given restaurant 1 used a command id, when restaurant 2 sends the same id, then it is not a replay of restaurant 1's
-- line (restaurants 2.2): restaurant 2 has an open order for Lan, so the answer is its own 'exists'.
select is(pg_temp.add('Lan', 3, 1) ->> 'status', 'exists', 'restaurants 2.2: another restaurant''s command id is not a replay');
select is((pg_temp.add('Lan', 3, 1) -> 'order' ->> 'quantity')::int, 2, 'restaurants 2.2: the order returned is restaurant 2''s');
select is((select (n, total)::text from pg_temp.open_orders(1)), '(1,3)', 'restaurant 1''s order is still unchanged');

-- Given a signed-in person who is not a member, when they add, then they are refused (restaurants 1.3).
select pg_temp.as_user('00000000-0000-0000-0000-0000000000e8');
select throws_ok($$ select pg_temp.add('Lan', 1, 9) $$, '42501', 'forbidden', 'restaurants 1.3: a non-member is refused');

select * from finish();
rollback;
