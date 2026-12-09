-- 申込シート（オレンジフォーム連携）との照合用（案A、2026-12-09 第5回運営協議）。追加のみ。
-- 平文の氏名・会員番号・メールは置かない。会員番号＋メールのハッシュと、ステータスの振り分けだけを置く。
-- 同期: scripts/kamiooya_application_sync.py（1日1回、日付が変わった直後）。判定: lib/applicationAccess.ts（raimo-auth）。
create table if not exists public.qa_application_entries (
  key_hash text primary key check (key_hash ~ '^[0-9a-f]{64}$'),
  state text not null check (state in ('paid','unpaid','withdrawn','unknown')),
  status_label text not null default '' check (char_length(status_label) <= 40),  -- シートのステータス欄の文言（管理画面で同じ言葉を出す）
  applied_on date,                                    -- 登録日時の日付（月初の件数用）
  ever_paid boolean not null default false,           -- 一度でも支払い済みになったか（申込直後の未払いは停止しない）
  inactive_since date,                                -- 退会・未払いに変わった日（JST）。翌月1日から停止。支払い済みに戻ると空
  updated_at timestamptz not null default now()
);
create table if not exists public.qa_application_meta (
  id integer primary key default 1 check (id = 1),
  row_count integer not null default 0,
  state_counts jsonb not null default '{}'::jsonb,
  synced_at timestamptz not null default now()
);
alter table public.qa_application_entries enable row level security;
alter table public.qa_application_meta enable row level security;
revoke all on public.qa_application_entries, public.qa_application_meta from public, anon, authenticated;
grant select, insert, update, delete on public.qa_application_entries, public.qa_application_meta to service_role;
