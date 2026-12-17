-- order-ledger 10 (and 2.4): a reduce, set or cancel may carry a fallback that the ledger stores in the same write when
-- the customer has no open order that day. Run: supabase test db
-- Risk: without it each caller sends a second request under the same key, so a spoken total for a new customer or a
-- Zalo change with nothing open depends on two writes, and a retry may read a stored note as an applied change.
begin;
select plan(41);

create function pg_temp.chg(n text, op text, qty int, k text, fb text, msg text default 'tin nhắn',
    nearest boolean default false, day date default '2030-04-01', src text default 'zalo') returns jsonb language sql as
  $$ select public.place_order_line(day, op, qty, n, 'c:' || lower(n), src, k, msg,
       p_restaurant_id => '00000000-0000-0000-0000-000000000001', p_nearest_open => nearest, p_on_no_open => fb) $$;
create function pg_temp.line(k text) returns text language sql as
  $$ select (op, requested_op, requested_quantity, quantity)::text from public.order_lines where external_id = k $$;
create function pg_temp.total(n text, day date default '2030-04-01') returns int language sql as
  $$ select coalesce(sum(l.quantity), 0)::int from public.order_lines l join public.orders o on o.id = l.order_id
     where o.delivery_date = day and o.customer_id = 'c:' || lower(n) and not o.delivered and o.deleted_at is null $$;
create function pg_temp.orders(n text) returns int language sql as
  $$ select count(*)::int from public.orders where customer_id = 'c:' || lower(n) $$;

-- Main scenario, 10.1: given no open order, when a set of 4 with the add fallback arrives, then an order of 4 opens
select is((pg_temp.chg('Hương', 'set', 4, 'v1', 'add', 'Hương 4 suất', src => 'voice'))->>'status', 'created',
  '10.1: set 4, fallback add, nothing open → created');
select is(pg_temp.line('v1'), '(add,set,4,4)', '10.1, 10.5: stored as add 4, asked set 4');
select is(pg_temp.total('Hương'), 4, '10.1: the new order''s total is 4');
select is(pg_temp.orders('Hương'), 1, '10.1: one order');

-- Main scenario, 10.2: given no open order, when a reduce or cancel with the note fallback arrives, then an order of 0
-- opens whose line is the message
select is((pg_temp.chg('Lan', 'reduce', 1, 'z1', 'note', 'bớt 1 phần nhé'))->>'status', 'created',
  '10.2: reduce 1, fallback note, nothing open → created');
select is(pg_temp.line('z1'), '(note,reduce,1,0)', '10.2, 10.5: stored as a note of 0, asked reduce 1');
select is((select message from public.order_lines where external_id = 'z1'), 'bớt 1 phần nhé', '10.2: the note is the message');
select is(pg_temp.total('Lan'), 0, '10.2: the new order''s total is 0');
select is((pg_temp.chg('Mai', 'cancel', null, 'z2', 'note', 'hủy đơn'))->'line'->>'requested_op', 'cancel',
  '10.2, 10.5: a cancel stored as a note answers with requested_op cancel');
select is(pg_temp.line('z2'), '(note,cancel,,0)', '10.2: a cancel''s note asks no quantity');
select is((pg_temp.chg('Thu', 'set', 0, 'z3', 'note', 'chốt 0 phần'))->'line'->>'op', 'note',
  '10.2: a set of 0 with the note fallback is stored as a note');

-- Given an open order, the change is applied as asked and the fallback is ignored
select pg_temp.chg('Hoa', 'add', 2, 'h1', null);
select is(pg_temp.line(pg_temp.chg('Hoa', 'set', 5, 'h2', 'add')->'line'->>'external_id'), '(set,set,5,3)',
  'open order: set 5 with fallback add → applied as set');
select is(pg_temp.line(pg_temp.chg('Hoa', 'reduce', 1, 'h3', 'note')->'line'->>'external_id'), '(reduce,reduce,1,-1)',
  'open order: reduce 1 with fallback note → applied as reduce');
select is(pg_temp.total('Hoa'), 4, 'open order: total 2 → 5 → 4');
select is(pg_temp.orders('Hoa'), 1, 'open order: no second order');

-- Given only a delivered or a deleted order that day, the fallback opens a new order (1.3, 3.3)
select pg_temp.chg('Minh', 'add', 2, 'm1', null);
update public.orders set delivered = true where customer_id = 'c:minh';
select is((pg_temp.chg('Minh', 'set', 3, 'm2', 'add'))->>'status', 'created', 'delivered order: set 3, fallback add → created');
select is(pg_temp.orders('Minh'), 2, 'delivered order: a new order, the delivered one kept');
select is(pg_temp.total('Minh'), 3, 'delivered order: the new order''s total is 3');
select pg_temp.chg('Tú', 'add', 1, 't1', null);
select pg_temp.chg('Tú', 'delete', null, 't2', null);
select is((pg_temp.chg('Tú', 'set', 2, 't3', 'add'))->>'status', 'created', 'deleted order: set 2, fallback add → created');
select is(pg_temp.total('Tú'), 2, 'deleted order: the new order''s total is 2');

