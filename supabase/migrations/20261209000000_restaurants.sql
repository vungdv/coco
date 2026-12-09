-- restaurants task 2 (ADR-0016): restaurants, their members, and the caller's restaurant. Restaurant data is not
-- separated yet (tasks 3–7); until then every member sees the one shop's data, as every staff account did before.
-- Additive for the running web and Assistant: existing staff accounts become members of the first restaurant (4.3).

create table public.restaurants (
  id uuid primary key default gen_random_uuid(),
  name text not null check (length(trim(name)) between 1 and 200),
  created_at timestamptz not null default now()
);

create table public.restaurant_members (
  user_id uuid primary key references auth.users (id) on delete cascade, -- one restaurant per person
  restaurant_id uuid not null references public.restaurants (id),
  created_at timestamptz not null default now()
);
create index restaurant_members_restaurant_idx on public.restaurant_members (restaurant_id);

-- 4.1, 4.2: only the operator (dashboard, service role) creates or changes restaurants and members.
alter table public.restaurants enable row level security;        -- no policies
alter table public.restaurant_members enable row level security; -- no policies
revoke all on public.restaurants, public.restaurant_members from anon, authenticated;
grant all on public.restaurants, public.restaurant_members to service_role;

-- 4.3: the running shop is the first restaurant. Its id is fixed, so later migrations can default to it.
insert into public.restaurants (id, name) values ('00000000-0000-0000-0000-000000000001', 'Bếp Phương Bắc');
insert into public.restaurant_members (user_id, restaurant_id)
select id, '00000000-0000-0000-0000-000000000001' from auth.users where raw_app_meta_data ->> 'role' = 'staff';

-- The published contract of this capability: the caller's restaurant, or null when they are not a member.
-- Other capabilities call it and never read the two tables. Read on every request, so removing a member
-- takes effect on their next request (1.4).
create function public.my_restaurant_id() returns uuid
language sql stable security definer set search_path = '' as $$
  select m.restaurant_id from public.restaurant_members m where m.user_id = auth.uid()
$$;
revoke all on function public.my_restaurant_id() from public, anon;
grant execute on function public.my_restaurant_id() to authenticated, service_role;

-- Membership is now the only source of staff access; app_metadata.role no longer grants it (1.3).
-- Same signature, so every policy and staff function that calls it changes with it.
create or replace function public.is_staff() returns boolean language sql stable as $$
  select public.my_restaurant_id() is not null
$$;
revoke all on function public.is_staff() from public, anon;
grant execute on function public.is_staff() to authenticated, service_role;
