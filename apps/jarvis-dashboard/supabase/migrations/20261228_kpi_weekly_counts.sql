-- 週ごとの KPI の数（アイテム650・質問の重複／フォロー放置／AI 間の連絡数）
-- jarvis-dashboard PJ (idkdqneutpvkhxhpjtgc)
-- 使い方: docs/AIエージェントチーム/81_質問KPI_20261226.md
--
-- 足すだけ（既存の表・関数・権限は変えない）。何度当てても同じ結果になる。
-- 入るのは数と、決まった短い断り書きだけ（質問の文・答え・宛先・題名は入れない）。
-- 未計測は state='unmeasured' で、数は必ず空（0 と書けないように制約で止める）。
-- topic で分けるので、ほかの週次 KPI（トークン量・アイテム649）も同じ型で足せる。
-- 書くのは Mac の scripts/jarvis_kpi_question_weekly.py、読むのは Dashboard（どちらも service_role）。

create table if not exists public.kpi_weekly_counts (
  topic text not null check (topic ~ '^[a-z][a-z0-9_]{0,39}$'),       -- question
  week_start date not null check (extract(isodow from week_start) = 6), -- 土曜始まり（土 0:00〜金 24:00・日本時間）
  metric text not null check (metric ~ '^[a-z][a-z0-9_]{0,59}$'),
  route text not null check (route ~ '^[a-z][a-z0-9_]{0,39}$'),       -- どの経路で数えたか
  is_test boolean not null,
  state text not null check (state in ('measured', 'partial', 'unmeasured')),
  numerator bigint check (numerator >= 0),
  denominator bigint check (denominator >= 0),
  value double precision check (value >= 0),                          -- 率・時間・1件あたり（単位は metric ごとに決まる）
  reason text check (reason ~ '^[a-z][a-z0-9_]{0,59}$'),              -- partial・unmeasured の理由（記号）
  note text check (char_length(note) <= 120),                         -- 画面に出す断り書き（決まった文だけ）
  counted_at timestamptz not null default now(),
  primary key (topic, week_start, metric, route, is_test),
  check (state <> 'unmeasured' or (numerator is null and denominator is null and value is null)),
  check (state = 'measured' or reason is not null),
  check (state = 'unmeasured' or numerator is not null)
);

create index if not exists kpi_weekly_counts_week_idx on public.kpi_weekly_counts (topic, week_start desc);

alter table public.kpi_weekly_counts enable row level security;
revoke all on table public.kpi_weekly_counts from public, anon, authenticated, service_role;
grant select, insert, update on table public.kpi_weekly_counts to service_role;

comment on table public.kpi_weekly_counts is
  'Weekly KPI counts (numbers only, no message text). unmeasured rows never carry a number. Written by scripts/jarvis_kpi_question_weekly.py on the Mac; read by the dashboard with service_role.';
