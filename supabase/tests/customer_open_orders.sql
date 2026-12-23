-- order-ledger 11.1-11.5 (ADR-0039): an integration reads one customer's open orders from a day on, as they stand now or
-- as they stood just before a time. Run: supabase test db
begin;
select plan(24);

insert into public.restaurants (id, name) values ('00000000-0000-0000-0000-000000000002', 'Quán Hai');

create function pg_temp.place(r int, d date, op text, q int, ext text, at timestamptz, cid text default 'zalo:1',
  opens boolean default false)
returns jsonb language sql as $$
  select public.place_order_line(p_delivery_date => d, p_op => op, p_quantity => q, p_customer_name => 'Lan',
    p_customer_id => cid, p_source => 'zalo', p_external_id => ext, p_message => case when op = 'note' then 'ít cơm' else '' end,
    p_placed_at => at, p_restaurant_id => ('00000000-0000-0000-0000-00000000000' || r)::uuid, p_note_opens => opens)
$$;
create function pg_temp.read(r int, d date, at timestamptz default null, cid text default 'zalo:1')
returns jsonb language sql as $$
  select public.customer_open_orders(('00000000-0000-0000-0000-00000000000' || r)::uuid, cid, d, at)
$$;
create function pg_temp.days(answer jsonb) returns text[] language sql as $$
  select coalesce(array_agg(o->>'delivery_date' order by n), '{}') from jsonb_array_elements(answer) with ordinality a(o, n)
$$;

-- Lan (zalo:1) in restaurant 1: Jul 5 has 4 portions; Jul 3 had 5 at 09:00, then 2 fewer at 10:00.
select pg_temp.place(1, '2030-07-05', 'add', 4, 'a5', '2030-07-01 08:00+07');
select pg_temp.place(1, '2030-07-03', 'add', 5, 'a3', '2030-07-01 09:00+07');
select pg_temp.place(1, '2030-07-03', 'reduce', 2, 'r3', '2030-07-01 10:00+07');

-- Main scenario 11.1: now, earliest day first, with day and total only
select is(pg_temp.days(pg_temp.read(1, '2030-07-01')), array['2030-07-03', '2030-07-05'],
  '11.1: Given open orders on Jul 3 and Jul 5, When read from Jul 1, Then both, earliest day first');
select is((pg_temp.read(1, '2030-07-01'))->0->>'quantity', '3', '11.1: Then Jul 3 has its total now');
select is(pg_temp.days(pg_temp.read(1, '2030-07-04')), array['2030-07-05'],
  '11.1: When read from Jul 4, Then an order before that day is left out');
select is(pg_temp.days(pg_temp.read(1, '2030-07-05')), array['2030-07-05'], '11.1: Then the day named itself counts');
select is((select array_agg(k order by k) from jsonb_object_keys((pg_temp.read(1, '2030-07-01'))->0) k),
  array['delivery_date', 'id', 'portion_lines', 'quantity'],
  '11.3: Then an order carries its id, day, total and portion lines: no lines, messages or names');

-- Main scenario 11.2: as they stood just before a time
select is((pg_temp.read(1, '2030-07-01', '2030-07-01 10:00+07'))->0->>'quantity', '5',
  '11.2: Given a reduce placed at 10:00, When read as of 10:00, Then it is not counted: before means strictly before');
select is((pg_temp.read(1, '2030-07-01', '2030-07-01 10:00:01+07'))->0->>'quantity', '3',
  '11.2: When read as of a second later, Then it is counted');
select is(pg_temp.days(pg_temp.read(1, '2030-07-01', '2030-07-01 08:30+07')), array['2030-07-05'],
  '11.2: Given Jul 3''s first line came at 09:00, When read as of 08:30, Then Jul 3 is not in the answer');
select is(pg_temp.read(1, '2030-07-01', '2030-07-01 07:00+07'), '[]'::jsonb,
  '11.2, 11.4: When read as of a time before every line, Then an empty list');

-- 11.2: delivered or deleted after the time still counts; before it does not
select pg_temp.place(1, '2030-07-08', 'add', 2, 'd8', '2030-07-01 08:00+07');
update public.orders set delivered = true, delivered_at = '2030-07-08 11:00+07'
  where customer_id = 'zalo:1' and delivery_date = '2030-07-08';
