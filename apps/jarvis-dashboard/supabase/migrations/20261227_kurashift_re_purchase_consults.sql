-- 運営への購入相談フォーム33欄を物件ごとに持つ（アイテム652 段階5）。2026-12-27 本番に適用済み。
-- 足すだけ（既存の表・列は触らない）。戻すときは末尾の DOWN を流す。
-- RLS は既存の kurashift_re_* と同じ: authenticated で private.app_is_member() の人だけ。履歴は読むだけで、書くのはトリガーだけ。
-- 値（欄の中身）はここに書かない。初期データは非公開の手順で draft として入れる（送ったかの確かめは人が行い、推測で submitted にしない）。

begin;

create table if not exists public.kurashift_re_purchase_consults (
  id uuid primary key default gen_random_uuid(),
  deal_id uuid not null unique references public.kurashift_re_deals(id) on delete restrict,
  form_kind text not null default 'westudy_purchase_consult_v1',   -- フォームの版（欄の並びが変わったら上げる）
  fields jsonb not null default '{}'::jsonb
    check (jsonb_typeof(fields) = 'object'),                       -- {"1": {"label": "...", "value": "..."}, ... "33": {...}}
  version integer not null default 1 check (version >= 1),
  status text not null default 'draft' check (status in ('draft', 'submitted')),
  submitted_at timestamptz,
  submitted_snapshot jsonb,                                        -- 送った時の fields の写し（一度入れたら変えない）
  submitted_evidence jsonb,                                        -- 受付メールの id など（○の根拠）
  source_ref text,                                                 -- 取り込み元（下書きファイル名など）
  updated_by text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint purchase_consults_submitted_pair
    check ((status = 'submitted') = (submitted_at is not null and submitted_snapshot is not null))
);

create table if not exists public.kurashift_re_purchase_consult_history (
  id bigint generated always as identity primary key,
  consult_id uuid not null references public.kurashift_re_purchase_consults(id) on delete restrict,
  deal_id uuid not null,
  version integer not null,
  fields jsonb not null,
  status text not null,
  submitted_at timestamptz,
  changed_by text,
  changed_at timestamptz not null default now(),
  unique (consult_id, version)
);
create index if not exists kurashift_re_purchase_consult_history_deal_idx
  on public.kurashift_re_purchase_consult_history (deal_id, version desc);

-- 中身が変わる時だけ、変わる前の版を履歴へ写し、版を1つ上げる。送った時の写しは変えさせない。
create or replace function private.kurashift_re_purchase_consults_versioning()
returns trigger language plpgsql security definer set search_path = '' as $$
begin
  if old.submitted_snapshot is not null and new.submitted_snapshot is distinct from old.submitted_snapshot then
    raise exception 'submitted_snapshot は変えられません（送った時の写し）';
  end if;
  if new.deal_id <> old.deal_id then
    raise exception 'deal_id は変えられません（紐づけ直しは新しい行で）';
  end if;
  if new.fields is distinct from old.fields or new.status is distinct from old.status then
    insert into public.kurashift_re_purchase_consult_history
      (consult_id, deal_id, version, fields, status, submitted_at, changed_by)
    values (old.id, old.deal_id, old.version, old.fields, old.status, old.submitted_at, old.updated_by);
    new.version := old.version + 1;
  else
    new.version := old.version;
  end if;
  new.updated_at := now();
  return new;
end $$;

drop trigger if exists kurashift_re_purchase_consults_versioning on public.kurashift_re_purchase_consults;
create trigger kurashift_re_purchase_consults_versioning
  before update on public.kurashift_re_purchase_consults
  for each row execute function private.kurashift_re_purchase_consults_versioning();

alter table public.kurashift_re_purchase_consults enable row level security;
alter table public.kurashift_re_purchase_consult_history enable row level security;

create policy kurashift_re_purchase_consults_members on public.kurashift_re_purchase_consults
  for all to authenticated
  using ((select private.app_is_member())) with check ((select private.app_is_member()));

create policy kurashift_re_purchase_consult_history_read on public.kurashift_re_purchase_consult_history
  for select to authenticated using ((select private.app_is_member()));
-- 履歴へ書くのはトリガーだけ（security definer）。画面からの insert/update/delete の口は作らない。

-- 権限: anon からは両方とも外す。履歴は authenticated からも書く口を外す（書くのはトリガーだけ）。
revoke all on public.kurashift_re_purchase_consults from anon;
revoke all on public.kurashift_re_purchase_consult_history from anon;
revoke insert, update, delete, truncate on public.kurashift_re_purchase_consult_history from authenticated;

commit;

-- DOWN（戻す）
-- begin;
-- drop trigger if exists kurashift_re_purchase_consults_versioning on public.kurashift_re_purchase_consults;
-- drop function if exists private.kurashift_re_purchase_consults_versioning();
-- drop table if exists public.kurashift_re_purchase_consult_history;
-- drop table if exists public.kurashift_re_purchase_consults;
-- commit;
