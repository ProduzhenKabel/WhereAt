-- WhereAt Premium: $3.99/month
-- Run after the existing WhereAt schema.
-- Stripe remains the source of truth; is_premium is synced by the webhook.

create table if not exists public.profile_socials (
  user_id uuid primary key references public.profiles(id) on delete cascade,
  instagram_username text,
  snapchat_username text,
  updated_at timestamptz not null default now(),
  constraint instagram_username_format check (
    instagram_username is null or instagram_username ~ '^[A-Za-z0-9._-]{1,50}$'
  ),
  constraint snapchat_username_format check (
    snapchat_username is null or snapchat_username ~ '^[A-Za-z0-9._-]{1,50}$'
  )
);

alter table public.profiles
  add column if not exists is_premium boolean not null default false,
  add column if not exists stripe_customer_id text,
  add column if not exists stripe_subscription_id text,
  add column if not exists premium_until timestamptz;

alter table public.profile_socials enable row level security;

-- Replace any old social policies if this migration is rerun.
drop policy if exists "socials own select" on public.profile_socials;
drop policy if exists "socials own insert" on public.profile_socials;
drop policy if exists "socials own update" on public.profile_socials;
drop policy if exists "socials own delete" on public.profile_socials;
drop policy if exists "premium can read socials" on public.profile_socials;

create policy "socials own select"
  on public.profile_socials for select
  to authenticated
  using (user_id = auth.uid());

create policy "premium can read socials"
  on public.profile_socials for select
  to authenticated
  using (
    exists (
      select 1
      from public.profiles viewer
      where viewer.id = auth.uid()
        and viewer.is_premium = true
    )
  );

create policy "socials own insert"
  on public.profile_socials for insert
  to authenticated
  with check (user_id = auth.uid());

create policy "socials own update"
  on public.profile_socials for update
  to authenticated
  using (user_id = auth.uid())
  with check (user_id = auth.uid());

create policy "socials own delete"
  on public.profile_socials for delete
  to authenticated
  using (user_id = auth.uid());

-- Keep updated_at current.
create or replace function public.set_socials_updated_at()
returns trigger
language plpgsql
as $$
begin
  new.updated_at = now();
  return new;
end;
$$;

drop trigger if exists set_profile_socials_updated_at on public.profile_socials;
create trigger set_profile_socials_updated_at
before update on public.profile_socials
for each row execute procedure public.set_socials_updated_at();

-- Create the row automatically for new users.
create or replace function public.handle_new_user_socials()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
begin
  insert into public.profile_socials (user_id)
  values (new.id)
  on conflict (user_id) do nothing;
  return new;
end;
$$;

drop trigger if exists on_profile_created_socials on public.profiles;
create trigger on_profile_created_socials
after insert on public.profiles
for each row execute procedure public.handle_new_user_socials();

-- Create rows for profiles that already exist.
insert into public.profile_socials (user_id)
select id from public.profiles
on conflict (user_id) do nothing;

-- Replace the view so social usernames are returned ONLY to premium viewers.
-- The view uses auth.uid() from the current Supabase request.
drop view if exists public.pins_with_responses;

create view public.pins_with_responses
with (security_invoker = true)
as
select
  p.id,
  p.user_id,
  p.longitude,
  p.latitude,
  p.pin_text,
  p.created_at,
  p.expires_at,
  coalesce(pr.username, 'Unknown') as creator_username,
  coalesce(
    json_agg(
      json_build_object(
        'user_id', r.user_id,
        'username', rp.username,
        'status', r.status,
        'created_at', r.created_at,
        'instagram_username', case
          when viewer.is_premium then rs.instagram_username
          else null
        end,
        'snapchat_username', case
          when viewer.is_premium then rs.snapchat_username
          else null
        end
      ) order by r.created_at asc
    ) filter (where r.user_id is not null),
    '[]'::json
  ) as responses,
  count(*) filter (where r.status = 'going')::int as going_count,
  count(*) filter (where r.status = 'not going')::int as not_going_count
from public.pins p
left join public.profiles pr on pr.id = p.user_id
left join public.pin_responses r on r.pin_id = p.id
left join public.profiles rp on rp.id = r.user_id
left join public.profile_socials rs on rs.user_id = r.user_id
left join public.profiles viewer on viewer.id = auth.uid()
group by p.id, pr.username;

revoke all on public.pins_with_responses from public;
grant select on public.pins_with_responses to authenticated;

-- IMPORTANT:
-- For testing only, make YOUR account premium after you find its UUID:
-- update public.profiles set is_premium = true where id = 'YOUR-USER-UUID';
