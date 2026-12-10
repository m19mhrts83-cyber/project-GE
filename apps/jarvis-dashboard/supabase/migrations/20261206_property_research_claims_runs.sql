-- 物件調査3者（ホーク・番頭さん・117）の共通の表・第1段（2026-12-06・設計案 PR #906 の段1）
-- jarvis-dashboard PJ（Jarvis 側。kamiooya-qa-tokyo ではない）
-- 設計: docs/AIエージェントチーム/100_連絡・物件動向把握室/117_物件調査代行係/共通担当権と回の記録_設計案_20261206.md
--
-- property_research_claims … 今日の担当権（同じ日・同じ slot に held は1行だけ）
-- property_research_runs   … 回の記録（1回1行）
-- 物件名・所在・URL・金額は入れない（件数と成否・deals の行 ID だけ）。
--
-- 書き込みは「追加だけの関数（RPC・security definer）」経由のみ。
--   claim_take / claim_release / run_insert
-- 表そのものには、誰にも insert/update/delete を渡さない（service_role にも select だけ）。
-- 足すだけ（既存の表は変えない）。何度当てても同じ結果になる。試しの行は is_test=true。
-- 呼べるのは今は service_role だけ。ホーク・番頭さんの専用の口（鍵は 1Password）は段4〜5で別に決める。

-- ---------------------------------------------------------------- claims
create table if not exists public.property_research_claims (
  id bigserial primary key,
  claim_date date not null,                     -- その日（JST の日付）
  slot text not null default 'main',
  planned_owner text check (planned_owner in ('hawk', 'banto', 'orca', 'matsuno')),
  holder text not null check (holder in ('hawk', 'banto', 'orca', 'matsuno')),
  status text not null default 'held'
    check (status in ('held', 'released', 'expired', 'taken_over')),
  run_id text,
  claimed_at timestamptz not null default now(),
  expires_at timestamptz not null,
  released_at timestamptz,
  claim_reason text not null default 'planned'
    check (claim_reason in ('planned', 'proxy', 'takeover', 'manual')),
  prev_claim_id bigint references public.property_research_claims (id),
  source text,                                  -- 書いた者・経路（mac_117 / hawk_direct / captain_proxy など）
  is_test boolean not null default false,
  created_at timestamptz not null default now(),
  check (expires_at > claimed_at)
);

-- 同じ日・同じ slot で held は1行だけ（2者が同時に来ても片方は負ける）
create unique index if not exists property_research_claims_one_held
  on public.property_research_claims (claim_date, slot) where status = 'held';
create index if not exists property_research_claims_date_idx
  on public.property_research_claims (claim_date desc, claimed_at desc);

-- ---------------------------------------------------------------- runs
create table if not exists public.property_research_runs (
  id bigserial primary key,
  run_id text not null unique,
  run_date date not null,
  agent text not null check (agent in ('hawk', 'banto', 'orca', 'matsuno')),
  claim_id bigint references public.property_research_claims (id),
  planned_owner text check (planned_owner in ('hawk', 'banto', 'orca', 'matsuno')),
  holder text check (holder in ('hawk', 'banto', 'orca', 'matsuno')),
  is_proxy boolean not null default false,
  trigger text check (trigger in ('manual', 'schedule', 'stop_notice')),
  targets integer not null default 0 check (targets >= 0),
  passed integer not null default 0 check (passed >= 0),
  held integer not null default 0 check (held >= 0),
  imported integer not null default 0 check (imported >= 0),
  inserted integer not null default 0 check (inserted >= 0),
  updated integer not null default 0 check (updated >= 0),
  import_failed integer not null default 0 check (import_failed >= 0),
  b_lane integer not null default 0 check (b_lane >= 0),
  result text not null check (result in ('success', 'partial', 'failed')),
  final_status text,
  mode text not null default 'apply' check (mode in ('trial', 'dry-run', 'apply')),
  reason text,
  deals_ref jsonb not null default '[]'::jsonb check (jsonb_typeof(deals_ref) = 'array'),  -- 行 ID だけ
  evidence text,                                -- grok_mail / public_web など種類だけ
  ingest_state text not null default 'reported'
    check (ingest_state in ('reported', 'ingested', 'not_found')),  -- 保存と deals 反映の確認は別
  source text,
  is_test boolean not null default false,
  started_at timestamptz,
  finished_at timestamptz,
  payload jsonb not null default '{}'::jsonb check (jsonb_typeof(payload) = 'object'),
  created_at timestamptz not null default now()
);

