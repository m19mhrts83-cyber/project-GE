-- 申込シートの取り込みのたびの自動承認（2026-12-21 松野さん決定）。追加のみ。
-- 取り込み（scripts/kamiooya_application_sync.py → kamiooya_application_auto_approve.py）が、承認待ちで
-- 「シートに載っていて支払い済み」に合う人を承認し、承認メールを送る。ここはその記録と二重承認・二重メールの防止。
-- 平文の氏名・会員番号・メールは置かない（Raimo のユーザーIDと、申込シートのキーのハッシュだけ）。
create table if not exists public.qa_application_auto_approvals (
  user_id text primary key check (user_id ~ '^[0-9A-Za-z_\-]{1,64}$'),   -- Raimo のユーザーID。1人1行＝二度承認・二度メールしない
  key_hash text not null check (key_hash ~ '^[0-9a-f]{64}$'),
  status text not null check (status in ('approving','approved','mail_failed')),
  created_at timestamptz not null default now(),
  approved_at timestamptz
);
-- 最後の回の件数（承認待ち・条件に合う・人の確認へ・モードなど）。管理画面の「申込シート」欄に出す。
alter table public.qa_application_meta add column if not exists auto_approve jsonb;
alter table public.qa_application_auto_approvals enable row level security;
revoke all on public.qa_application_auto_approvals from public, anon, authenticated;
grant select, insert, update, delete on public.qa_application_auto_approvals to service_role;