select ok(not ('2030-07-08' = any(pg_temp.days(pg_temp.read(1, '2030-07-01'))))),
  '11.1: Given Jul 8 is delivered, When read now, Then it is not open';
select ok('2030-07-08' = any(pg_temp.days(pg_temp.read(1, '2030-07-01', '2030-07-08 10:00+07'))),
  '11.2: When read as of a time before it was delivered, Then it still appears');
select ok(not ('2030-07-08' = any(pg_temp.days(pg_temp.read(1, '2030-07-01', '2030-07-08 12:00+07')))),
  '11.2: When read as of a time after it was delivered, Then it does not');

select pg_temp.place(1, '2030-07-09', 'add', 1, 'x9', '2030-07-01 08:00+07');
update public.orders set deleted_at = '2030-07-02 08:00+07' where customer_id = 'zalo:1' and delivery_date = '2030-07-09';
select ok(not ('2030-07-09' = any(pg_temp.days(pg_temp.read(1, '2030-07-01'))))),
  '11.1: Given Jul 9 is deleted, When read now, Then it is not open';
select ok('2030-07-09' = any(pg_temp.days(pg_temp.read(1, '2030-07-01', '2030-07-01 20:00+07'))),
  '11.2: When read as of a time before it was deleted, Then it still appears');
select ok(not ('2030-07-09' = any(pg_temp.days(pg_temp.read(1, '2030-07-01', '2030-07-02 09:00+07')))),
  '11.2: When read as of a time after it was deleted, Then it does not');

-- 11.3: how many lines change portions, so an order that holds only notes can be told
select pg_temp.place(1, '2030-07-12', 'note', null, 'n12', '2030-07-01 08:00+07', opens => true);
select is((select o->>'portion_lines' from jsonb_array_elements(pg_temp.read(1, '2030-07-12')) o), '0',
  '11.3: Given an order a note opened, Then it is listed with 0 portion lines and a total of 0');
select pg_temp.place(1, '2030-07-12', 'add', 1, 'a12', '2030-07-01 09:00+07');
select is((select o->>'portion_lines' from jsonb_array_elements(pg_temp.read(1, '2030-07-12')) o), '1',
  '11.3: Given an add after the note, Then it has 1 portion line');
select is((select o->>'portion_lines' from jsonb_array_elements(pg_temp.read(1, '2030-07-12', '2030-07-01 08:30+07')) o), '0',
  '11.2, 11.3: When read as of a time before the add, Then only the note counts');

-- Edge cases: another customer, another restaurant, none
select pg_temp.place(1, '2030-07-03', 'add', 7, 'b3', '2030-07-01 09:00+07', cid => 'zalo:2');
select pg_temp.place(2, '2030-07-03', 'add', 9, 'c3', '2030-07-01 09:00+07');
select is((pg_temp.read(1, '2030-07-03'))->0->>'quantity', '3',
  '11.1: Given another customer and another restaurant also have Jul 3 orders, Then only Lan''s in this restaurant');
select is(pg_temp.days(pg_temp.read(2, '2030-07-01')), array['2030-07-03'],
  'restaurants 2.1: Then restaurant 2 sees only its own order for the same customer id');
select is(pg_temp.read(1, '2030-07-01', null, 'zalo:404'), '[]'::jsonb, '11.4: Given a customer with no order, Then an empty list');

-- Error conditions
select throws_ok($$ select public.customer_open_orders(null, 'zalo:1', '2030-07-01') $$, '22023', null,
  'a read with no restaurant is refused');
select throws_ok($$ select public.customer_open_orders('00000000-0000-0000-0000-000000000001', ' ', '2030-07-01') $$, '22023', null,
  '11.5: a read with no customer is refused');

-- Q-SEC-1: only the Order API (service_role) may read through it
set local role authenticated;
select throws_ok($$ select public.customer_open_orders('00000000-0000-0000-0000-000000000001', 'zalo:1', '2030-07-01') $$,
  '42501', null, 'a signed-in user cannot call it, so no one reads another restaurant''s orders');
reset role;

select * from finish();
rollback;
