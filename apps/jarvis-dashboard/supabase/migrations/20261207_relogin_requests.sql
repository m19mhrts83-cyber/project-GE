-- 財務連携の再ログイン「人に頼む口」の依頼表（アイテム321 P2・2026-12-07）
-- jarvis-dashboard PJ
--
-- 1行 = 松野さんに「1分ください」と頼む 1 件（サイト・種類・状態）。
-- パスワード・口座番号・残高は入れない。入れてよいのは次の短命な 2 つだけ：
--   prompt_image : 画像文字の切り抜き（base64）。入力が済む・時間切れで消す
--   answer       : 松野さんが入れた画像文字／ログインのコード。Mac が読んだらすぐ消す・時間切れでも消す
-- 書く・読む: Mac（scripts/jarvis_relogin_requests.py）と、ダッシュボードのサーバー側（/api/g/relogin/…・署名つきリンク）。
-- どちらも service_role だけ。anon / authenticated には何も付けない。

create table if not exists public.relogin_requests (
  id text primary key check (id ~ '^rl-[0-9a-f]{16}$'),
  site text not null,                       -- 設定の id（口座番号ではない）
  label text,                               -- 画面に出す名前
  kind text not null check (kind in ('captcha', 'otp', 'app_otp', 'missing_info', 'locked', 'unknown_screen', 'password_wrong', 'decision')),
  state text not null default 'waiting' check (state in (
    'waiting', 'start_requested', 'running', 'awaiting_input', 'input_received',
    'done', 'failed', 'later', 'manual', 'expired', 'cancelled'
  )),
  created_at timestamptz not null default now(),
  expires_at timestamptz not null,
  notified_at timestamptz,
  prompt_image text,
  prompt_hint text,
  answer text,
  answer_at timestamptz,
  result text,                              -- passed / retry / failed / timeout / limit
  updated_at timestamptz not null default now()
);

create index if not exists relogin_requests_open_idx on public.relogin_requests (state, created_at);
create index if not exists relogin_requests_site_idx on public.relogin_requests (site, created_at desc);

alter table public.relogin_requests enable row level security;
revoke all on table public.relogin_requests from anon, authenticated;
grant select, insert, update, delete on table public.relogin_requests to service_role;

comment on table public.relogin_requests is
  'Relogin help requests (site, kind, state). Holds only short-lived prompt_image/answer; Mac clears them after reading. No passwords.';
