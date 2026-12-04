-- 融資の打診・調整の記録（KURASHIFT /realestate/deals）
-- jarvis-dashboard (idkdqneutpvkhxhpjtgc)
--
-- 打診ごとに1行。銀行の一般情報（kurashift_lender_intel）とは分けて、案件ごとのやり取りを持つ。
-- 記録と表示だけで、銀行・仲介へは何も送らない。メール本文は入れず、場所（source_ref）だけ持つ。
-- ask_* はこちらの希望、offered_* は相手から提示された条件。
-- 足すだけ（既存の表は変えない）。何度当てても同じ結果になる。

create table if not exists public.kurashift_re_loan_consults (
  id uuid primary key default gen_random_uuid(),
  deal_id uuid references public.kurashift_re_deals(id) on delete set null,
  loan_id text,                              -- 借換えの時の kurashift_loan_tracker_loans.id
  scheme text not null default 'other'
    check (scheme in ('kodate_repair', 'ap_purchase', 'refinance', 'other')),
  purpose text not null default '購入'
    check (purpose in ('購入', '修繕', '諸費用', '借換え')),
  lender_id text references public.kurashift_lenders(id) on delete set null,
  lender_branch text,
  consulted_on date,
  channel text check (channel in ('面談', '電話', 'メール', '紹介者経由')),
  via_person text,
  ask_amount_jpy numeric check (ask_amount_jpy >= 0),
  ask_term_months integer check (ask_term_months >= 0),
  ask_rate_pct numeric check (ask_rate_pct >= 0),
  ask_notes text,
  status text not null default '打診中'
    check (status in ('打診中', '条件提示', '承認', '否決', '保留', '取下げ')),
  response_on date,
  offered_amount_jpy numeric check (offered_amount_jpy >= 0),
  offered_term_months integer check (offered_term_months >= 0),
  offered_rate_pct numeric check (offered_rate_pct >= 0),
  offered_terms_json jsonb not null default '{}'::jsonb
    check (jsonb_typeof(offered_terms_json) = 'object'),
  reason text,                               -- 否決・減額の理由（相手の言葉のまま）
  next_action text,
  next_action_due date,
  decision_id text,                          -- 判断ログへのつなぎ
  source_ref text,
  created_by text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists kurashift_re_loan_consults_deal_idx
  on public.kurashift_re_loan_consults (deal_id, consulted_on desc);

alter table public.kurashift_re_loan_consults enable row level security;
revoke all on public.kurashift_re_loan_consults from public, anon;

drop policy if exists kurashift_re_loan_consults_members on public.kurashift_re_loan_consults;
create policy kurashift_re_loan_consults_members on public.kurashift_re_loan_consults
  for all to authenticated
  using ((select private.app_is_member()))
  with check ((select private.app_is_member()));

grant select, insert, update, delete on public.kurashift_re_loan_consults
  to authenticated, service_role;
