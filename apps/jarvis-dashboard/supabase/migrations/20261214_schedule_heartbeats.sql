-- 定時の見張り（schedule_heartbeats）— 全室の定時の「動いている証拠」（2026-12-11 松野さん・アイテム419）
-- jarvis-dashboard PJ。画面は /schedule-watch と KPI タブの「定時実行」カード。
--
-- 1行 = ある定時（job_id）のある日（day・JST）。5分おきの定時も1日1行にまとまる。
--   source = collector : Mac の収集（scripts/jarvis_schedule_watch.py）が外から集めて判定した行。画面はこの行を読む。
--   source = writer    : 各室の定時が自分で書く行（scripts/jarvis_heartbeat.py）。見た件数と結果だけ。収集が collector の行へ取り込む。
--   job_id : orca:<自動化IDの先頭8桁> / gha:<workflow のファイル名> / launchd:<ラベル（com.matsunoma. を省く）> / ext:<名前>
--   last_result : ok（見て異常なし）/ zero（見たが0件）/ alert（見て異常を見つけた）/ error（途中で失敗）
--   state : green（異常なし）/ yellow（空振りの疑い）/ red（異常・失敗）/ black（止まり）/ white（見張りなし）
-- 秘密・本文・取引先名・金額は入れない（件数・時刻・短い理由だけ）。
-- 設計の正本: docs/AIエージェントチーム/72_定時の見張り_棚卸しと設計案_20261211.md

create table if not exists public.schedule_heartbeats (
  id bigserial primary key,
  job_id text not null check (length(job_id) between 3 and 160),
  day date not null,
  source text not null default 'collector' check (source in ('collector', 'writer')),
  room text,                                   -- 持ち主の室（000 / 100 / 300 …。決まっていなければ null）
  owner text,                                  -- 持ち主のボット・社員
  kind text check (kind is null or kind in ('orca', 'gha', 'launchd', 'ext')),
  label text check (label is null or length(label) <= 160),
  interval_min integer,                        -- 予定の間隔（分。読めなければ null）
  runs integer not null default 0,             -- その日に走った回数
  woke integer,                                -- そのうち事前チェックを通って起きた回数（Orca だけ）
  fails integer not null default 0,
  seen integer,                                -- 見た件数（取れる物だけ。取れなければ null）
  last_run_at timestamptz,
  last_result text check (last_result is null or last_result in ('ok', 'zero', 'alert', 'error')),
  next_due_at timestamptz,
  state text check (state is null or state in ('green', 'yellow', 'red', 'black', 'white')),
  streak_days integer,                         -- 異常なしが続いた日数
  ref text check (ref is null or length(ref) <= 200),
  note text check (note is null or length(note) <= 120),
  updated_at timestamptz not null default now(),
  unique (job_id, day, source)
);

create index if not exists schedule_heartbeats_day_idx on public.schedule_heartbeats (day desc, source);

alter table public.schedule_heartbeats enable row level security;
revoke all on table public.schedule_heartbeats from anon, authenticated;
grant select, insert, update, delete on table public.schedule_heartbeats to service_role;
grant usage, select on sequence public.schedule_heartbeats_id_seq to service_role;

comment on table public.schedule_heartbeats is
  'Scheduled-job heartbeats: one row per job per day (JST). collector rows are judged from outside; writer rows are self-reported counts. No secrets or message bodies.';
