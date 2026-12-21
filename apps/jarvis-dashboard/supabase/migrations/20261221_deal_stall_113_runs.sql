-- 113 物件買進め確認係: 停滞案件の見回りの記録（2026-12-21 松野さん #ai-hub・Q2）
-- jarvis-dashboard PJ（KURASHIFT の kurashift_re_deals と同じ Supabase）。画面は /deal-stall-113。
--
-- 1行 = 見回り1回（run_id）。書くのは scripts/jarvis_deal_stall_113.py（月曜カードの回＝GHA deal-active-113.yml、手動の run）。
--   trigger : monday_card（月曜カードの頭の1行と一緒）/ manual（手で run）
--   status  : ok / partial（動いた日が出せない案件あり）/ failed（読めない・記録が書けない。停滞0件とは扱わない）
--   items   : [{deal_id, ref, stage, idle_days, priority, due, viewing_overdue, no_date}] 停滞の案件だけ
-- 物件名・取引先・金額は入れない（案件 id・段階・日数・件数だけ。名前は画面で kurashift_re_deals から引く）。
-- 優先度の線（rules）: 14日動きなし＝中・21日以上＝高・内見日超過＝中（2026-12-21 松野さん Q1=B）
-- 戻し方: drop table if exists public.deal_stall_113_runs;

create table if not exists public.deal_stall_113_runs (
  id bigserial primary key,
  run_id text not null unique check (length(run_id) between 8 and 80),
  ran_at timestamptz not null,
  day date not null,                                  -- 基準日（JST）
  trigger text not null default 'manual' check (trigger in ('monday_card', 'manual')),
  status text not null check (status in ('ok', 'partial', 'failed')),
  targets integer,                                    -- 見た案件（読めなければ null）
  not_target integer,
  stalled integer,
  high integer,
  mid integer,
  low integer,
  due integer,                                        -- 次回確認日の超過
  viewing_overdue integer,                            -- 内見日が過ぎたのに内見済でない
  no_date integer,                                    -- 動いた日が出せない
  by_stage jsonb not null default '{}'::jsonb,
  items jsonb not null default '[]'::jsonb,
  failures jsonb not null default '[]'::jsonb,
  head_line text check (head_line is null or length(head_line) <= 300),
  rules jsonb,
  created_at timestamptz not null default now()
);

create index if not exists deal_stall_113_runs_ran_idx on public.deal_stall_113_runs (ran_at desc);

alter table public.deal_stall_113_runs enable row level security;
revoke all on table public.deal_stall_113_runs from anon, authenticated;
grant select, insert, update, delete on table public.deal_stall_113_runs to service_role;
grant usage, select on sequence public.deal_stall_113_runs_id_seq to service_role;

comment on table public.deal_stall_113_runs is
  '113 stalled-deal watch: one row per run. Counts, stage, idle days and deal ids only (no names, partners or amounts). Written by scripts/jarvis_deal_stall_113.py.';
