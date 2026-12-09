-- 融資情報DB。中身は DB だけに置く。
create table public.kc_prop_extract_runs (
  run_id text primary key,
  ran_at timestamptz not null default now(),
  target text not null check (target in ('prop','loan')),
  source_type text not null check (source_type in ('forum','video','ref_list')),
  cycle_month date,
  prompt_version text not null,
  model text not null,
  targets integer not null default 0 check (targets >= 0),
  extracted integer not null default 0 check (extracted >= 0),
  skipped integer not null default 0 check (skipped >= 0),
  failed integer not null default 0 check (failed >= 0),
  is_test boolean not null default false,
  check (target <> 'loan' or run_id like 'loan-%')
);

create table public.kc_loan_items (
  loan_item_id bigserial primary key,
  schema_version text not null default 'kc_loan_items/1',
  source_type text not null check (source_type in ('video','forum','ref_list')),
  source_ref text not null,
  item_no smallint not null check (item_no > 0),
  comment_id text,
  knowledge_source_id bigint,
  video_sec integer check (video_sec >= 0),
  evidence_comment_ids text[] not null default '{}',
  case_id bigint,
  info_month date not null check (extract(day from info_month) = 1),
  cycle_month date not null check (extract(day from cycle_month) = 1),
  category text not null,
  lender_type text not null check (lender_type in ('公庫','メガ','地銀','第二地銀','信金','信組','ネット銀行','ノンバンク','保証会社','その他')),
  lender_key text,
  lender_branch text,
  guarantor text,
  loan_amount_jpy_min bigint check (loan_amount_jpy_min > 0),
  loan_amount_jpy_max bigint check (loan_amount_jpy_max > 0),
  rate_pct_min numeric(6,3) check (rate_pct_min > 0),
  rate_pct_max numeric(6,3) check (rate_pct_max > 0),
  term_months_min integer check (term_months_min > 0),
  term_months_max integer check (term_months_max > 0),
  ltv_pct_min numeric(6,2) check (ltv_pct_min > 0),
  ltv_pct_max numeric(6,2) check (ltv_pct_max > 0),
  down_jpy bigint check (down_jpy > 0),
  loan_purpose text not null check (loan_purpose in ('property','reform','operating','co_collateral','fees','refinance','other')),
  info_kind text not null check (info_kind in ('case','policy','rate_change','hearing')),
  pref_code char(2),
  muni_code char(5),
  addr_precision text check (addr_precision in ('pref','city')),
  property_type text,
  structure text,
  note text,
  field_sources jsonb not null default '{}'::jsonb,
  unknown_reasons jsonb not null default '{}'::jsonb,
  content_hash text not null,
  extract_run_id text not null references public.kc_prop_extract_runs(run_id),
  extracted_at timestamptz not null default now(),
  superseded_by bigint references public.kc_loan_items(loan_item_id),
  review_status text not null default 'unreviewed' check (review_status in ('unreviewed','ok','excluded')),
  is_test boolean not null default false,
  unique (content_hash),
  unique (source_type, source_ref, item_no, extract_run_id),
  check (loan_amount_jpy_min is null or loan_amount_jpy_max is null or loan_amount_jpy_min <= loan_amount_jpy_max),
  check (rate_pct_min is null or rate_pct_max is null or rate_pct_min <= rate_pct_max),
  check (term_months_min is null or term_months_max is null or term_months_min <= term_months_max)
);
create index kc_loan_items_cycle_src on public.kc_loan_items (cycle_month, source_type);
create index kc_loan_items_type_month on public.kc_loan_items (lender_type, info_month desc);
create index kc_loan_items_key_month on public.kc_loan_items (lender_key, info_month desc);
create index kc_loan_items_muni on public.kc_loan_items (muni_code);
create index kc_loan_items_comment on public.kc_loan_items (comment_id);

-- 突き合わせの結果（件数だけ。個人に戻せない形）
create table public.kc_loan_compare_runs (
  compare_id bigserial primary key,
  compared_at timestamptz not null default now(),
  cycle_month date not null,
  extract_run_id text not null references public.kc_prop_extract_runs(run_id),
  rules_version text not null,
  ref_rows integer not null check (ref_rows >= 0),
  matched integer not null check (matched >= 0),
  value_missing integer not null check (value_missing >= 0),
  missed integer not null check (missed >= 0),
  wrong integer not null check (wrong >= 0),
  extra integer not null check (extra >= 0),
  note text
);

alter table public.kc_prop_extract_runs enable row level security;
alter table public.kc_loan_items enable row level security;
alter table public.kc_loan_compare_runs enable row level security;
revoke all on public.kc_prop_extract_runs, public.kc_loan_items, public.kc_loan_compare_runs from public, anon, authenticated;
revoke all on public.kc_prop_extract_runs, public.kc_loan_items, public.kc_loan_compare_runs from service_role;
grant select on public.kc_prop_extract_runs, public.kc_loan_items, public.kc_loan_compare_runs to service_role;
revoke all on sequence public.kc_loan_items_loan_item_id_seq, public.kc_loan_compare_runs_compare_id_seq from public, anon, authenticated;

