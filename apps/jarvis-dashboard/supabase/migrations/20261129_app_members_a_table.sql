-- 権限の整理（1/2）: ログインできる人の名簿と、規則から使う確認関数。
--
-- これだけを当てても、今の動きは変わらない（規則はまだ差し替えない）。
-- 手順: この A を当てる → 名簿に本人（owner）とボット（bot）を入れる → B を当てる。
-- 名簿は private スキーマに置き、Data API からは見えない。中身の追加・削除は SQL だけで行う。
-- service_role（GitHub Actions・Mac のスクリプト・サーバ処理）は規則の外なので影響しない。

create schema if not exists private;
revoke all on schema private from public;
grant usage on schema private to authenticated, service_role;

create table if not exists private.app_members (
  user_id uuid primary key references auth.users (id) on delete cascade,
  role text not null check (role in ('owner', 'bot')),
  note text,
  created_at timestamptz not null default now()
);

alter table private.app_members enable row level security;
revoke all on table private.app_members from public, anon, authenticated;
grant select, insert, update, delete on table private.app_members to service_role;

-- 名簿に載っているか（本人・ボット）
create or replace function private.app_is_member()
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select exists (
    select 1 from private.app_members m where m.user_id = (select auth.uid())
  );
$$;

-- 本人（owner）か。お金・家計の表はこちらで守る。
create or replace function private.app_is_owner()
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select exists (
    select 1 from private.app_members m
    where m.user_id = (select auth.uid()) and m.role = 'owner'
  );
$$;

revoke all on function private.app_is_member() from public, anon;
revoke all on function private.app_is_owner() from public, anon;
grant execute on function private.app_is_member() to authenticated, service_role;
grant execute on function private.app_is_owner() to authenticated, service_role;

-- 名簿への登録（A を当てた後、SQL エディタか jarvis_supabase_apply_sql.py で。ID はリポに書かない）:
--   insert into private.app_members (user_id, role, note) values
--     ('<本人の UID>', 'owner', '本人'),
--     ('<ボットの UID>', 'bot', 'ボット用アカウント')
--   on conflict (user_id) do update set role = excluded.role, note = excluded.note;
