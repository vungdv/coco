-- Q-SEC-1, Q-SEC-8: browsers hold exactly the table privileges the app uses; RLS decides the rows. A new table, or a
-- privilege granted by default, fails here until its grants are decided. Run: supabase test db
begin;
select plan(5);

-- Main scenario: the whole list of what anon and authenticated may do to public tables
select is((select array_agg(grantee || ' ' || table_name || ' ' || privilege_type
    order by grantee, table_name, privilege_type)
  from information_schema.role_table_grants
  where table_schema = 'public' and grantee in ('anon', 'authenticated')),
  array['anon order_lines SELECT', 'anon orders SELECT',
        'authenticated event_queue SELECT', 'authenticated order_lines SELECT', 'authenticated orders SELECT', 'authenticated zalo_login_qr SELECT'],
  'table privileges: only reads of the read model, of one''s own answers and of the login QR code');
select is((select array_agg(grantee || ' ' || table_name || '.' || column_name || ' ' || privilege_type
    order by grantee, table_name, column_name, privilege_type)
  from information_schema.column_privileges
  where table_schema = 'public' and grantee in ('anon', 'authenticated') and privilege_type <> 'SELECT'),
  null, 'column privileges: none; a command is sent through send_voice_command, not written to a table');

-- Edge cases: TRUNCATE ignores RLS, so it must be refused outright
set local role authenticated;
select throws_ok($$ truncate public.order_lines $$, '42501', null, 'a signed-in user cannot truncate order lines');
select throws_ok($$ truncate public.orders cascade $$, '42501', null, 'a signed-in user cannot truncate orders');
reset role;
set local role anon;
select throws_ok($$ truncate public.api_keys $$, '42501', null, 'anon cannot truncate keys');
reset role;

select * from finish();
rollback;
