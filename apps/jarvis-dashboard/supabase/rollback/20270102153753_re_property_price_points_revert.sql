-- 値下げの履歴 v2 の戻し（案）。書き込みを始める前だけに使う。新しい列に本物の値がある行があれば止まる（その後は取り消しの印で外す）
begin;

do $$
begin
  -- 新しい列に本物の値がある行（値段の点でない行も含む）が1行でもあれば止まる
  if exists (select 1 from public.re_property_observations where not is_test and (point_only or listing_state is not null or price_basis is not null
       or price_changed_on is not null or contract_price_jpy is not null or listing_confirmed or candidate_key is not null or sources <> '[]'::jsonb
       or write_batch is not null or voided_at is not null or void_reason is not null))
    then raise exception 'price_v2 rollback: 新しい列に本物の値がある行がある（元の形には戻さない。取り消しの印で外す）'; end if;
end $$;

delete from public.re_property_observations where is_test and (point_only or supersedes_obs_id in (select obs_id from public.re_property_observations where point_only));   -- 試しの行だけ（追記だけの決まりで、本物は消せない）

drop function public.re_property_price_void_batch(text, text);
drop trigger re_property_observations_supersede_same_kind on public.re_property_observations;
drop function public.re_property_observations_supersede_same_kind();
-- 追記だけの見張りを元の本文に戻す
create or replace function public.re_property_observations_append_only()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  if tg_op = 'UPDATE' then
    raise exception 're_property_observations is append-only (insert a new row with supersedes_obs_id instead)';
  end if;
  if tg_op = 'DELETE' and not old.is_test then
    raise exception 're_property_observations: only is_test rows can be deleted';
  end if;
  return old;
end;
$$;

drop view public.v_re_property_price_points;
drop view public.v_re_prop_latest;
drop view public.v_re_prop_history;
drop index public.re_property_observations_listing_idx;

alter table public.re_property_observations alter column verdict set not null;
alter table public.re_property_observations drop constraint re_property_observations_researcher_check;
alter table public.re_property_observations add constraint re_property_observations_researcher_check
  check (researcher in ('hawk', 'banto', 'orca', 'matsuno', 'jugem'));
alter table public.re_property_observations
  drop constraint re_property_observations_listing_state_check,
  drop constraint re_property_observations_price_basis_check,
  drop constraint re_property_observations_contract_price_check,
  drop constraint re_property_observations_sources_check,
  drop constraint re_property_observations_confirmed_check,
  drop constraint re_property_observations_point_state_check,
  drop constraint re_property_observations_point_price_check,
  drop constraint re_property_observations_mail_check,
  drop constraint re_property_observations_verdict_point_check,
  drop constraint re_property_observations_batch_check,
  drop constraint re_property_observations_void_check;
alter table public.re_property_observations
  drop column point_only, drop column listing_state, drop column price_basis, drop column price_changed_on,
  drop column contract_price_jpy, drop column listing_confirmed, drop column candidate_key, drop column sources,
  drop column write_batch, drop column voided_at, drop column void_reason;

-- 今の view を元の本文のまま作り直す
create or replace view public.v_re_prop_latest
with (security_invoker = true) as
select
  p.property_id, p.nickname, p.address_raw, p.pref_code, p.pref_name, p.muni_code, p.city_name, p.ward_name,
  coalesce(m.parent_code, p.muni_code) as city_code,
  p.town, p.block, p.addr_precision, p.lat, p.lon, p.property_type, p.structure, p.built_ym,
  p.land_m2, p.bldg_m2,
  case
    when ta.scope is not null then ta.scope
    when p.muni_code is null and p.pref_code in (select j.pref_code from public.jp_municipalities j) then 'unknown'
    else 'reference'
  end as scope,
  p.is_test,
  f.first_observed_at,
  f.obs_count,
  o.obs_id, o.observed_at, o.kind, o.researcher, o.report_id, o.portal, o.listing_url,
  o.asking_price_jpy, o.offer_plan_price_jpy, o.land_method,
  o.land_value_jpy_min, o.land_value_jpy_max, o.rent_month_jpy, o.repair_est_jpy, o.repair_kind,
  o.hazard_eval, o.verdict, o.verdict_note, o.verdict_reason,
  round(o.rent_month_jpy * 12 * 100.0 / nullif(o.asking_price_jpy, 0), 2) as gross_yield_asking_pct,
  round(o.rent_month_jpy * 12 * 100.0 / nullif(o.offer_plan_price_jpy, 0), 2) as gross_yield_offer_pct,
  round(o.land_value_jpy_min * 100.0 / nullif(o.asking_price_jpy, 0), 1) as land_ratio_asking_pct_min,
  round(o.land_value_jpy_max * 100.0 / nullif(o.asking_price_jpy, 0), 1) as land_ratio_asking_pct_max,
  round(o.land_value_jpy_min * 100.0 / nullif(o.offer_plan_price_jpy, 0), 1) as land_ratio_offer_pct_min,
  round(o.land_value_jpy_max * 100.0 / nullif(o.offer_plan_price_jpy, 0), 1) as land_ratio_offer_pct_max,
  -- 一覧が下書きの間は true（一覧の外＝参考の行も、一覧が下書きなら下書き）
  coalesce(ta.is_draft, exists (select 1 from public.re_target_areas d where d.is_draft)) as scope_is_draft,
  ta.priority as area_priority,
  coalesce(ta.in_planning_sheet, false) as in_planning_sheet
from public.re_properties p
left join public.jp_municipalities m on m.muni_code = p.muni_code
left join public.re_target_areas ta on ta.muni_code = coalesce(m.parent_code, p.muni_code)
join lateral (
  select min(x.observed_at) as first_observed_at, count(*) as obs_count
  from public.re_property_observations x
  where x.property_id = p.property_id
) f on true
left join lateral (
  select x.*
  from public.re_property_observations x
  where x.property_id = p.property_id
    and not exists (select 1 from public.re_property_observations y where y.supersedes_obs_id = x.obs_id)
  order by x.observed_at desc, x.obs_id desc
  limit 1
) o on true;

create or replace view public.v_re_prop_history
with (security_invoker = true) as
select
  o.property_id, o.obs_id, o.observed_at, o.kind, o.researcher, o.report_id, o.portal, o.listing_url,
  o.asking_price_jpy,
  o.asking_price_jpy - lag(o.asking_price_jpy) over w as price_diff_jpy,
  o.verdict,
  lag(o.verdict) over w as prev_verdict,
  o.verdict_reason, o.field_sources, o.supersedes_obs_id, o.is_test
from public.re_property_observations o
window w as (partition by o.property_id order by o.observed_at, o.obs_id);

revoke all on table public.v_re_prop_latest, public.v_re_prop_history from public, anon, authenticated;
grant select on table public.v_re_prop_latest, public.v_re_prop_history to service_role;

commit;
