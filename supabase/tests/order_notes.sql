-- spec v3.3: order notes (S3, S5, S7–S12). Run: supabase test db
begin;
select plan(31);

insert into auth.users (id, email) values ('00000000-0000-0000-0000-0000000000c3', 'chef-v33@test');
insert into public.restaurant_members (user_id, restaurant_id) values ('00000000-0000-0000-0000-0000000000c3', '00000000-0000-0000-0000-000000000001');
create temp table ids (name text primary key, id uuid);
grant all on ids to authenticated;

create function pg_temp.k(n int) returns uuid language sql as
  $$ select ('00000000-0000-0000-0002-' || lpad(n::text, 12, '0'))::uuid $$;
create function pg_temp.oid(o text) returns uuid language sql as $$ select id from ids where name = o $$;
-- the Order API path (service role)
create function pg_temp.zalo(customer text, op text, q int, msg text, ext text, d date default '2030-05-01')
returns jsonb language sql as
  $$ select public.place_order_line(d, op, q, customer, null, 'zalo', ext, msg, p_restaurant_id => '00000000-0000-0000-0000-000000000001') $$;
-- the chef's path
create function pg_temp.note(o text, note text, k int) returns jsonb language sql as
  $$ select public.apply_order_command(pg_temp.oid(o), 'note', null, pg_temp.k(k), note) $$;
create function pg_temp.total(o text) returns int language sql as
  $$ select coalesce(sum(quantity), 0)::int from public.order_lines where order_id = pg_temp.oid(o) $$;
create function pg_temp.notes(o text) returns int language sql as
  $$ select count(*)::int from public.order_lines where order_id = pg_temp.oid(o) and op = 'note' $$;
create function pg_temp.day_counts() returns text language sql as
  $$ select count(*) filter (where q > 0) || '/' || coalesce(sum(q) filter (where q > 0), 0)
     from (select (select sum(quantity) from public.order_lines l where l.order_id = o.id) q
           from public.orders o where o.delivery_date = '2030-05-01' and o.deleted_at is null) t $$;

insert into ids select 'lan', (pg_temp.zalo('Lan', 'add', 5, 'Em đặt 5 suất', 'm1')->'order'->>'id')::uuid;
create temp table before as select pg_temp.day_counts() as c;

-- Main scenario S3: a Zalo follow-up
create temp table s3 as select pg_temp.zalo('Lan', 'note', null, 'Nhớ để ít cơm nhé', 'm2') as r;
select is((select r->>'status' from s3), 'created', 'S3: note → created');
select is(pg_temp.total('lan'), 5, 'S3: the total is still 5');
select results_eq(
  $$ select op, quantity, requested_quantity, message from public.order_lines where external_id = 'm2' $$,
  $$ values ('note', 0, null::int, 'Nhớ để ít cơm nhé') $$, 'D1: quantity 0, requested_quantity null');
select is(pg_temp.day_counts(), (select c from before), 'S11: order and portion counts are unchanged');

-- S9 / E14: the same message again
select is(pg_temp.zalo('Lan', 'note', null, 'Nhớ để ít cơm nhé', 'm2')->>'status', 'replayed', 'E14: replay');
select is(pg_temp.zalo('Lan', 'note', null, 'Khác', 'm2')->>'status', 'conflict', 'E14: same key, other text → conflict');
select is(pg_temp.notes('lan'), 1, 'S9: still one note line');

-- S8 / E12: no open order
select is(pg_temp.zalo('Bình', 'note', null, 'ít cơm', 'm3')->>'status', 'no_open_order', 'S8: no order → no_open_order');
select is((select count(*)::int from public.orders where customer_id = 'bình'), 0, 'S8: a note never creates an order');
select is(pg_temp.zalo('Lan', 'note', null, 'ít cơm', 'm4', '2030-05-02')->>'status', 'no_open_order',
  'S8: another day has no open order');
insert into ids select 'done', (pg_temp.zalo('Minh', 'add', 2, '', 'm5')->'order'->>'id')::uuid;
update public.orders set delivered = true where id = pg_temp.oid('done');
select is(pg_temp.zalo('Minh', 'note', null, 'ít cơm', 'm6')->>'status', 'no_open_order', 'S8: only a delivered order');
select is(pg_temp.notes('done'), 0, 'S8: nothing saved on it');

