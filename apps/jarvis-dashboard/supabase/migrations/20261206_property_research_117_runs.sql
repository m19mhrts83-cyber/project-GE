-- 117 物件調査代行係の台帳（2026-12-06・松野さん決定「調べ結果の記録は Supabase に置き、Jarvis ダッシュボードで見る」）
-- jarvis-dashboard PJ
--
-- 1行 = 117 の1回の実行（scripts/jarvis_property_research_117.py の prepare／finish が閉じた回）。
--        日付・予定の担当（曜日の担当表）・実際の担当・代理かどうか・件数・状態・run_id。
-- 物件名・所在・URL・金額は入れない（件数と成否だけ。物件の中身は KURASHIFT の kurashift_re_deals 側）。
--
-- 書き込み: scripts/jarvis_property_research_117.py --mode apply（service_role・run_id で upsert。
--           書けない時は Mac の非公開の待ち行列に残し、次の apply で書く）。
-- 読む: ダッシュボード /agent-handoffs の「117 物件調査の台帳」（サーバー側 service_role）。
-- 足すだけ（既存の表は変えない）。何度当てても同じ結果になる。試しの行は is_test=true。

create table if not exists public.property_research_117_runs (
  id bigserial primary key,
  run_id text not null unique,
  run_date date not null,
  planned_owner text check (planned_owner in ('hawk', 'banto', 'orca', 'matsuno')),
  holder text check (holder in ('hawk', 'banto', 'orca', 'matsuno')),
  executor text check (executor in ('hawk', 'banto', 'orca', 'matsuno')),
  is_proxy boolean not null default false,   -- 予定の担当と実際の担当が違う（117 が代理に入った）
  trigger text check (trigger in ('manual', 'schedule', 'stop_notice')),
  targets integer not null default 0 check (targets >= 0),
  passed integer not null default 0 check (passed >= 0),
  held integer not null default 0 check (held >= 0),
  imported integer not null default 0 check (imported >= 0),
  inserted integer not null default 0 check (inserted >= 0),
  updated integer not null default 0 check (updated >= 0),
  import_failed integer not null default 0 check (import_failed >= 0),
  b_lane integer not null default 0 check (b_lane >= 0),
  result text not null check (result in ('success', 'partial', 'failed')),
  final_status text,                         -- 正常／正常0件／担当外／一部／失敗…／異常…／途中停止
  mode text not null default 'apply' check (mode in ('trial', 'dry-run', 'apply')),
  reason text,
  is_test boolean not null default false,
  started_at timestamptz,
  finished_at timestamptz,
  payload jsonb not null default '{}'::jsonb check (jsonb_typeof(payload) = 'object'),
  created_at timestamptz not null default now()
);

create index if not exists property_research_117_runs_date_idx
  on public.property_research_117_runs (run_date desc, finished_at desc);

alter table public.property_research_117_runs enable row level security;
revoke all on table public.property_research_117_runs from anon, authenticated;
grant select, insert, update on table public.property_research_117_runs to service_role;
grant usage, select on sequence public.property_research_117_runs_id_seq to service_role;

comment on table public.property_research_117_runs is
  'Ledger of agent 117 (property research proxy) runs: one row per run (owner, proxy flag, counts, result). No property names, URLs or prices.';
