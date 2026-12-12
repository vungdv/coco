-- order-ledger 9.1, 9.2: a reduce, set or cancel for a day with no open order goes to the nearest later open order.
-- Run: supabase test db
begin;
select plan(30);

insert into public.restaurants (id, name) values ('00000000-0000-0000-0000-000000000002', 'Quán Hai');

-- nearest: whether the caller opts in to 9.1 (the Zalo publisher does; the voice worker does not)
create function pg_temp.place(r int, d date, op text, q int, name text, ext text default null, nearest boolean default true)
returns jsonb language sql as $$
  select public.place_order_line(d, op, q, name, null, 'zalo', ext, '', null, null,
    ('00000000-0000-0000-0000-00000000000' || r)::uuid, nearest)
$$;
create function pg_temp.total(r int, d date, cid text default 'lan') returns int language sql as $$
  select coalesce(sum(l.quantity), 0)::int from public.order_lines l join public.orders o on o.id = l.order_id
  where o.delivery_date = d and o.customer_id = cid and o.deleted_at is null and not o.delivered
    and o.restaurant_id = ('00000000-0000-0000-0000-00000000000' || r)::uuid
$$;

-- Lan has open orders on Jul 3 (5) and Jul 5 (7) in restaurant 1; no order on Jul 1, 2 or 4.
select pg_temp.place(1, '2030-07-03', 'add', 5, 'Lan', 'a3');
select pg_temp.place(1, '2030-07-05', 'add', 7, 'Lan', 'a5');

-- Main scenario 9.1
create temp table r1 as select pg_temp.place(1, '2030-07-01', 'reduce', 2, 'Lan', 'r1') as r;
select is((select r->>'status' from r1), 'created',
  '9.1: Given no open order on Jul 1, When Lan reduces 2, Then the line is stored');
select is((select r->'order'->>'delivery_date' from r1), '2030-07-03',
  '9.1: Then the answer carries the nearest later open order''s day');
select is(pg_temp.total(1, '2030-07-03'), 3, '9.1: Then Jul 3 went from 5 to 3');
select is(pg_temp.total(1, '2030-07-05'), 7, '9.1: Then the farther order is untouched');

create temp table s1 as select pg_temp.place(1, '2030-07-04', 'set', 4, 'Lan', 's1') as r;
select is((select r->'order'->>'delivery_date' from s1), '2030-07-05', '9.1: a set goes to Jul 5, the next open order after Jul 4');
select is(pg_temp.total(1, '2030-07-05'), 4, '9.1: Then Jul 5 is 4');

create temp table c1 as select pg_temp.place(1, '2030-07-02', 'cancel', null, 'Lan', 'c1') as r;
select is((select r->'order'->>'delivery_date' from c1), '2030-07-03', '9.1: a cancel goes to Jul 3');
select is(pg_temp.total(1, '2030-07-03'), 0, '9.1: Then Jul 3 is 0');

-- Edge: a day that has an open order never redirects
select is((pg_temp.place(1, '2030-07-05', 'reduce', 1, 'Lan', 'e1'))->'order'->>'delivery_date', '2030-07-05',
  '9.1: Given Jul 5 is open, a reduce for Jul 5 stays on Jul 5');

-- Edge: the nearest open order skips delivered and deleted ones
select pg_temp.place(1, '2030-07-10', 'add', 1, 'Mai', 'm10');
select pg_temp.place(1, '2030-07-11', 'add', 1, 'Mai', 'm11');
select pg_temp.place(1, '2030-07-12', 'add', 6, 'Mai', 'm12');
update public.orders set delivered = true where customer_id = 'mai' and delivery_date = '2030-07-10';
select pg_temp.place(1, '2030-07-11', 'delete', null, 'Mai', 'm11d');
select is((pg_temp.place(1, '2030-07-09', 'reduce', 1, 'Mai', 'm9'))->'order'->>'delivery_date', '2030-07-12',
  '9.1: Given Jul 10 is delivered and Jul 11 deleted, Then a change goes to Jul 12');
select is(pg_temp.total(1, '2030-07-12', 'mai'), 5, '9.1: Then only Jul 12 changed');

-- Edge: an earlier open order is never chosen
select is((pg_temp.place(1, '2030-07-20', 'reduce', 1, 'Lan', 'p20'))->>'status', 'no_open_order',
  '9.2: Given Lan has only earlier open orders, When she reduces for Jul 20, Then no_open_order');

-- 9.2
select is((pg_temp.place(1, '2030-08-01', 'cancel', null, 'Lan', 'n1'))->>'status', 'no_open_order',
  '9.2: Given no open order on or after Aug 1, Then no_open_order');
select is((select count(*)::int from public.order_lines where external_id in ('p20', 'n1')), 0, '9.2: and nothing is stored');

