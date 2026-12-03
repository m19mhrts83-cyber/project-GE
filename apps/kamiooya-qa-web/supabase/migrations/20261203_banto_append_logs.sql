-- 番頭さん（Muse の VM のボット）専用の「追加だけ」の書き込み口（アイテム212）
-- kamiooya-qa-tokyo (sufbsyddqgekvcgadhpv)
-- 2026-12-03 松野さん了承（「作ってよい」）・3者協議 R1
--
-- 表（3つ・既存の表には触らない）:
--   public.banto_decision_logs       判断ログ（番頭さんの記録）
--   public.banto_patrol_logs         巡回記録
--   public.banto_news_interest_logs  ニュースの興味ログ（番頭さんの観察。#news の 👍/👎 と要約は
--                                    jarvis-dashboard の news_interest_events / news_interest_summaries が正本で、ここへ写さない）
--
-- 書き込み口の方針（jarvis-dashboard の kurashift_vendor_marks / news_interest_summaries と同じ型）:
--   - 番頭さんは anon（publishable key）＋ 専用トークン（ヘッダ x-banto-token）で HTTP（PostgREST）から叩く。
--   - anon に許すのは 3表への INSERT（列を限定）と SELECT だけ。UPDATE / DELETE の権限は付けない。
--   - トークンは平文を DB に置かず sha256 だけを banto_private.write_tokens に保存。
--     平文は 1Password エージェント保管庫（項目 BANTO_SUPABASE_WRITE_TOKEN）。差し替えは revoked_at を入れて新しい行を足す。
--   - publishable key だけでは書けない・読めない（トークン不一致は RLS で拒否 / 0行）。
--   - authenticated（Q&A アプリの利用者）には何も付けない。
--   - 直す・消すは確認後に大佐が service_role で行う。service_role の鍵は番頭さんに渡さない。
--   - id / created_at / created_by は番頭さんから指定できない（既定値のみ・created_by='banto'）。
--
-- 列は共通の形で作る。番頭さんの正式な項目（12/4 予定）は後で列を足す（add column ... ＋ anon の insert 列 grant を足す）。

create schema if not exists banto_private;
revoke all on schema banto_private from public;
grant usage on schema banto_private to anon, service_role;

create table if not exists banto_private.write_tokens (
  id uuid primary key default gen_random_uuid(),
  label text not null,
  token_sha256 text not null unique check (token_sha256 ~ '^[0-9a-f]{64}$'),
  created_at timestamptz not null default now(),
  revoked_at timestamptz
);
alter table banto_private.write_tokens enable row level security;
revoke all on banto_private.write_tokens from public, anon, authenticated;
grant select, insert, update on banto_private.write_tokens to service_role;

-- ヘッダ x-banto-token の sha256 が有効な登録と一致するか（平文はどこにも残さない）
create or replace function banto_private.write_token_ok()
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select exists (
    select 1
    from banto_private.write_tokens t
    where t.revoked_at is null
      and t.token_sha256 = encode(
        pg_catalog.sha256(
          pg_catalog.convert_to(
            coalesce(
              (nullif(pg_catalog.current_setting('request.headers', true), '')::json ->> 'x-banto-token'),
              ''
            ),
            'UTF8'
          )
        ),
        'hex'
      )
  );
$$;
revoke all on function banto_private.write_token_ok() from public;
grant execute on function banto_private.write_token_ok() to anon, service_role;

do $$
declare
  t text;
begin
  foreach t in array array['banto_decision_logs', 'banto_patrol_logs', 'banto_news_interest_logs']
  loop
    execute format($f$
      create table if not exists public.%1$I (
        id uuid primary key default gen_random_uuid(),
        created_at timestamptz not null default now(),
        created_by text not null default 'banto' check (length(created_by) between 1 and 40),
        kind text not null check (length(kind) between 1 and 60),
        title text check (title is null or length(title) <= 500),
        body text check (body is null or length(body) <= 20000),
        payload jsonb not null default '{}'::jsonb
          check (jsonb_typeof(payload) = 'object' and pg_column_size(payload) <= 65536),
        source_url text check (source_url is null or length(source_url) <= 2000)
      )$f$, t);

    execute format('create index if not exists %I on public.%I (created_at desc)', t || '_created_idx', t);
    execute format('create index if not exists %I on public.%I (kind, created_at desc)', t || '_kind_idx', t);

    execute format('alter table public.%I enable row level security', t);
    execute format('revoke all on public.%I from public, anon, authenticated', t);
    execute format('grant insert (kind, title, body, payload, source_url) on public.%I to anon', t);
    execute format('grant select on public.%I to anon', t);
    execute format('grant select, insert, update, delete on public.%I to service_role', t);

    execute format('drop policy if exists %I on public.%I', t || '_banto_insert', t);
    execute format($f$
      create policy %I on public.%I
        for insert to anon
        with check (banto_private.write_token_ok() and created_by = 'banto')$f$,
      t || '_banto_insert', t);

    execute format('drop policy if exists %I on public.%I', t || '_banto_read', t);
    execute format($f$
      create policy %I on public.%I
        for select to anon
        using (banto_private.write_token_ok())$f$,
      t || '_banto_read', t);
  end loop;
end
$$;

comment on table public.banto_decision_logs is '番頭さんの判断ログ（追加だけ・アイテム212）';
comment on table public.banto_patrol_logs is '番頭さんの巡回記録（追加だけ・アイテム212）';
comment on table public.banto_news_interest_logs is '番頭さんのニュース興味の観察（追加だけ・アイテム212）。👍/👎と要約は jarvis-dashboard が正本';