-- S5 / E13: a cancelled order, by Zalo
insert into ids select 'hanh', (pg_temp.zalo('Hạnh', 'add', 3, '', 'm7')->'order'->>'id')::uuid;
select pg_temp.zalo('Hạnh', 'cancel', null, '', 'm8');
select is(pg_temp.zalo('Hạnh', 'note', null, 'lần sau ít cay', 'm9')->>'status', 'created', 'E13: saved');
select is(pg_temp.total('hanh'), 0, 'E13: the order stays cancelled');

-- D2 / S10: bad input on the shared function
select throws_ok($$ select pg_temp.zalo('Lan', 'note', 1, 'x', 'b1') $$, '22023', null, 'S10: a note with a quantity');
select throws_ok($$ select pg_temp.zalo('Lan', 'note', null, '  ', 'b2') $$, '22023', null, 'S10: a blank message');
select throws_ok($$ insert into public.order_lines (order_id, restaurant_id, op, quantity)
  values (pg_temp.oid('lan'), '00000000-0000-0000-0000-000000000001', 'note', 1) $$,
  '23514', null, 'D1: the table refuses a note line with a quantity');

set local role authenticated;
select set_config('request.jwt.claims',
  '{"role":"authenticated","sub":"00000000-0000-0000-0000-0000000000c3","app_metadata":{"role":"staff"}}', true);

-- The chef's note (S1 server side)
select is(pg_temp.note('lan', '  ít cơm không hành ', 1)->'order'->>'quantity', '5', 'S1: saved, total still 5');
select results_eq(
  $$ select source, op, quantity, message, created_by from public.order_lines where external_id = pg_temp.k(1)::text $$,
  $$ values ('staff', 'note', 0, 'ít cơm không hành', '00000000-0000-0000-0000-0000000000c3'::uuid) $$,
  'D3: source staff, created_by the chef, the note trimmed');
select is(pg_temp.note('lan', 'ít cơm không hành', 1)->>'status', 'replayed', 'E9: the same save again is a replay');
select is(pg_temp.notes('lan'), 2, 'S9: one line per note');
select is(pg_temp.note('hanh', 'gọi trước', 2)->'order'->>'quantity', '0', 'S5/E2: a cancelled order takes a note');

-- S10 / D3: bad commands
select throws_ok($$ select pg_temp.note('lan', null, 3) $$, '22023', null, 'D3: note without a text');
select throws_ok($$ select pg_temp.note('lan', E' \n ', 3) $$, '22023', null, 'D3: blank note');
select throws_ok($$ select pg_temp.note('lan', repeat('ơ', 501), 3) $$, '22023', null, 'D3: over 500 characters');
select throws_ok($$ select public.apply_order_command(pg_temp.oid('lan'), 'note', 1, pg_temp.k(3), 'x') $$,
  '22023', null, 'D3: note with a quantity');
select throws_ok($$ select public.apply_order_command(pg_temp.oid('lan'), 'set', 4, pg_temp.k(3), 'x') $$,
  '22023', null, 'D3: other ops must not have a note');

-- S7 / E10: delivered or deleted while the sheet is open
select is(pg_temp.note('done', 'ít cơm', 4)->>'status', 'not_open', 'S7: delivered → not_open, nothing saved');
select public.apply_order_command(pg_temp.oid('hanh'), 'delete', null, pg_temp.k(5)); -- the 4-argument call still works
select is(pg_temp.note('hanh', 'ít cơm', 6)->>'status', 'not_open', 'S7: deleted → not_open');

-- S12: access
select set_config('request.jwt.claims',
  '{"role":"authenticated","sub":"00000000-0000-0000-0000-0000000000c9","app_metadata":{"role":"staff"}}', true);
select throws_ok($$ select pg_temp.note('lan', 'x', 7) $$, '42501', null, 'S12: a non-member is forbidden');
reset role;
set local role anon;
select throws_ok($$ select public.apply_order_command(gen_random_uuid(), 'note', null, gen_random_uuid(), 'x') $$,
  '42501', null, 'S12: anon cannot call it');
reset role;

select * from finish();
rollback;