-- 10.3: with the next open order asked too, a later open order wins; only with none is the fallback stored
select pg_temp.chg('Nam', 'add', 3, 'n1', null, day => '2030-04-03');
select is((pg_temp.chg('Nam', 'reduce', 1, 'n2', 'note', nearest => true))->'order'->>'delivery_date', '2030-04-03',
  '10.3: a later open order → the reduce goes there');
select is(pg_temp.line('n2'), '(reduce,reduce,1,-1)', '10.3: applied as a reduce, not a note');
select is(pg_temp.orders('Nam'), 1, '10.3: no order opened on the day named');
select is((pg_temp.chg('Ngọc', 'reduce', 1, 'g1', 'note', nearest => true))->'line'->>'op', 'note',
  '10.3: no later open order → the note fallback');

-- 10.6: the same request with the same fallback is a replay; without it, or with the other one, a conflict
select is((pg_temp.chg('Hương', 'set', 4, 'v1', 'add', 'Hương 4 suất', src => 'voice'))->>'status', 'replayed',
  '10.6: set 4 with fallback add again → replayed');
select is((pg_temp.chg('Lan', 'reduce', 1, 'z1', 'note', 'bớt 1 phần nhé'))->>'status', 'replayed',
  '10.6: reduce 1 with fallback note again → replayed');
select is((select count(*)::int from public.order_lines where external_id in ('v1', 'z1')), 2, '10.6: still one line each');
select is((pg_temp.chg('Hương', 'set', 4, 'v1', null, 'Hương 4 suất', src => 'voice'))->>'status', 'conflict',
  '10.6: the same set without the fallback → conflict');
select is((pg_temp.chg('Hương', 'set', 4, 'v1', 'note', 'Hương 4 suất', src => 'voice'))->>'status', 'conflict',
  '10.6: the same set with the other fallback → conflict');
select is((pg_temp.chg('Lan', 'reduce', 1, 'z1', null, 'bớt 1 phần nhé'))->>'status', 'conflict',
  '10.6: the same reduce without the fallback → conflict, so a note is never read as an applied change');
select is((pg_temp.chg('Lan', 'reduce', 2, 'z1', 'note', 'bớt 1 phần nhé'))->>'status', 'conflict',
  '10.6: another quantity under the key → conflict');
select is((pg_temp.chg('Hoa', 'set', 5, 'h2', null))->>'status', 'replayed',
  '6.1: a line stored as asked replays without the fallback too');

-- Upgrade: a line stored before requested_op (such as voice's own add after a set) is not a replay of a set
insert into public.orders (restaurant_id, customer_id, customer_name, delivery_date)
values ('00000000-0000-0000-0000-000000000001', 'c:cũ', 'Cũ', '2030-04-01');
insert into public.order_lines (restaurant_id, order_id, source, external_id, op, requested_quantity, quantity, message)
select restaurant_id, id, 'voice', 'old1', 'add', 2, 2, 'Cũ 2 suất' from public.orders where customer_id = 'c:cũ';
select is((pg_temp.chg('Cũ', 'set', 2, 'old1', 'add', 'Cũ 2 suất', src => 'voice'))->>'status', 'conflict',
  'upgrade: a set with fallback add on an older add line → conflict');

-- 2.4: without the fallback nothing changes
select is((pg_temp.chg('Bình', 'set', 2, 'b1', null))->>'status', 'no_open_order', '2.4: set without the fallback → no_open_order');
select is(pg_temp.orders('Bình'), 0, '2.4: no order opened');

-- 10.7: refused where a fallback does not apply, and without a name
select throws_ok($$ select pg_temp.chg('An', 'set', 0, 'e1', 'add') $$, '22023', null, '10.7: fallback add on set 0 → refused');
select throws_ok($$ select pg_temp.chg('An', 'reduce', 1, 'e2', 'add') $$, '22023', null, '10.7: fallback add on a reduce → refused');
select throws_ok($$ select pg_temp.chg('An', 'note', null, 'e3', 'note') $$, '22023', null, '10.7: fallback note on a note → refused');
select throws_ok($$ select pg_temp.chg('An', 'cancel', null, 'e4', 'note', '  ') $$, '22023', null,
  '10.7: fallback note with no words → refused');
select throws_ok($$ select public.place_order_line('2030-04-01', 'set', 2, null, 'c:an', 'zalo', 'e5', 'x',
  p_restaurant_id => '00000000-0000-0000-0000-000000000001', p_on_no_open => 'add') $$, '22023', null,
  '10.7: a fallback with no name → refused');
select throws_ok($$ select pg_temp.chg('An', 'set', 2, 'e6', 'order') $$, '22023', null, '10.7: an unknown fallback → refused');

select * from finish();
rollback;
