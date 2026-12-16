-- order-ledger 4.4: with p_note_opens, a note for a day with no open order opens one. Run: supabase test db
-- Risk: Zalo intake sends every message it cannot read as a clear order as such a note (preorder 2.6); a
-- no_open_order would lose it, so the kitchen would never see the message. Without the flag nothing changes (2.4).
begin;
select plan(14);

create function pg_temp.note(n text, msg text, k text default null, opens boolean default true) returns jsonb language sql as
  $$ select public.place_order_line('2030-03-01', 'note', null, n, 'zalo:' || lower(n), 'zalo', k, msg,
       p_restaurant_id => '00000000-0000-0000-0000-000000000001', p_note_opens => opens) $$;
create function pg_temp.total(n text) returns int language sql as
  $$ select coalesce(sum(l.quantity), 0)::int from public.order_lines l join public.orders o on o.id = l.order_id
     where o.delivery_date = '2030-03-01' and o.customer_id = 'zalo:' || lower(n) and not o.delivered $$;
create function pg_temp.orders(n text) returns int language sql as
  $$ select count(*)::int from public.orders where delivery_date = '2030-03-01' and customer_id = 'zalo:' || lower(n) $$;

-- Main scenario: given no open order, when an opening note arrives, then an order of 0 opens with the note as its line
select is((pg_temp.note('Lan', 'cảm ơn bếp', 'z1'))->>'status', 'created', 'opening note with nothing open → created');
select is(pg_temp.orders('Lan'), 1, 'opening note → one order');
select is(pg_temp.total('Lan'), 0, 'opening note → total 0');
select is((select (op, requested_quantity, quantity, message)::text from public.order_lines where external_id = 'z1'),
  '(note,,0,"cảm ơn bếp")', 'opening note → one note line, nothing asked, 0 changed, the message kept');
select is((select customer_name from public.orders where customer_id = 'zalo:lan'), 'Lan', 'opening note → the name is the order''s');

-- Given an open order of 2, when an opening note arrives, then it joins that order like any note (4.1)
select public.place_order_line('2030-03-01', 'add', 2, 'Hoa', 'zalo:hoa', 'zalo', 'h1',
  p_restaurant_id => '00000000-0000-0000-0000-000000000001');
select is((pg_temp.note('Hoa', 'ship sớm nhé', 'h2'))->'order'->>'quantity', '2', 'opening note on an open order → total unchanged');
select is(pg_temp.orders('Hoa'), 1, 'opening note on an open order → still one order');

-- Replays: the same note again is a replay, not a second order or line (6.1)
select is((pg_temp.note('Lan', 'cảm ơn bếp', 'z1'))->>'status', 'replayed', 'opening note sent twice → replayed');
select is(pg_temp.orders('Lan'), 1, 'opening note sent twice → still one order');

-- Without the flag nothing changes: a note with nothing open stores nothing (2.4)
select is((pg_temp.note('Minh', 'ít cơm', 'm1', false))->>'status', 'no_open_order', 'note without the flag → no_open_order');
select is((pg_temp.note('Minh', 'ít cơm', 'm2', null))->>'status', 'no_open_order', 'note with a null flag → no_open_order');
select is(pg_temp.orders('Minh'), 0, 'note without the flag → no order opened');

-- Errors: the flag is for notes only, and an order needs a name
select throws_ok($$ select public.place_order_line('2030-03-01', 'reduce', 1, 'Lan', 'zalo:lan',
  p_restaurant_id => '00000000-0000-0000-0000-000000000001', p_note_opens => true) $$, '22023', null,
  'the flag on a reduce → refused');
select throws_ok($$ select public.place_order_line('2030-03-01', 'note', null, null, 'zalo:an', 'zalo', null, 'x',
  p_restaurant_id => '00000000-0000-0000-0000-000000000001', p_note_opens => true) $$, '22023', null,
  'an opening note with no name → refused');

select * from finish();
rollback;
