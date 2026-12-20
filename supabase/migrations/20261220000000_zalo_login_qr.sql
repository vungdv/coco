-- preorder slice 20 (ADR-0036, docs/specs/preorder/2.design-headless-login.md): the Zalo login QR code.
-- Additive. One row per restaurant, replaced by the Zalo reader and read by the restaurant's staff. A latest value, not
-- a queue: the board needs the code that is valid now, never the old ones.

create table public.zalo_login_qr (
  restaurant_id uuid primary key references public.restaurants (id), -- the key's restaurant, never the caller's (ADR-0016)
  image text not null check (image like 'data:image/png;base64,%' and length(image) <= 200000), -- the QR as a PNG data URL
  captured_at timestamptz not null,
  expires_at timestamptz not null,
  check (expires_at > captured_at)
);

-- Staff read their own restaurant's row (and Realtime applies the same policy). Nobody writes except the two functions.
alter table public.zalo_login_qr enable row level security;
create policy staff_select_own on public.zalo_login_qr for select to authenticated
  using (restaurant_id = (select public.my_restaurant_id()));
revoke all on public.zalo_login_qr from anon, authenticated; -- default privileges would grant every column
grant select on public.zalo_login_qr to authenticated;
grant all on public.zalo_login_qr to service_role;
alter publication supabase_realtime add table public.zalo_login_qr;

-- put: replace the restaurant's code. The same call twice leaves the same row.
create function public.zalo_login_qr_put(p_restaurant_id uuid, p_image text, p_captured_at timestamptz, p_expires_at timestamptz)
returns void language sql security definer set search_path = public as $$
  insert into zalo_login_qr (restaurant_id, image, captured_at, expires_at)
  values (p_restaurant_id, p_image, p_captured_at, p_expires_at)
  on conflict (restaurant_id) do update
    set image = excluded.image, captured_at = excluded.captured_at, expires_at = excluded.expires_at
$$;

-- clear: remove the code. Succeeds when there is none.
create function public.zalo_login_qr_clear(p_restaurant_id uuid) returns void
language sql security definer set search_path = public as $$
  delete from zalo_login_qr where restaurant_id = p_restaurant_id
$$;

revoke all on function public.zalo_login_qr_put(uuid, text, timestamptz, timestamptz),
  public.zalo_login_qr_clear(uuid) from public, anon, authenticated;
grant execute on function public.zalo_login_qr_put(uuid, text, timestamptz, timestamptz),
  public.zalo_login_qr_clear(uuid) to service_role;
