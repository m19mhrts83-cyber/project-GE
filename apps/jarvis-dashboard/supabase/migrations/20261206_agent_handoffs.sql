-- 4者（大佐・番頭・ホーク・ジュゲム）の交代（代行）ログ（2026-12-06・#ai-hub 12/6 松野さん依頼）
-- jarvis-dashboard PJ
--
-- 1行 = 「誰の仕事を・誰が・どのモデルで・なぜ代わったか」（kind=handoff）
--        または「誰が今いない／戻った」（kind=presence）。
-- owner_decisions に入れない理由: あちらは松野さんの判断の台帳で、314 の週次監査・
-- ループウェアがそのまま読む。エージェント同士の交代を混ぜると判断の比率が崩れる。
--
-- 書き込み: scripts/agent_handoff_log.py（Mac・番頭 VM）か PostgREST へ直接 POST（service_role）。
-- 読む: ダッシュボード /agent-handoffs（サーバー側 service_role）、scripts/agent_handoff_weekly.py。
-- 追加のみ。既存行は直さない（間違いは打ち消しの1行を足す）。試しの行は is_test=true。

create table if not exists public.agent_handoffs (
  id bigserial primary key,
  happened_at timestamptz not null default now(),
  kind text not null default 'handoff' check (kind in ('handoff', 'presence')),
  task text,                 -- S1 / S2 / S9 / 食い違いチェック / 別の目線 … （presence では空）
  from_agent text not null,  -- 本来の担当（presence ではその者）
  to_agent text,             -- 代わりにやった者（Orca・番頭・大佐 …）。presence では空
  model text,                -- 代わりに使ったモデル（Claude Sonnet など）
  reason text,               -- なぜ（残量18% など）
  result text,               -- handoff: done / partial / failed / skipped。presence: absent / present
  until_at timestamptz,      -- presence=absent の戻り見込み（分かる時だけ）
  source text,               -- 書いた者・経路（mac_cli / banto_vm / rest など）
  is_test boolean not null default false,
  idem_key text unique,      -- 同じ記録の二重書きを防ぐ
  payload jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create index if not exists agent_handoffs_time_idx on public.agent_handoffs (happened_at desc);
create index if not exists agent_handoffs_kind_time_idx on public.agent_handoffs (kind, happened_at desc);

alter table public.agent_handoffs enable row level security;
revoke all on table public.agent_handoffs from anon, authenticated;
grant select, insert on table public.agent_handoffs to service_role;
grant usage, select on sequence public.agent_handoffs_id_seq to service_role;

comment on table public.agent_handoffs is
  'Substitution log among the 4 agents (who covered whose task, with which model, why). Append-only; is_test marks trial rows.';
