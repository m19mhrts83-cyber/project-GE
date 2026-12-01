-- チャットの送信待ち箱（2026-12-02 松野さん: iMessage を Slack のボタン1つで送る）。
-- ダッシュボード（Slack の［📤 iMessageで送る］）が1通ずつ積み、Mac の係
-- （scripts/jarvis_imessage_send_worker.py・launchd）が拾って Messages から送る。
-- ボタンのタップが1通ごとの了承。自動の再送はしない（sending のまま止まったら unknown にして人が確かめる）。
-- 中身は相手の番号と本文（個人情報）なので service_role だけが読める。
create table if not exists public.chat_send_jobs (
  id uuid primary key default gen_random_uuid(),
  triage_id text not null,
  channel text not null default 'imessage' check (channel in ('imessage')),
  to_handle text not null,
  body text not null,
  body_hash text not null,
  status text not null default 'queued'
    check (status in ('queued', 'sending', 'sent', 'failed', 'expired', 'unknown', 'cancelled')),
  -- 押した人（Slack user id）と、結果を返す先のカード
  requested_by text,
  slack_channel text,
  slack_ts text,
  error text,
  created_at timestamptz not null default now(),
  claimed_at timestamptz,
  finished_at timestamptz
);

-- 同じ要対応を二重に送らない（待ち・送信中・送信済みは1件だけ）
create unique index if not exists chat_send_jobs_one_live_idx
  on public.chat_send_jobs (triage_id)
  where status in ('queued', 'sending', 'sent');
create index if not exists chat_send_jobs_queued_idx
  on public.chat_send_jobs (created_at)
  where status = 'queued';

alter table public.chat_send_jobs enable row level security;
revoke all on public.chat_send_jobs from anon, authenticated;
grant select, insert, update, delete on public.chat_send_jobs to service_role;

comment on table public.chat_send_jobs is
  'Chat send queue: Slack button enqueues one message per tap; Mac worker sends via Messages (osascript). No auto-retry.';

