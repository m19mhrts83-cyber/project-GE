-- 業者開拓（S2 re）・管理会社開拓（S9 mgmt）台帳の Supabase 正本化・段階2
-- jarvis-dashboard (idkdqneutpvkhxhpjtgc)
--
-- 足すだけ（既存行・既存列は消さない・変えない）:
--   1) kurashift_re_vendors に YAML にしかなかった列（list_no / list_region / priority* ）
--   2) 両表に ledger_extra(jsonb)：列に無い YAML のキー（nurture_* 等）を落とさず持つ
--   3) 台帳の settings（日次枠・対象地域など）を持つ kurashift_vendor_list_settings
-- 読み書きは service_role（Mac・GHA のスクリプト）。ダッシュボードの閲覧は名簿の人だけ。

alter table public.kurashift_re_vendors
  add column if not exists list_no integer,
  add column if not exists list_region text,
  add column if not exists priority integer,
  add column if not exists priority_reason text,
  add column if not exists priority_until date,
  add column if not exists ledger_extra jsonb not null default '{}'::jsonb;

alter table public.kurashift_re_mgmt_vendors
  add column if not exists ledger_extra jsonb not null default '{}'::jsonb;

create table if not exists public.kurashift_vendor_list_settings (
  list text primary key check (list in ('re', 'mgmt')),
  settings jsonb not null default '{}'::jsonb check (jsonb_typeof(settings) = 'object'),
  updated_at timestamptz not null default now()
);

alter table public.kurashift_vendor_list_settings enable row level security;
revoke all on public.kurashift_vendor_list_settings from public, anon, authenticated;
grant select on public.kurashift_vendor_list_settings to authenticated;
grant select, insert, update on public.kurashift_vendor_list_settings to service_role;

drop policy if exists kurashift_vendor_list_settings_member_read on public.kurashift_vendor_list_settings;
create policy kurashift_vendor_list_settings_member_read
  on public.kurashift_vendor_list_settings
  for select to authenticated
  using ((select private.app_is_member()));
