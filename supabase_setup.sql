-- 1. Tables
create table public.organisations (
  id uuid primary key default gen_random_uuid(),
  name text not null,
  join_code text not null unique default upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 10)),
  plan text not null default 'Free',
  created_at timestamptz not null default now()
);

create table public.profiles (
  id uuid primary key references auth.users(id) on delete cascade,
  org_id uuid not null references public.organisations(id),
  full_name text not null,
  role text not null check (role in ('investigator', 'examiner', 'administrator'))
);

create table public.evidence (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references public.organisations(id),
  evidence_no bigint generated always as identity,
  case_ref text not null,
  title text not null,
  file_name text not null,
  file_size bigint not null,
  sha256 text not null check (sha256 ~ '^[0-9a-f]{64}$'),
  custodian_id uuid not null references public.profiles(id),
  created_at timestamptz not null default now()
);

create table public.activity_log (
  id bigint generated always as identity primary key,
  org_id uuid not null references public.organisations(id),
  evidence_id uuid references public.evidence(id),
  actor_name text not null,
  action text not null,
  details text not null,
  created_at timestamptz not null default now(),
  prev_hash text not null,
  row_hash text not null
);

-- 2. Find the organisation and role of the logged-in user
create function public.current_org_id() returns uuid
language sql stable security definer set search_path = '' as
$$ select org_id from public.profiles where id = auth.uid() $$;

create function public.my_role() returns text
language sql stable security definer set search_path = '' as
$$ select role from public.profiles where id = auth.uid() $$;

-- 3. Each organisation can read only its own rows
alter table public.organisations enable row level security;
alter table public.profiles enable row level security;
alter table public.evidence enable row level security;
alter table public.activity_log enable row level security;

create policy "Read own organisation" on public.organisations
  for select to authenticated using (id = public.current_org_id());
create policy "Read own colleagues" on public.profiles
  for select to authenticated using (org_id = public.current_org_id());
create policy "Read own evidence" on public.evidence
  for select to authenticated using (org_id = public.current_org_id());
create policy "Read own activity" on public.activity_log
  for select to authenticated using (org_id = public.current_org_id());

revoke all on public.organisations, public.profiles, public.evidence, public.activity_log
  from anon, authenticated;
grant select on public.organisations, public.profiles, public.evidence, public.activity_log
  to authenticated;

-- 4. Add a linked record to the activity log
create function public.add_log(p_evidence uuid, p_action text, p_details text)
returns void language plpgsql security definer set search_path = '' as $$
declare
  v_org uuid := public.current_org_id();
  v_name text;
  v_prev text;
  v_time timestamptz := clock_timestamp();
begin
  perform pg_advisory_xact_lock(hashtext(v_org::text));
  select full_name into v_name from public.profiles where id = auth.uid();
  select row_hash into v_prev from public.activity_log
    where org_id = v_org order by id desc limit 1;
  v_prev := coalesce(v_prev, 'START');
  insert into public.activity_log
    (org_id, evidence_id, actor_name, action, details, created_at, prev_hash, row_hash)
  values (v_org, p_evidence, v_name, p_action, p_details, v_time, v_prev,
    encode(sha256(convert_to(concat_ws('|', v_prev, v_org, p_evidence, v_name,
      p_action, p_details, extract(epoch from v_time)), 'UTF8')), 'hex'));
end $$;

-- 5. Actions the app can use
create function public.create_organisation(p_org_name text, p_full_name text)
returns void language plpgsql security definer set search_path = '' as $$
declare v_org uuid;
begin
  if auth.uid() is null then raise exception 'Please log in'; end if;
  if trim(p_org_name) = '' or trim(p_full_name) = '' then
    raise exception 'Name is required'; end if;
  insert into public.organisations (name) values (trim(p_org_name)) returning id into v_org;
  insert into public.profiles values (auth.uid(), v_org, trim(p_full_name), 'administrator');
  perform public.add_log(null, 'Organisation created', trim(p_org_name));
end $$;

create function public.join_organisation(p_code text, p_full_name text, p_role text)
returns void language plpgsql security definer set search_path = '' as $$
declare v_org uuid;
begin
  if auth.uid() is null then raise exception 'Please log in'; end if;
  if trim(p_full_name) = '' then raise exception 'Name is required'; end if;
  if p_role is null or p_role not in ('investigator', 'examiner') then
    raise exception 'Choose investigator or examiner'; end if;
  select id into v_org from public.organisations where join_code = upper(trim(p_code));
  if v_org is null then raise exception 'Wrong join code'; end if;
  insert into public.profiles values (auth.uid(), v_org, trim(p_full_name), p_role);
  perform public.add_log(null, 'User joined', trim(p_full_name) || ' as ' || p_role);
end $$;

create function public.register_evidence(
  p_case_ref text, p_title text, p_file_name text, p_file_size bigint, p_sha256 text)
returns uuid language plpgsql security definer set search_path = '' as $$
declare v_id uuid;
begin
  if public.my_role() is distinct from 'investigator' then
    raise exception 'Only investigators can register evidence'; end if;
  insert into public.evidence
    (org_id, case_ref, title, file_name, file_size, sha256, custodian_id)
  values (public.current_org_id(), p_case_ref, p_title, p_file_name, p_file_size,
    p_sha256, auth.uid())
  returning id into v_id;
  perform public.add_log(v_id, 'Evidence registered', 'SHA-256: ' || p_sha256);
  return v_id;
end $$;

create function public.transfer_evidence(p_evidence uuid, p_to uuid, p_reason text)
returns void language plpgsql security definer set search_path = '' as $$
declare v_to_name text;
begin
  if coalesce(trim(p_reason), '') = '' then raise exception 'Reason is required'; end if;
  select full_name into v_to_name from public.profiles
    where id = p_to and org_id = public.current_org_id()
      and role <> 'administrator' and id <> auth.uid();
  if v_to_name is null then raise exception 'Choose a valid receiver'; end if;
  update public.evidence set custodian_id = p_to
    where id = p_evidence and org_id = public.current_org_id() and custodian_id = auth.uid();
  if not found then raise exception 'Only the current custodian can transfer this'; end if;
  perform public.add_log(p_evidence, 'Custody transferred',
    'To: ' || v_to_name || '. Reason: ' || trim(p_reason));
end $$;

create function public.verify_evidence(p_evidence uuid, p_sha256 text)
returns boolean language plpgsql security definer set search_path = '' as $$
declare v_saved text; v_ok boolean;
begin
  select sha256 into v_saved from public.evidence
    where id = p_evidence and org_id = public.current_org_id();
  if v_saved is null then raise exception 'Evidence not found'; end if;
  v_ok := coalesce(v_saved = p_sha256, false);
  perform public.add_log(p_evidence, 'Evidence verified',
    case when v_ok then 'Match' else 'No match' end);
  return v_ok;
end $$;

-- 6. Only logged-in users can use these actions
revoke execute on all functions in schema public from public, anon, authenticated;
grant execute on function
  public.current_org_id(), public.my_role(),
  public.create_organisation(text, text),
  public.join_organisation(text, text, text),
  public.register_evidence(text, text, text, bigint, text),
  public.transfer_evidence(uuid, uuid, text),
  public.verify_evidence(uuid, text)
to authenticated;
