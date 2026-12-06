-- ループウェア（Nody）の物件判断ボタンから積む依頼（アイテム307・2026-12-06）
-- jarvis-dashboard (idkdqneutpvkhxhpjtgc)
--
-- 1物件×1種類で1行。押した判断そのものは owner_decisions（surface=kurashift_deal・source=loopware）に残し、
-- ここには「次の工程への依頼」と、その結果（下書き・調査結果）だけを持つ。
--   kind=inquiry_draft … 問い合わせ（資料請求）メールの下書きを作る。送信はしない（送るのは既存の了承の流れ）
--   kind=deep_research … 内見に行くか判断できるよう詳しく調べる。結果は result に戻し、同じ物件に表示する
-- kurashift_jobs には積まない（Mac の job worker が知らない種類を failed にするため・送信ジョブと混ぜないため）。
-- 拾い手は scripts/loopware_deal_requests.py（claim → complete／fail）。
-- 足すだけ（既存の表は変えない）。何度当てても同じ結果になる。

create table if not exists public.loopware_deal_requests (
  id uuid primary key default gen_random_uuid(),
  deal_id uuid not null references public.kurashift_re_deals(id) on delete cascade,
  kind text not null check (kind in ('inquiry_draft', 'deep_research')),
  status text not null default 'requested'
    check (status in ('requested', 'in_progress', 'done', 'failed', 'cancelled')),
  requested_by text not null default 'owner' check (requested_by in ('owner', 'bot')),
  decision_idem_key text,                    -- owner_decisions.payload.idem_key へのつなぎ
  decision_id bigint,                        -- owner_decisions.id（書けた時だけ）
  note text,
  result jsonb not null default '{}'::jsonb check (jsonb_typeof(result) = 'object'),
  error_text text,
  claimed_by text,                           -- 拾った担当（例: 117・orca-claude・script）
  attempts integer not null default 0,
  created_at timestamptz not null default now(),
  claimed_at timestamptz,
  finished_at timestamptz,
  updated_at timestamptz not null default now()
);

-- 同じ物件・同じ種類の「依頼中／作業中」は1つだけ（二度押し・電波の再送）
create unique index if not exists loopware_deal_requests_active_uidx
  on public.loopware_deal_requests (deal_id, kind)
  where status in ('requested', 'in_progress');

create index if not exists loopware_deal_requests_status_idx
  on public.loopware_deal_requests (status, kind, created_at);

create index if not exists loopware_deal_requests_deal_idx
  on public.loopware_deal_requests (deal_id, created_at desc);

-- サーバ（service_role）だけが読む・書く。画面はサーバ経由
alter table public.loopware_deal_requests enable row level security;
revoke all on public.loopware_deal_requests from public, anon, authenticated;
grant select, insert, update, delete on public.loopware_deal_requests to service_role;
