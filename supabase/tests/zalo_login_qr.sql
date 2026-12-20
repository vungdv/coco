-- preorder slice 20 (ADR-0036): the Zalo login QR code. Criteria 10.3, 10.10, 10.12. Run: supabase test db
begin;
select plan(12);

insert into public.restaurants (id, name) values ('00000000-0000-0000-0000-000000000002', 'Quán Hai');
insert into auth.users (id, email) values
  ('00000000-0000-0000-0000-0000000000d5', 'chef1@test'), ('00000000-0000-0000-0000-0000000000d6', 'chef2@test'),
  ('00000000-0000-0000-0000-0000000000d7', 'nobody@test');
insert into public.restaurant_members (user_id, restaurant_id) values
  ('00000000-0000-0000-0000-0000000000d5', '00000000-0000-0000-0000-000000000001'),
  ('00000000-0000-0000-0000-0000000000d6', '00000000-0000-0000-0000-000000000002');
delete from public.zalo_login_qr; -- isolate from local data

create function pg_temp.as_user(sub text) returns void language sql as $$
  select set_config('request.jwt.claims', json_build_object('role', 'authenticated', 'sub', sub)::text, true)
$$;
create function pg_temp.r(n int) returns uuid language sql as $$
  select ('00000000-0000-0000-0000-00000000000' || n)::uuid
$$;

-- Main scenario: put stores the code for the restaurant.
select public.zalo_login_qr_put(pg_temp.r(1), 'data:image/png;base64,AAAA', '2030-01-01T10:00:00Z', '2030-01-01T10:01:30Z');
select is((select image from public.zalo_login_qr where restaurant_id = pg_temp.r(1)), 'data:image/png;base64,AAAA', 'put stores the image');

-- 10.3: a second put replaces it, so there is one row for the restaurant.
select public.zalo_login_qr_put(pg_temp.r(1), 'data:image/png;base64,BBBB', '2030-01-01T10:01:00Z', '2030-01-01T10:02:30Z');
select is((select count(*) from public.zalo_login_qr where restaurant_id = pg_temp.r(1)), 1::bigint, 'a second put leaves one row (10.3)');
select is((select image from public.zalo_login_qr where restaurant_id = pg_temp.r(1)), 'data:image/png;base64,BBBB', 'and it is the new code');

-- 10.10: a member reads their restaurant's code, and no other.
select public.zalo_login_qr_put(pg_temp.r(2), 'data:image/png;base64,CCCC', '2030-01-01T10:00:00Z', '2030-01-01T10:01:30Z');
set local role authenticated;
select pg_temp.as_user('00000000-0000-0000-0000-0000000000d5');
select is((select image from public.zalo_login_qr), 'data:image/png;base64,BBBB', 'a member reads their own restaurant''s code (10.10)');
select is((select count(*) from public.zalo_login_qr), 1::bigint, 'and only that one');
select pg_temp.as_user('00000000-0000-0000-0000-0000000000d6');
select is((select image from public.zalo_login_qr), 'data:image/png;base64,CCCC', 'a member of the other restaurant reads theirs, not the first (10.10)');
select pg_temp.as_user('00000000-0000-0000-0000-0000000000d7');
select is((select count(*) from public.zalo_login_qr), 0::bigint, 'a user who is no member reads nothing (10.10)');

-- Staff cannot write, or call the functions.
select pg_temp.as_user('00000000-0000-0000-0000-0000000000d5');
select throws_ok($$delete from public.zalo_login_qr$$, '42501', null, 'staff cannot delete a code');
select throws_ok($$select public.zalo_login_qr_put(pg_temp.r(1), 'data:image/png;base64,ZZZZ', now(), now() + interval '1 minute')$$, '42501', null, 'staff cannot call put');
reset role;

-- Edge: a bad row is refused by the table.
select throws_ok($$select public.zalo_login_qr_put(pg_temp.r(1), 'http://x', now(), now() + interval '1 minute')$$, '23514', null, 'an image that is not a PNG data URL is refused');
select throws_ok($$select public.zalo_login_qr_put(pg_temp.r(1), 'data:image/png;base64,AAAA', now(), now())$$, '23514', null, 'a code that expires when it is captured is refused');

-- 10.12: clear removes only the restaurant's code, and works when there is none.
select public.zalo_login_qr_clear(pg_temp.r(1));
select public.zalo_login_qr_clear(pg_temp.r(1));
select is((select array_agg(restaurant_id) from public.zalo_login_qr), array[pg_temp.r(2)], 'clear removes that restaurant''s code only, and twice is fine (10.12)');

select * from finish();
rollback;