-- delete and note keep needing the day named
select is((pg_temp.place(1, '2030-07-01', 'delete', null, 'Lan', 'd1'))->>'status', 'no_open_order',
  '9.1: a delete for a day with no order is not redirected');
select is((public.place_order_line('2030-07-01', 'note', null, 'Lan', null, 'zalo', 'nt1', 'ít cay', null, null,
  '00000000-0000-0000-0000-000000000001', true))->>'status', 'no_open_order', '9.1: a note for a day with no order is not redirected');

-- Replay: the same message again is a replay, not a conflict, though its order is on a later day
select is((pg_temp.place(1, '2030-07-01', 'reduce', 2, 'Lan', 'r1'))->>'status', 'replayed',
  '6.1: Given a reduce went to Jul 3, When the same message arrives again, Then replayed and nothing changes');

-- Replay guard: an add is never a lenient replay, whatever day the retry names
select pg_temp.place(1, '2030-07-15', 'add', 2, 'Hoa', 'h15');
select is((pg_temp.place(1, '2030-07-14', 'add', 2, 'Hoa', 'h15'))->>'status', 'conflict',
  '6.2: Given an add stored on Jul 15, When the same key arrives for Jul 14, Then conflict (only a redirected op may name an earlier day)');
select is((pg_temp.place(1, '2030-07-14', 'reduce', 2, 'Hoa', 'h15'))->>'status', 'conflict',
  '6.2: and a different op under the same key is a conflict');
select is((pg_temp.place(1, '2030-07-14', 'reduce', 1, 'Hoa', 'h14'))->>'status', 'created', '9.1: setup: a reduce for Jul 14 goes to Jul 15');
select is((pg_temp.place(1, '2030-07-13', 'reduce', 1, 'Hoa', 'h14'))->>'status', 'replayed',
  '6.1: Given that reduce, When the same key arrives for an earlier day, Then replayed and the total is unchanged');
select is(pg_temp.total(1, '2030-07-15', 'hoa'), 1, '6.1: Then Jul 15 is 1');

-- A retry of a redirected change stays a replay even after the order it went to is delivered
update public.orders set delivered = true where customer_id = 'hoa' and delivery_date = '2030-07-15';
select is((pg_temp.place(1, '2030-07-14', 'reduce', 1, 'Hoa', 'h14'))->>'status', 'replayed',
  '6.1: Given the order it went to was delivered since, When the retry arrives, Then still replayed');

-- Opt-out (voice): without the opt-in nothing is redirected, so the voice fallback to a new order and the "no open order" message hold
select is((pg_temp.place(1, '2030-07-01', 'set', 5, 'Lan', 'v1', false))->>'status', 'no_open_order',
  'voice 3.2: Given Lan has open orders only later, When a caller that did not opt in sets 5 for Jul 1, Then no_open_order');
select is(pg_temp.total(1, '2030-07-03'), 0, 'voice 3.2: Then the later order is not overwritten (Jul 3 still 0)');
select pg_temp.place(1, '2030-07-30', 'add', 3, 'Ngoc', 'g30');
update public.orders set delivered = true where customer_id = 'ngoc' and delivery_date = '2030-07-30';
select pg_temp.place(1, '2030-08-02', 'add', 4, 'Ngoc', 'g2');
select is((pg_temp.place(1, '2030-07-30', 'set', 5, 'Ngoc', 'g30s', false))->>'status', 'no_open_order',
  'voice 3.2, 4.6: Given Ngoc delivered Jul 30 and has an open order on Aug 2, When voice sets 5 for Jul 30, Then no_open_order (the worker then adds a new order)');
select is(pg_temp.total(1, '2030-08-02', 'ngoc'), 4, 'voice 3.2: Then Aug 2 is untouched');

-- Restaurant scope: another restaurant's later order is never chosen (it is on a LATER day than the request)
select pg_temp.place(2, '2030-07-08', 'add', 9, 'Lan', 'x8');
select is((pg_temp.place(1, '2030-07-06', 'reduce', 1, 'Lan', 'x1'))->>'status', 'no_open_order',
  '1.1: Given only restaurant 2 has Lan on a later day, Then restaurant 1 answers no_open_order');
select is(pg_temp.total(2, '2030-07-08'), 9, '1.1: Then restaurant 2''s order is untouched');
select pg_temp.place(2, '2030-07-04', 'add', 9, 'Nam', 'y4');
select pg_temp.place(1, '2030-07-06', 'add', 6, 'Nam', 'y6');
select is((pg_temp.place(1, '2030-07-02', 'reduce', 1, 'Nam', 'y1'))->'order'->>'delivery_date', '2030-07-06',
  '1.1: Given restaurant 2 has a nearer order, Then restaurant 1 still picks its own (Jul 6)');

select * from finish();
rollback;