create index if not exists property_research_runs_date_idx
  on public.property_research_runs (run_date desc, finished_at desc);

-- ---------------------------------------------------------------- 権限（RLS＋表の権限は select だけ）
alter table public.property_research_claims enable row level security;
alter table public.property_research_runs enable row level security;

revoke all on table public.property_research_claims from public, anon, authenticated, service_role;
revoke all on table public.property_research_runs from public, anon, authenticated, service_role;
grant select on table public.property_research_claims to service_role;
grant select on table public.property_research_runs to service_role;
revoke all on sequence public.property_research_claims_id_seq from public, anon, authenticated, service_role;
revoke all on sequence public.property_research_runs_id_seq from public, anon, authenticated, service_role;

-- ---------------------------------------------------------------- RPC: claim_take
create or replace function public.claim_take(
  p_agent text,
  p_claim_date date default ((now() at time zone 'Asia/Tokyo')::date),
  p_slot text default 'main',
  p_planned_owner text default null,
  p_run_id text default null,
  p_ttl_minutes integer default 360,
  p_reason text default 'planned',
  p_source text default null,
  p_is_test boolean default false
) returns jsonb
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  cur public.property_research_claims;
  new_id bigint;
begin
  if p_agent is null or p_agent not in ('hawk', 'banto', 'orca', 'matsuno') then
    return jsonb_build_object('ok', false, 'kind', 'invalid_agent');
  end if;
  if p_reason is null or p_reason not in ('planned', 'proxy', 'takeover', 'manual') then
    return jsonb_build_object('ok', false, 'kind', 'invalid_reason');
  end if;
  if p_ttl_minutes is null or p_ttl_minutes < 1 or p_ttl_minutes > 1440 then
    return jsonb_build_object('ok', false, 'kind', 'invalid_ttl');
  end if;

  -- 同じ日・slot の取り合いを1本ずつにする（部分ユニーク索引が最後の砦）
  perform pg_advisory_xact_lock(hashtext('property_research_claims:' || p_claim_date::text || ':' || p_slot));

  select * into cur from public.property_research_claims
   where claim_date = p_claim_date and slot = p_slot and status = 'held'
   limit 1;

  if found then
    if cur.expires_at > now() then
      return jsonb_build_object('ok', false, 'kind', 'held',
        'holder', cur.holder, 'claim_id', cur.id, 'expires_at', cur.expires_at);
    end if;
    -- 期限切れ。他者が取り直すなら takeover の理由が要る（自分の取り直しは planned のままでよい）
    if cur.holder <> p_agent and p_reason not in ('takeover', 'manual') then
      return jsonb_build_object('ok', false, 'kind', 'needs_takeover_reason',
        'holder', cur.holder, 'claim_id', cur.id, 'expires_at', cur.expires_at);
    end if;
    update public.property_research_claims
       set status = case when cur.holder = p_agent then 'expired' else 'taken_over' end
     where id = cur.id;
  end if;

  insert into public.property_research_claims
    (claim_date, slot, planned_owner, holder, status, run_id, expires_at,
     claim_reason, prev_claim_id, source, is_test)
  values
    (p_claim_date, p_slot, p_planned_owner, p_agent, 'held', p_run_id,
     now() + make_interval(mins => p_ttl_minutes),
     p_reason, cur.id, p_source, coalesce(p_is_test, false))
  returning id into new_id;

  return jsonb_build_object('ok', true, 'claim_id', new_id, 'holder', p_agent,
    'prev_claim_id', cur.id);
exception when unique_violation then
  return jsonb_build_object('ok', false, 'kind', 'held');
end;
$$;

-- ---------------------------------------------------------------- RPC: claim_release
create or replace function public.claim_release(
  p_agent text,
  p_run_id text
) returns jsonb
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  n integer;
begin
  if p_agent is null or p_run_id is null then
    return jsonb_build_object('ok', false, 'kind', 'invalid_args');
  end if;
  -- 自分の（holder=自分・run_id が同じ）held の行だけ返せる。他者の担当権は解けない。
  update public.property_research_claims
     set status = 'released', released_at = now()
   where status = 'held' and holder = p_agent and run_id = p_run_id;
  get diagnostics n = row_count;
  if n = 0 then
    return jsonb_build_object('ok', false, 'kind', 'not_holder');
  end if;
  return jsonb_build_object('ok', true, 'released', n);
end;
$$;

