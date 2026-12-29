-- 登録人数の集計を GitHub Actions から「読むだけ」で取る口（アイテム745・1本目の並行照合。2026-12-29 松野さん了承）
-- kamiooya-qa-tokyo PJ。手順: docs/AIエージェントチーム/AI無し移行_1本目_登録人数の並行照合_20261229.md
-- 返すのは件数・自動承認の時刻・モードだけ。会員の名前・メール・番号・ID は返さない。
-- 足すだけ（既存の表・関数・権限は変えない）。何度当てても同じ結果になる。
-- 消す時は supabase/rollback/20270104_qa_registration_shadow_read_drop.sql

begin;

do $$
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'shadow745_reader') then
    create role shadow745_reader nologin noinherit;
  end if;
end;
$$;
alter role shadow745_reader nologin noinherit nocreatedb nocreaterole;
-- 関数の持ち主を移すためだけの一時の権限。最後に外す
grant shadow745_reader to current_user with inherit true, set true;

create schema if not exists shadow745_private;
revoke all on schema shadow745_private from public, anon, authenticated, service_role;
grant usage on schema shadow745_private to shadow745_reader;

create table if not exists shadow745_private.tokens (
  token_sha256 text primary key check (token_sha256 ~ '^[0-9a-f]{64}$'
    and token_sha256 <> 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855'),
  created_at timestamptz not null default now(),
  revoked_at timestamptz
);
alter table shadow745_private.tokens enable row level security;
revoke all on shadow745_private.tokens from public, anon, authenticated, service_role, shadow745_reader;

create or replace function shadow745_private.token_ok(p_token text)
returns boolean
language sql stable security definer set search_path = ''
as $$
  select length(coalesce(p_token, '')) >= 64 and exists (
    select 1 from shadow745_private.tokens k
     where k.revoked_at is null and k.token_sha256 = encode(sha256(convert_to(p_token, 'UTF8')), 'hex'));
$$;
revoke all on function shadow745_private.token_ok(text) from public, anon, authenticated, service_role;
grant execute on function shadow745_private.token_ok(text) to shadow745_reader;

create or replace view shadow745_private.v_days as
  select day, total, active, pending, stopped, recorded_at from public.qa_registration_daily;
-- user_id・key_hash は出さない
create or replace view shadow745_private.v_sheet_approvals as
  select status, created_at from public.qa_application_auto_approvals;
create or replace view shadow745_private.v_signup_approvals as
  select approved_at from public.qa_registration_auto_approvals;
create or replace view shadow745_private.v_mode as
  select case when auto_approve ->> 'mode' in ('off', 'dry-run', 'on') then auto_approve ->> 'mode' end as mode
    from public.qa_application_meta where id = 1;

revoke all on all tables in schema shadow745_private from public, anon, authenticated, service_role;
grant select on shadow745_private.v_days, shadow745_private.v_sheet_approvals,
  shadow745_private.v_signup_approvals, shadow745_private.v_mode to shadow745_reader;

-- 引数なし。STABLE なので中で書けない
create or replace function public.qa_registration_shadow_read()
returns jsonb
language plpgsql stable security definer set search_path = ''
as $$
begin
  if not shadow745_private.token_ok(nullif(current_setting('request.headers', true), '')::json ->> 'x-shadow-token') then
    return jsonb_build_object('ok', false, 'kind', 'not_authorized');
  end if;
  return jsonb_build_object(
    'ok', true,
    'as_of', now(),
    'days', (select coalesce(jsonb_agg(to_jsonb(d) order by d.day desc), '[]'::jsonb)
               from (select * from shadow745_private.v_days order by day desc limit 5) d),
    'sheet_approvals', (select coalesce(jsonb_agg(to_jsonb(a) order by a.created_at), '[]'::jsonb)
                          from shadow745_private.v_sheet_approvals a),
    'signup_approvals', (select coalesce(jsonb_agg(s.approved_at order by s.approved_at), '[]'::jsonb)
                           from shadow745_private.v_signup_approvals s),
    'mode', (select m.mode from shadow745_private.v_mode m));
end;
$$;

revoke all on function public.qa_registration_shadow_read() from public, anon, authenticated, service_role;
grant execute on function public.qa_registration_shadow_read() to anon;

grant create on schema public to shadow745_reader;
alter function public.qa_registration_shadow_read() owner to shadow745_reader;
revoke create on schema public from shadow745_reader;
revoke shadow745_reader from current_user;

commit;
