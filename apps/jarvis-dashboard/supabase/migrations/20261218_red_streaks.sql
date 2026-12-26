-- 続いている赤（KPI タブ /kpi → /kpi/red）— 2026-12-18 松野さん決定
-- 赤はまずラス隊長（300）が一次対応し、続く物だけ松野さんが判断する。松野さんは KPI で気付く。
-- 収集: scripts/jarvis_red_streaks.py collect --push（GHA red-streaks.yml・1日3回）。Slack #ops・#consult・#report・#ai-hub の 🔴 を信号ごとに。
-- 段階と次に見る日: scripts/jarvis_red_streaks.py set（ラス隊長・大佐）。収集は red_signal_stage を触らない。
-- 中身の1行・返信には取引先名が入ることがある（非公開の DB にだけ置く。公開リポ・GHA ログには出さない）。

create table if not exists public.red_signal_events (
  id bigserial primary key,
  signal_key text not null check (length(signal_key) between 1 and 200),
  signal_id text not null,
  ts text not null,                       -- Slack の投稿 ts
  day date not null,                      -- JST
  posted_at timestamptz,
  color text not null check (color in ('red', 'yellow', 'green', 'white')),
  line text check (line is null or length(line) <= 300),
  channel text,
  permalink text,
  poster text,
  replies jsonb not null default '[]'::jsonb,   -- [{ts, who, text}] スレッドで手を打った記録
  created_at timestamptz not null default now(),
  unique (signal_key, ts)
);
create index if not exists red_signal_events_sid_idx on public.red_signal_events (signal_id, ts desc);
create index if not exists red_signal_events_day_idx on public.red_signal_events (day desc);

create table if not exists public.red_signals (
  signal_key text primary key,
  id text not null unique,                -- sha1(signal_key) の先頭12桁。画面の URL に使う
  agent_no text,
  role_name text,
  room text,
  captain text,
  first_red_on date,
  last_red_on date,
  run_days integer,                       -- 初めて赤の日〜最後の赤の日（暦日）
  red_days integer,
  red_posts integer,
  is_open boolean not null default true,
  closed_on date,
  closed_why text check (closed_why is null or closed_why in ('green', 'quiet')),
  over_line boolean not null default false,
  runs_total integer,
  latest_line text,
  latest_permalink text,
  latest_channel text,
  updated_at timestamptz not null default now()
);

create table if not exists public.red_signal_stage (
  signal_id text primary key,
  signal_key text not null,
  stage text check (stage is null or stage in ('rasu', 'owner', 'yellow', 'resolved')),
  next_look_on date,
  updated_by text,
  note text check (note is null or length(note) <= 300),
  updated_at timestamptz not null default now()
);

create table if not exists public.red_signal_stage_log (
  id bigserial primary key,
  signal_id text not null,
  signal_key text not null,
  stage text,
  next_look_on date,
  by_name text,
  note text,
  created_at timestamptz not null default now()
);
create index if not exists red_signal_stage_log_sid_idx on public.red_signal_stage_log (signal_id, created_at desc);

do $$
declare t text;
begin
  foreach t in array array['red_signal_events', 'red_signals', 'red_signal_stage', 'red_signal_stage_log'] loop
    execute format('alter table public.%I enable row level security', t);
    execute format('revoke all on table public.%I from anon, authenticated', t);
    execute format('grant select, insert, update, delete on table public.%I to service_role', t);
  end loop;
end $$;
grant usage, select on sequence public.red_signal_events_id_seq to service_role;
grant usage, select on sequence public.red_signal_stage_log_id_seq to service_role;

comment on table public.red_signals is 'Red signals that keep coming back (KPI /kpi/red). Rebuilt by scripts/jarvis_red_streaks.py; stage is in red_signal_stage.';
