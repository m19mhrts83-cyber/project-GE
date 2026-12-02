-- 業者開拓（S2 地場業者）・管理会社開拓（S9）の「印の記録」表（段階1）
-- jarvis-dashboard (idkdqneutpvkhxhpjtgc)
--
-- 番頭さん・ホーク・Orca 等が `--mark ID --status ... --note ...` 相当を 1 行ずつ
-- INSERT し、Mac の反映プログラム（scripts/jarvis_kurashift_vendor_marks_apply.py、
-- AI を呼ばない）が業者表（kurashift_re_vendors / kurashift_re_mgmt_vendors）と
-- 移行期間中の YAML 台帳へ当てて applied_at を入れる。
--
-- 書き込み鍵の方針:
--   - 書き手は anon（publishable key）＋ 専用トークン（ヘッダ x-marks-token）。
--   - anon は INSERT だけ・列も限定（applied_at / apply_error は書けない）。SELECT/UPDATE/DELETE なし。
--   - トークンは平文を DB に置かず sha256 だけを kurashift_private.vendor_marks_tokens に保存。
--     平文は .env.jarvis_private（KURASHIFT_VENDOR_MARKS_TOKEN）。差し替えは revoked_at を入れて新しい行を足す。
--   - publishable key だけでは INSERT できない（トークン不一致は RLS で拒否）。
--   - ダッシュボードからの閲覧は名簿の人だけ（private.app_is_member()・20261129 の方針）。
--   - 反映プログラムは service_role（RLS バイパス）で読む・applied_at を入れる。

create schema if not exists kurashift_private;
revoke all on schema kurashift_private from public;
grant usage on schema kurashift_private to anon, authenticated, service_role;

create table if not exists kurashift_private.vendor_marks_tokens (
  id uuid primary key default gen_random_uuid(),
  label text not null,
  token_sha256 text not null unique check (token_sha256 ~ '^[0-9a-f]{64}$'),
  created_at timestamptz not null default now(),
  revoked_at timestamptz
);
alter table kurashift_private.vendor_marks_tokens enable row level security;
revoke all on kurashift_private.vendor_marks_tokens from public, anon, authenticated;
grant select, insert, update on kurashift_private.vendor_marks_tokens to service_role;

-- ヘッダ x-marks-token の sha256 が有効な登録と一致するか（平文はどこにも残さない）
create or replace function kurashift_private.vendor_marks_token_ok()
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select exists (
    select 1
    from kurashift_private.vendor_marks_tokens t
    where t.revoked_at is null
      and t.token_sha256 = encode(
        pg_catalog.sha256(
          pg_catalog.convert_to(
            coalesce(
              (nullif(pg_catalog.current_setting('request.headers', true), '')::json ->> 'x-marks-token'),
              ''
            ),
            'UTF8'
          )
        ),
        'hex'
      )
  );
$$;
revoke all on function kurashift_private.vendor_marks_token_ok() from public;
grant execute on function kurashift_private.vendor_marks_token_ok() to anon, authenticated, service_role;

create table if not exists public.kurashift_vendor_marks (
  id uuid primary key default gen_random_uuid(),
  list text not null check (list in ('re', 'mgmt')),
  vendor_id text not null check (length(vendor_id) between 1 and 120),
  status text not null check (length(status) between 1 and 40),
  note text not null default '' check (length(note) <= 2000),
  extra jsonb not null default '{}'::jsonb
    check (jsonb_typeof(extra) = 'object' and pg_column_size(extra) <= 4000),
  marked_at timestamptz not null default now(),
  source text not null default 'manual'
    check (source in ('banto', 'hawk', 'orca', 'manual')),
  applied_at timestamptz,
  apply_result text check (apply_result is null or apply_result in ('applied', 'unchanged')),
  apply_error text,
  created_at timestamptz not null default now()
);
-- status の種類の検証は反映プログラム（--mark と同じ規則）で行い、不正は apply_error に残す。
-- ここで弾くと番頭さんの書き損じが記録ごと消えて理由が追えないため。

create index if not exists kurashift_vendor_marks_pending_idx
  on public.kurashift_vendor_marks (marked_at)
  where applied_at is null and apply_error is null;
create index if not exists kurashift_vendor_marks_vendor_idx
  on public.kurashift_vendor_marks (list, vendor_id, marked_at desc);

alter table public.kurashift_vendor_marks enable row level security;

revoke all on public.kurashift_vendor_marks from public, anon, authenticated;
grant insert (list, vendor_id, status, note, extra, marked_at, source)
  on public.kurashift_vendor_marks to anon;
grant select on public.kurashift_vendor_marks to authenticated;
grant select, insert, update on public.kurashift_vendor_marks to service_role;

drop policy if exists kurashift_vendor_marks_anon_insert on public.kurashift_vendor_marks;
create policy kurashift_vendor_marks_anon_insert
  on public.kurashift_vendor_marks
  for insert to anon
  with check (
    kurashift_private.vendor_marks_token_ok()
    and applied_at is null
    and apply_error is null
    and apply_result is null
    and marked_at > now() - interval '30 days'
    and marked_at < now() + interval '1 hour'
  );

drop policy if exists kurashift_vendor_marks_auth_read on public.kurashift_vendor_marks;
create policy kurashift_vendor_marks_auth_read
  on public.kurashift_vendor_marks
  for select to authenticated
  using ((select private.app_is_member()));