-- 書き込みは関数だけ（service_role に実行を渡す）。delete は無い。
create or replace function public.kc_loan_add_run(p jsonb) returns text
language plpgsql security definer set search_path = public as $$
begin
  insert into kc_prop_extract_runs(run_id, target, source_type, cycle_month, prompt_version, model, targets, extracted, skipped, failed, is_test)
  values (p->>'run_id', coalesce(p->>'target','loan'), p->>'source_type', (p->>'cycle_month')::date, p->>'prompt_version', p->>'model',
          coalesce((p->>'targets')::int,0), coalesce((p->>'extracted')::int,0), coalesce((p->>'skipped')::int,0), coalesce((p->>'failed')::int,0),
          coalesce((p->>'is_test')::boolean,false));
  return p->>'run_id';
end $$;

create or replace function public.kc_loan_add_items(rows jsonb) returns integer
language plpgsql security definer set search_path = public as $$
declare n integer;
begin
  insert into kc_loan_items (schema_version, source_type, source_ref, item_no, comment_id, knowledge_source_id, video_sec, evidence_comment_ids,
    case_id, info_month, cycle_month, category, lender_type, lender_key, lender_branch, guarantor,
    loan_amount_jpy_min, loan_amount_jpy_max, rate_pct_min, rate_pct_max, term_months_min, term_months_max, ltv_pct_min, ltv_pct_max, down_jpy,
    loan_purpose, info_kind, pref_code, muni_code, addr_precision, property_type, structure, note, field_sources, unknown_reasons,
    content_hash, extract_run_id, is_test)
  select coalesce(r->>'schema_version','kc_loan_items/1'), r->>'source_type', r->>'source_ref', (r->>'item_no')::smallint, r->>'comment_id',
    (r->>'knowledge_source_id')::bigint, (r->>'video_sec')::int,
    coalesce(array(select jsonb_array_elements_text(r->'evidence_comment_ids')), '{}'),
    (r->>'case_id')::bigint, (r->>'info_month')::date, (r->>'cycle_month')::date, r->>'category', r->>'lender_type', r->>'lender_key', r->>'lender_branch', r->>'guarantor',
    (r->>'loan_amount_jpy_min')::bigint, (r->>'loan_amount_jpy_max')::bigint, (r->>'rate_pct_min')::numeric, (r->>'rate_pct_max')::numeric,
    (r->>'term_months_min')::int, (r->>'term_months_max')::int, (r->>'ltv_pct_min')::numeric, (r->>'ltv_pct_max')::numeric, (r->>'down_jpy')::bigint,
    r->>'loan_purpose', r->>'info_kind', r->>'pref_code', r->>'muni_code', r->>'addr_precision', r->>'property_type', r->>'structure', r->>'note',
    coalesce(r->'field_sources','{}'::jsonb), coalesce(r->'unknown_reasons','{}'::jsonb), r->>'content_hash', r->>'extract_run_id', coalesce((r->>'is_test')::boolean,false)
  from jsonb_array_elements(rows) r
  on conflict (content_hash) do nothing;
  get diagnostics n = row_count;
  return n;
end $$;

create or replace function public.kc_loan_supersede(old_id bigint, new_id bigint) returns void
language sql security definer set search_path = public as $$
  update kc_loan_items set superseded_by = new_id where loan_item_id = old_id and superseded_by is null;
$$;

create or replace function public.kc_loan_add_compare(p jsonb) returns bigint
language sql security definer set search_path = public as $$
  insert into kc_loan_compare_runs(cycle_month, extract_run_id, rules_version, ref_rows, matched, value_missing, missed, wrong, extra, note)
  values ((p->>'cycle_month')::date, p->>'extract_run_id', p->>'rules_version', (p->>'ref_rows')::int, (p->>'matched')::int,
          (p->>'value_missing')::int, (p->>'missed')::int, (p->>'wrong')::int, (p->>'extra')::int, p->>'note')
  returning compare_id;
$$;

revoke all on function public.kc_loan_add_run(jsonb), public.kc_loan_add_items(jsonb), public.kc_loan_supersede(bigint,bigint), public.kc_loan_add_compare(jsonb) from public, anon, authenticated;
grant execute on function public.kc_loan_add_run(jsonb), public.kc_loan_add_items(jsonb), public.kc_loan_supersede(bigint,bigint), public.kc_loan_add_compare(jsonb) to service_role;

comment on table public.kc_loan_items is '融資情報DB。source_type=ref_list は手本の月次の表。情報の日付は月まで（info_month）で info_date は持たない。';

