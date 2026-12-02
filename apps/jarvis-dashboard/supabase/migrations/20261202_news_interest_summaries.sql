-- ニュース興味要約（#news の 👍/👎 から作る・番頭さんが次回の選定で読む）
-- jarvis-dashboard (idkdqneutpvkhxhpjtgc)
-- 2026-12-02
--
-- 書き手: Mac の scripts/jarvis_news_feedback_sync.py（AI を呼ばない・service_role）。
-- 読み手: 番頭さん（Muse）。publishable key ＋ 専用トークン（ヘッダ x-news-token）で SELECT だけ。
--   - トークンは平文を DB に置かず sha256 だけを news_private.read_tokens に保存。
--     平文は .env.jarvis_private（NEWS_INTEREST_READ_TOKEN）と Muse の私有設定。差し替えは revoked_at。
--   - publishable key だけでは読めない（トークン不一致は RLS で 0 行）。
--   - 書く・直す・消すは service_role だけ。要約は追記のみ（最新行を読む）。
--   - ダッシュボードからの閲覧は名簿の人だけ（private.app_is_member()）。

create schema if not exists news_private;
revoke all on schema news_private from public;
grant usage on schema news_private to anon, authenticated, service_role;

create table if not exists news_private.read_tokens (
  id uuid primary key default gen_random_uuid(),
  label text not null,
  token_sha256 text not null unique check (token_sha256 ~ '^[0-9a-f]{64}$'),
  created_at timestamptz not null default now(),
  revoked_at timestamptz
);
alter table news_private.read_tokens enable row level security;
revoke all on news_private.read_tokens from public, anon, authenticated;
grant select, insert, update on news_private.read_tokens to service_role;

create or replace function news_private.read_token_ok()
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select exists (
    select 1
    from news_private.read_tokens t
    where t.revoked_at is null
      and t.token_sha256 = encode(
        pg_catalog.sha256(
          pg_catalog.convert_to(
            coalesce(
              (nullif(pg_catalog.current_setting('request.headers', true), '')::json ->> 'x-news-token'),
              ''
            ),
            'UTF8'
          )
        ),
        'hex'
      )
  );
$$;
revoke all on function news_private.read_token_ok() from public;
grant execute on function news_private.read_token_ok() to anon, authenticated, service_role;

create table if not exists public.news_interest_summaries (
  id bigserial primary key,
  run_id text not null unique,
  created_at timestamptz not null default now(),
  window_days integer not null default 30,
  owner_user text not null,
  summary_md text not null check (length(summary_md) <= 8000),
  stats jsonb not null default '{}'::jsonb
);

create index if not exists news_interest_summaries_created_idx
  on public.news_interest_summaries (created_at desc);

alter table public.news_interest_summaries enable row level security;
revoke all on public.news_interest_summaries from public, anon, authenticated;
grant select on public.news_interest_summaries to anon, authenticated;
grant select, insert on public.news_interest_summaries to service_role;
grant usage, select on sequence public.news_interest_summaries_id_seq to service_role;

drop policy if exists news_interest_summaries_token_read on public.news_interest_summaries;
create policy news_interest_summaries_token_read
  on public.news_interest_summaries
  for select to anon
  using (news_private.read_token_ok());

drop policy if exists news_interest_summaries_member_read on public.news_interest_summaries;
create policy news_interest_summaries_member_read
  on public.news_interest_summaries
  for select to authenticated
  using ((select private.app_is_member()));

-- #news（2026-12-02〜 親＝要約・スレ返信＝項目詳細）の項目を入れる時の既定 channel は呼び出し側で渡す。
-- 既存の news_posts / news_interest_events は変更しない。
