-- 319 アプリ安全点検係: 点検の記録（2026-12-21 松野さん #ai-hub・U2=B）
-- jarvis-dashboard PJ。画面は /app-security-319。型は 113 の deal_stall_113_runs。
--
-- 1行 = 点検1回（run_id）。書くのは scripts/jarvis_app_security_319.py run（手動のみ・新しい定時なし U1=A）。
--   kind      : deep（頼まれた時の深い点検）/ light（既存の週次 security-weekly の結果を読むだけ）
--   status    : ok / partial（未確認の所あり・結果待ち）/ failed（読めない・書けない。指摘0件とは扱わない）
--   findings  : [{id, category, location, severity}] 種類・リポ内の場所（相対パス:行）・重さ（high/mid/low）だけ
--   unconfirmed: 入口が無く見られなかった所（例: Vercel の設定）。「点検0件」とは別に数える
--   weekly    : 既存の週次点検の件数（全体・対象アプリ分）／ inventory: 構成の件数
-- 鍵の値・秘密・個人情報・指摘の本文は入れない（scripts 側で形を確かめてから書く）。
-- 権限: service_role だけ。anon / authenticated は revoke（画面はサーバー側の service client で読む）。
-- 戻し方: drop table if exists public.app_security_319_runs;

create table if not exists public.app_security_319_runs (
  id bigserial primary key,
  run_id text not null unique check (length(run_id) between 8 and 80),
  ran_at timestamptz not null,
  day date not null,
  trigger text not null default 'manual' check (trigger in ('manual')),
  kind text not null check (kind in ('deep', 'light')),
  target text not null check (length(target) <= 40),
  status text not null check (status in ('ok', 'partial', 'failed')),
  findings_total integer,                              -- 深い点検の結果が無い回は null（0件と区別）
  high integer,
  mid integer,
  low integer,
  findings jsonb not null default '[]'::jsonb,
  unconfirmed jsonb not null default '[]'::jsonb,
  weekly jsonb,
  inventory jsonb,
  head_line text check (head_line is null or length(head_line) <= 300),
  created_at timestamptz not null default now()
);

create index if not exists app_security_319_runs_ran_idx on public.app_security_319_runs (ran_at desc);

alter table public.app_security_319_runs enable row level security;
revoke all on table public.app_security_319_runs from anon, authenticated;
grant select, insert, update, delete on table public.app_security_319_runs to service_role;
grant usage, select on sequence public.app_security_319_runs_id_seq to service_role;

comment on table public.app_security_319_runs is
  '319 app security check: one row per run. Counts, category, repo-relative location and severity only (no secret values, personal data or finding text). Written by scripts/jarvis_app_security_319.py.';
