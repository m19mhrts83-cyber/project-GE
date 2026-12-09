-- 記録の健康（integrity_checks）— 毎朝の見張りの結果と是正ループ（2026-12-08 松野さん）
-- jarvis-dashboard PJ
--
-- 1行 = ある朝（check_date）の1項目（check_name）の結果。
--   status   : ok / miss / escalated（2日続けて miss）
--   owner_bot: miss のときの担当ボット（surface から決める。分からなければ大佐）
--   fixed_at : その後の朝に ok に戻ったとき、miss 行に入れる
--   auto_fixed: 見張りが自分で直したとき（例: アイテムの答えの取り込み漏れ）true。中身は detail に書く
-- 書く: scripts/jarvis_record_health_watch.py（Mac・service_role）。読む: ダッシュボードのサーバー側。
-- 判断ログ（owner_decisions）など他の表の行は変えない。今後ほかの定時（使用量・バックアップ・空振り）も
-- check_group を変えて同じ表に足す。秘密・本文は入れない（件数・日付・パスだけ）。

create table if not exists public.integrity_checks (
  id bigserial primary key,
  check_date date not null,
  check_group text not null default 'records',   -- records / usage / backup / schedule …
  check_name text not null,                      -- 例 owner_decisions:orca_item / orca_item:unrecorded / diary:2026-12-07:drive
  status text not null check (status in ('ok', 'miss', 'escalated')),
  detail text,
  metrics jsonb not null default '{}'::jsonb,
  owner_bot text,
  auto_fixed boolean not null default false,
  fixed_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (check_date, check_name)
);

create index if not exists integrity_checks_date_idx on public.integrity_checks (check_date desc);
create index if not exists integrity_checks_open_idx on public.integrity_checks (check_name, check_date desc)
  where status <> 'ok' and fixed_at is null;

alter table public.integrity_checks enable row level security;
revoke all on table public.integrity_checks from anon, authenticated;
grant select, insert, update, delete on table public.integrity_checks to service_role;
grant usage, select on sequence public.integrity_checks_id_seq to service_role;

comment on table public.integrity_checks is
  'Morning integrity watch results (owner_decisions per surface, Orca item answers, Obsidian diary on Mac/Drive). Counts only.';
