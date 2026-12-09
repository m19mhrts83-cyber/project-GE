-- Watch 用の番号の文＋iPhone 用のボタンを 1 通にした判断 DM の「押された選択」（2026-12-09）
-- jarvis-dashboard PJ
--
-- 1行 = 1 つの問い（ask_id）への答え 1 つ。最初に押されたボタンだけが残る（二度押し・別のボタンは受けない）。
-- 問いの題・松野さんの ID・秘密は入れない。入れるのは ボット番号・アイテム番号・選択の番号と短い言葉だけ。
-- 書く: ダッシュボードのサーバー側（/api/g/wa/{ask_id}・署名つきリンク・7日）。
-- 読む・届けた印: Mac（scripts/watch_ask_inbox.py。ボットの定時の precheck と、ボットの回）。
-- どちらも service_role だけ。anon / authenticated には何も付けない。

create table if not exists public.watch_ask_picks (
  ask_id text primary key check (ask_id ~ '^wa-[0-9a-f]{16}$'),
  bot text not null check (bot ~ '^[0-9A-Za-z_-]{1,20}$'),      -- ボット番号（例 001）
  item text not null check (item ~ '^[0-9A-Za-z_-]{1,20}$'),    -- アイテム番号、試しは test
  choice smallint not null check (choice between 1 and 4),
  choice_label text not null check (char_length(choice_label) between 1 and 40),
  picked_at timestamptz not null default now(),
  delivered_at timestamptz,                                     -- ボットがアイテムにコメントした時
  delivered_note text
);

create index if not exists watch_ask_picks_pending_idx on public.watch_ask_picks (bot, picked_at) where delivered_at is null;

alter table public.watch_ask_picks enable row level security;
revoke all on table public.watch_ask_picks from anon, authenticated;
grant select, insert, update on table public.watch_ask_picks to service_role;

comment on table public.watch_ask_picks is
  'Button picks from Watch/iPhone decision DMs (bot, item number, choice). First pick per ask wins. No titles, no Slack IDs.';