-- ---------------------------------------------------------------- RPC: run_insert
create or replace function public.run_insert(
  p_agent text,
  p_run_id text,
  p_run_date date,
  p_result text,
  p_claim_id bigint default null,
  p_planned_owner text default null,
  p_holder text default null,
  p_is_proxy boolean default false,
  p_trigger text default null,
  p_targets integer default 0,
  p_passed integer default 0,
  p_held integer default 0,
  p_imported integer default 0,
  p_inserted integer default 0,
  p_updated integer default 0,
  p_import_failed integer default 0,
  p_b_lane integer default 0,
  p_final_status text default null,
  p_mode text default 'apply',
  p_reason text default null,
  p_deals_ref jsonb default '[]'::jsonb,
  p_evidence text default null,
  p_ingest_state text default 'reported',
  p_source text default null,
  p_is_test boolean default false,
  p_started_at timestamptz default null,
  p_finished_at timestamptz default null,
  p_payload jsonb default '{}'::jsonb
) returns jsonb
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  new_id bigint;
  c_holder text;
begin
  if p_agent is null or p_agent not in ('hawk', 'banto', 'orca', 'matsuno') then
    return jsonb_build_object('ok', false, 'kind', 'invalid_agent');
  end if;
  if p_claim_id is not null then
    -- 他者の担当権に回をぶら下げない
    select holder into c_holder from public.property_research_claims where id = p_claim_id;
    if c_holder is null or c_holder <> p_agent then
      return jsonb_build_object('ok', false, 'kind', 'claim_mismatch');
    end if;
  end if;

  insert into public.property_research_runs
    (run_id, run_date, agent, claim_id, planned_owner, holder, is_proxy, trigger,
     targets, passed, held, imported, inserted, updated, import_failed, b_lane,
     result, final_status, mode, reason, deals_ref, evidence, ingest_state, source,
     is_test, started_at, finished_at, payload)
  values
    (p_run_id, p_run_date, p_agent, p_claim_id, p_planned_owner, p_holder, coalesce(p_is_proxy, false), p_trigger,
     coalesce(p_targets, 0), coalesce(p_passed, 0), coalesce(p_held, 0), coalesce(p_imported, 0),
     coalesce(p_inserted, 0), coalesce(p_updated, 0), coalesce(p_import_failed, 0), coalesce(p_b_lane, 0),
     p_result, p_final_status, coalesce(p_mode, 'apply'), p_reason, coalesce(p_deals_ref, '[]'::jsonb),
     p_evidence, coalesce(p_ingest_state, 'reported'), p_source,
     coalesce(p_is_test, false), p_started_at, p_finished_at, coalesce(p_payload, '{}'::jsonb))
  on conflict (run_id) do nothing
  returning id into new_id;

  if new_id is null then
    -- 同じ run_id は二重に書かない（直さない。間違いは別の run_id で足す）
    return jsonb_build_object('ok', true, 'inserted', false, 'kind', 'duplicate');
  end if;
  return jsonb_build_object('ok', true, 'inserted', true, 'id', new_id);
exception when check_violation or invalid_text_representation then
  return jsonb_build_object('ok', false, 'kind', 'invalid_value');
end;
$$;

-- 関数は service_role だけが呼べる（anon／authenticated／public は不可）
revoke all on function public.claim_take(text, date, text, text, text, integer, text, text, boolean) from public, anon, authenticated;
revoke all on function public.claim_release(text, text) from public, anon, authenticated;
revoke all on function public.run_insert(text, text, date, text, bigint, text, text, boolean, text, integer, integer, integer, integer, integer, integer, integer, integer, text, text, text, jsonb, text, text, text, boolean, timestamptz, timestamptz, jsonb) from public, anon, authenticated;
grant execute on function public.claim_take(text, date, text, text, text, integer, text, text, boolean) to service_role;
grant execute on function public.claim_release(text, text) to service_role;
grant execute on function public.run_insert(text, text, date, text, bigint, text, text, boolean, text, integer, integer, integer, integer, integer, integer, integer, integer, text, text, text, jsonb, text, text, text, boolean, timestamptz, timestamptz, jsonb) to service_role;

comment on table public.property_research_claims is
  'Today''s property-research claim shared by hawk/banto/orca. One held row per (claim_date, slot). Written only via claim_take/claim_release RPCs.';
comment on table public.property_research_runs is
  'One row per property-research run by hawk/banto/orca. Counts, result and deals row ids only (no names/URLs/prices). Written only via run_insert RPC.';
