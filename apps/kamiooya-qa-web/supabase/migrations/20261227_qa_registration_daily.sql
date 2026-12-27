-- 登録人数の推移（2026-12-27 松野さん・アイテム670）。追加のみ。件数だけで、会員の名前・メール・番号・ID は置かない。
-- 登録者の正本は Raimo の users で、承認待ち・停止の「その日の数」は後から分からない。だから取り込みのたびに今日の行を上書きして残す
-- （scripts/kamiooya_registration_daily.py。その日の最後の取り込みの時点の数が残る）。
create table if not exists public.qa_registration_daily (
  day date primary key,                              -- 日本時間の日付
  total integer not null check (total >= 0),         -- 全体＝有効＋停止中＋承認待ち（退会・却下した人は含まない）
  active integer not null check (active >= 0),       -- 有効＝承認済みで、申込シートの退会・滞納で停止していない人（管理者を含む）
  pending integer not null check (pending >= 0),     -- 承認待ち
  stopped integer not null check (stopped >= 0),     -- 承認済みだが停止中
  recorded_at timestamptz not null default now(),
  check (total = active + pending + stopped)
);
-- 新規登録の瞬間の自動承認（raimo-auth の autoApprove）の時刻。取り込みのたびの自動承認は qa_application_auto_approvals にある。
create table if not exists public.qa_registration_auto_approvals (
  id bigint generated always as identity primary key,
  approved_at timestamptz not null default now()
);
create index if not exists qa_registration_auto_approvals_at on public.qa_registration_auto_approvals (approved_at);
alter table public.qa_registration_daily enable row level security;
alter table public.qa_registration_auto_approvals enable row level security;
revoke all on public.qa_registration_daily, public.qa_registration_auto_approvals from public, anon, authenticated;
grant select, insert, update on public.qa_registration_daily to service_role;
grant select, insert on public.qa_registration_auto_approvals to service_role;
