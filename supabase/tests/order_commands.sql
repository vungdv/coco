-- spec v4 step 1: staff row commands through apply_order_command (R1–R3, R5–R13). Run: supabase test db
begin;
select plan(33);

insert into auth.users (id, email) values ('00000000-0000-0000-0000-0000000000c1', 'chef-v4@test');
insert into public.restaurant_members (user_id, restaurant_id) values ('00000000-0000-0000-0000-0000000000c1', '00000000-0000-0000-0000-000000000001');
create temp table ids (name text primary key, id uuid);
grant all on ids to authenticated;

-- An order from Zalo (Order API path: service role, no created_by)
insert into ids select 'mx', (public.place_order_line('2030-03-01', 'add', 7, 'Mút Xốp Năm Phương', 'zalo:mx', 'zalo', 'z1', p_restaurant_id => '00000000-0000-0000-0000-000000000001')
  -> 'order' ->> 'id')::uuid;

create function pg_temp.cmd(op text, q int, k text, o text default 'mx') returns jsonb language sql as
  $$ select public.apply_order_command((select id from ids where name = o), op, q, k::uuid) $$;
create function pg_temp.total(o text default 'mx') returns int language sql as
  $$ select coalesce(sum(quantity), 0)::int from public.order_lines where order_id = (select id from ids where name = o) $$;
create function pg_temp.k(n int) returns text language sql as
  $$ select '00000000-0000-0000-0000-' || lpad(n::text, 12, '0') $$;

set local role authenticated;
select set_config('request.jwt.claims',
  '{"role":"authenticated","sub":"00000000-0000-0000-0000-0000000000c1","app_metadata":{"role":"staff"}}', true);

-- Main scenario R1: Sửa → set 4 on a Zalo order of 7
select is((pg_temp.cmd('set', 4, pg_temp.k(1)))->>'status', 'created', 'R1: set → created');
select is(pg_temp.total(), 4, 'R1: total 4');
select is((pg_temp.cmd('set', 4, pg_temp.k(1)))->'order'->>'id', (select id::text from ids where name = 'mx'),
  'R1: the same order (replay returns it)');
reset role;
select is((select quantity from public.order_lines where external_id = pg_temp.k(1)), -3, 'R1: the line stores delta −3');
select is((select source from public.order_lines where external_id = pg_temp.k(1)), 'staff', 'R1: source = staff (F4)');
select is((select created_by from public.order_lines where external_id = pg_temp.k(1)),
  '00000000-0000-0000-0000-0000000000c1'::uuid, 'R1: created_by = the chef (F5)');
select is((select message from public.order_lines where external_id = pg_temp.k(1)), '', 'R1: empty message');
select is((select created_by from public.order_lines where external_id = 'z1'), null, 'R11: Order API lines have no created_by');
set local role authenticated;

-- R2, R3: set up, then to 0
select is((pg_temp.cmd('set', 6, pg_temp.k(2)))->'line'->>'quantity', '2', 'R2: set 6 from 4 stores +2');
select is(pg_temp.total(), 6, 'R2: total 6');
select is((pg_temp.cmd('set', 0, pg_temp.k(3)))->'order'->>'quantity', '0', 'R3: set 0 → total 0 (cancelled, v2 D7)');

-- R7: a cancelled order can be revived
select is((pg_temp.cmd('set', 3, pg_temp.k(4)))->'order'->>'quantity', '3', 'R7: set 3 revives a cancelled order');

-- R5: cancel
select is((pg_temp.cmd('cancel', null, pg_temp.k(5)))->'line'->>'quantity', '-3', 'R5: cancel stores −total');
select is(pg_temp.total(), 0, 'R5: total 0');

-- R10: idempotent retry, conflict on different content
select is((pg_temp.cmd('cancel', null, pg_temp.k(5)))->>'status', 'replayed', 'R10: the same command again is a replay');
select is((pg_temp.cmd('set', 9, pg_temp.k(5)))->>'status', 'conflict', 'R10: the same command_id with other content → conflict');
select is(pg_temp.total(), 0, 'R10: nothing stored by the replay or the conflict');

-- R6: delete hides the order and keeps its lines; a retry after delete is still a replay
select is((pg_temp.cmd('set', 2, pg_temp.k(6)))->>'status', 'created', 'Given total 2');
select is((pg_temp.cmd('delete', null, pg_temp.k(7)))->>'status', 'created', 'R6: delete → created');
select isnt((select deleted_at from public.orders where id = (select id from ids where name = 'mx')), null,
  'R6: the order is marked deleted');
select is((select count(*)::int from public.order_lines where order_id = (select id from ids where name = 'mx')), 8,
  'R6: every line is kept (D3)');
select is((pg_temp.cmd('delete', null, pg_temp.k(7)))->>'status', 'replayed', 'R10: a retried delete is a replay, not not_open');
select is((pg_temp.cmd('set', 5, pg_temp.k(8)))->>'status', 'not_open', 'F7: a deleted order refuses new commands');

-- R8: delivered
reset role;
insert into ids select 'lan', (public.place_order_line('2030-03-01', 'add', 5, 'Lan', null, 'zalo', 'z2', p_restaurant_id => '00000000-0000-0000-0000-000000000001') -> 'order' ->> 'id')::uuid;
update public.orders set delivered = true where id = (select id from ids where name = 'lan');
set local role authenticated;
select is((pg_temp.cmd('cancel', null, pg_temp.k(9), 'lan'))->>'status', 'not_open', 'R8: a delivered order → not_open');
select is(pg_temp.total('lan'), 5, 'R8: nothing stored');
select is((public.apply_order_command(gen_random_uuid(), 'cancel', null, pg_temp.k(10)::uuid))->>'status', 'not_open',
  'an unknown order → not_open');

-- R12: bad input
select throws_ok($$ select pg_temp.cmd('add', 1, pg_temp.k(11)) $$, '22023', null, 'R12: add is not a row command');
select throws_ok($$ select pg_temp.cmd('set', null, pg_temp.k(11)) $$, '22023', null, 'R12: set needs a quantity');
select throws_ok($$ select pg_temp.cmd('cancel', 1, pg_temp.k(11)) $$, '22023', null, 'R12: cancel takes no quantity');

-- R11: access. Staff still can't write lines directly; non-staff and anon can't call the RPC.
select throws_ok($$ insert into public.order_lines (order_id, source, op, quantity) values
  ((select id from ids where name = 'lan'), 'staff', 'add', 1) $$, '42501', null, 'R11: staff cannot insert lines directly');
select set_config('request.jwt.claims',
  '{"role":"authenticated","sub":"00000000-0000-0000-0000-0000000000c9","app_metadata":{"role":"staff"}}', true);
select throws_ok($$ select pg_temp.cmd('cancel', null, pg_temp.k(12), 'lan') $$, '42501', null, 'R11: a non-member is forbidden');
reset role;
set local role anon;
select throws_ok($$ select public.apply_order_command(gen_random_uuid(), 'cancel', null, gen_random_uuid()) $$, '42501', null,
  'R11: anon cannot call apply_order_command');
reset role;

-- R13: immutability still holds for the new column
select throws_ok($$ update public.order_lines set created_by = null where external_id = '00000000-0000-0000-0000-000000000001' $$,
  '55000', 'order_lines are immutable', 'R13: created_by cannot be updated');

select * from finish();
rollback;
