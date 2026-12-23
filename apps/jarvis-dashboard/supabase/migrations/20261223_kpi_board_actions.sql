-- KPI ボード（/kpi/boards）のボタン「済み・あとで・担当に渡す」の受け皿（アイテム592・2026-12-23 大佐了承）
-- jarvis-dashboard PJ
--
-- 画面（Vercel の server action・ログイン済みの本人だけ）が1押し＝1行を入れる。
-- 「担当に渡す」は pending で入る。Orca の定時が scripts/jarvis_kpi_board_handoff.py check で大佐を起こし、大佐がアイテムにして mark で sent を書く。
-- 入るのは行の id・題・値・開く先・ボタン・時刻だけ（取引先名・金額は入れない。月1の物は一覧に出ないので対象外）。
-- 読み書きは service role だけ（画面の読み書きも、ログインを確かめた後に service role で行う）。

create table if not exists public.kpi_board_actions (
  id bigint generated always as identity primary key,
  created_at timestamptz not null default now(),
  row_id text not null check (length(row_id) between 1 and 200),      -- ボードの行の id（例 owner_wait・red:<信号の id>）
  action text not null check (action in ('done', 'later', 'handoff')), -- 済み・あとで・担当に渡す
  title text check (title is null or length(title) <= 200),           -- 押した時の題
  value text check (value is null or length(value) <= 60),            -- 押した時の値
  href text check (href is null or length(href) <= 300),              -- 開く先（アプリの中の道だけ）
  hide_until timestamptz,                                             -- 済み・あとで: ここまで隠す（次の日の朝 7:00 JST）
  handoff_state text check (handoff_state is null or handoff_state in ('pending', 'sent', 'failed')),
  handoff_at timestamptz,
  handoff_tries integer not null default 0,
  handoff_error text check (handoff_error is null or length(handoff_error) <= 300),
  idem_key text not null unique                                       -- 行＋ボタン＋日（JST）。二度押し・再送でも1行
);

create index if not exists kpi_board_actions_created_idx on public.kpi_board_actions (created_at desc);
create index if not exists kpi_board_actions_handoff_idx on public.kpi_board_actions (handoff_state) where handoff_state = 'pending';

alter table public.kpi_board_actions enable row level security;
revoke all on table public.kpi_board_actions from anon, authenticated;
grant select, insert, update on table public.kpi_board_actions to service_role;
-- 表を作った直後は、既定の権限で service_role に delete・truncate・references・trigger も付く。行は消さない決まりなので外す（2026-12-23 本番で確認・大佐）
revoke delete, truncate, references, trigger on table public.kpi_board_actions from service_role;
grant usage, select on sequence public.kpi_board_actions_id_seq to service_role;

comment on table public.kpi_board_actions is
  'KPI board buttons (done / later / handoff): one row per press. Row id, title, value, in-app path and timestamps only (no partner names or amounts). Written by the dashboard server action; handoff rows are picked up by scripts/jarvis_kpi_board_handoff.py on the Mac.';
