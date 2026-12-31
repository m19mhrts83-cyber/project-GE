-- Zaim 連携: 口座×日の記録（アイテム825・アイテム822 の段1）
-- jarvis-dashboard PJ
-- 設計: 非公開（Mac の ~/.jarvis_reports/item822/design_v1_20261231.md §6.2）
--
-- 足すだけ（既存の表・関数・権限は変えない）。何度当てても同じ結果になる。
-- 1行 = 1つの口座の、1日分の状態。毎日 12:00 の回の最後に scripts/jarvis_zaim_link_kpi.py --push が
-- 同じ日の行を上書きする（日々の履歴）。口座の名前・番号・金額は入れない。
--   account_key … 監視の名簿の id、または名簿外は 'x_' ＋ 名前の短いハッシュ
-- その日の連携設定ページの写しが無い（当日の物でない）日は status='unverified'
-- （正常とも止まりとも数えない）。
-- 書くのは Mac の scripts/jarvis_zaim_link_kpi.py（service_role）。
-- 読むのは名簿の人（画面）と service_role。画面からの書き込みの口は作らない。
-- 前提: private.app_is_member()（20261129_app_members_a_table.sql）

create table if not exists public.zaim_link_daily (
  day date not null,
  account_key text not null
    check (account_key ~ '^[a-z0-9][a-z0-9_~-]{0,59}$'),
  status text not null
    check (status in ('ok', 'manual_kept', 'stopped', 'manual_only', 'long_dead', 'excluded', 'unverified')),
  cause text,                                   -- 今の KPI の原因の型（止まりの時だけ）
  blocked_by text
    check (blocked_by is null or blocked_by in ('bank')),   -- 'bank' = 銀行側の停止
  method text
    check (method is null or method in ('api', 'idpw', 'apikey', 'none', 'unknown')),
  last_updated timestamptz,                     -- Zaim の最終更新
  snapshot_at timestamptz,                      -- その日の写しの時刻
  bot_actions jsonb not null default '[]'::jsonb
    check (jsonb_typeof(bot_actions) = 'array'),    -- [{action, result, trigger, run_id, at}]
  human_actions jsonb not null default '[]'::jsonb
    check (jsonb_typeof(human_actions) = 'array'),  -- [{action, basis: observed|inferred, at}]
  fixed_by text
    check (fixed_by is null or fixed_by in ('bot', 'human', 'zaim_auto', 'unknown')),
  fixed_basis text
    check (fixed_basis is null or fixed_basis in ('observed', 'inferred')),
  created_at timestamptz not null default now(),
  primary key (day, account_key)
);

create index if not exists zaim_link_daily_key_day_idx
  on public.zaim_link_daily (account_key, day desc);

alter table public.zaim_link_daily enable row level security;

drop policy if exists zaim_link_daily_member_read on public.zaim_link_daily;
create policy zaim_link_daily_member_read on public.zaim_link_daily
  for select to authenticated using ((select private.app_is_member()));

-- 権限: anon には付けない。画面（authenticated）は読むだけ。書くのは service_role だけ。
revoke all on table public.zaim_link_daily from public, anon, authenticated, service_role;
grant select on table public.zaim_link_daily to authenticated;
grant select, insert, update on table public.zaim_link_daily to service_role;

comment on table public.zaim_link_daily is
  'Zaim link per-account daily record (no names/numbers/amounts). unverified = no same-day snapshot. Written by scripts/jarvis_zaim_link_kpi.py on the Mac (service_role); read by members on the dashboard.';
