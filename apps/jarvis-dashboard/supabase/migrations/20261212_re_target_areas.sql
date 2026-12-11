-- 買付の対象エリアの一覧（2026-12-11・アイテム365 の続き・松野さん決定 12/11）
-- 決定：「買付の対象エリアの一覧を作り、その外を参考にする」。
--
-- re_target_areas   市町村（自治体コード・政令市は市のコード）ごとに 対象／参考 と出典・決めた日・決めた人。
--                   一覧に無い市町村と東海3県の外は「参考」。今は下書き（is_draft = true）。
-- v_re_prop_latest  の scope を re_properties.scope（試し20件の岐阜・三重の仮の印）からこの表に置き換える。
--                   target＝対象／reference＝参考（一覧の外）／unknown＝自治体コードが取れず決められない。
--
-- 下書きの中身（推測で足さない。出典は sources に行ごとに残す）:
--   - 対象＝愛知・岐阜・三重の市町村すべて。もとは本人決定の新しい2つ:
--       12/3「12月版の基準」1. エリア：愛知が先、次に岐阜・三重（~/.orca/bots/004/SOUL.md 23行、
--            ~/.jarvis_reports/kamiooya_buy_criteria_20261130.md 4行）
--       12/5 114 ふるい線 1. 所在：愛知・岐阜・三重（config/kurashift_re_inquiry_auto.yaml 56行・114 flow.md 41行）
--   - priority：1＝愛知（先）、2＝岐阜・三重（次）。12/3 の言い方のまま。
--   - in_planning_sheet：プランニングシート ver.3.1「物件購入検討エリア・条件」A1:A10 の希望16市（海沿い除外）に入るか。
--     シートは市を絞り、12/3・12/5 は県単位。この食い違いは本人に決めてもらう（下書きは新しい決定に合わせた）。
--   - ホーク（Grok）の物件探しの市名ヒント（config/grok_property_search_criteria.yaml 7〜32行・2026-08-30）も出典に足す。
--   - 決めた日・決めた人は本人が確定するまで空。下書きを作った日・人は drafted_on / drafted_by。
--
-- 何度当てても同じ結果（insert は on conflict do nothing、view は create or replace）。service_role だけ。

create table if not exists public.re_target_areas (
  muni_code char(5) primary key references public.jp_municipalities (muni_code),
  scope text not null check (scope in ('target', 'reference')),
  priority smallint check (priority is null or priority between 1 and 9),   -- 1＝先、2＝次（12/3 の言い方）
  in_planning_sheet boolean not null default false,                          -- シートの希望16市に入るか
  sources jsonb not null default '[]'::jsonb check (jsonb_typeof(sources) = 'array'),  -- [{doc, loc, date, by, says}]
  note text,
  is_draft boolean not null default true,
  decided_on date,
  decided_by text,
  drafted_on date,
  drafted_by text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  -- 下書きでなくなる時は、決めた日と決めた人が要る
  check (is_draft or (decided_on is not null and decided_by is not null))
);

alter table public.re_target_areas enable row level security;
revoke all on table public.re_target_areas from anon, authenticated;
grant select, insert, update, delete on table public.re_target_areas to service_role;

comment on table public.re_target_areas is
  'Buy target areas by municipality (city-level code; designated-city wards use parent). Outside the list = reference. sources lists the doc/line/date behind each row. Draft until the owner decides (decided_on/by). service_role only.';

-- 下書きの行（政令市の区は入れない。区の物件は親の市の行で決まる）
insert into public.re_target_areas
  (muni_code, scope, priority, in_planning_sheet, sources, note, is_draft, drafted_on, drafted_by)
select
  m.muni_code,
  'target',
  case when m.pref_code = '23' then 1 else 2 end,
  m.muni_code = any (s.sheet),
  jsonb_build_array(
    jsonb_build_object('doc', '~/.orca/bots/004/SOUL.md（12月版の基準）', 'loc', '23行',
      'date', '2026-12-03', 'by', '松野', 'says', 'エリア：愛知が先、次に岐阜・三重'),
    jsonb_build_object('doc', 'config/kurashift_re_inquiry_auto.yaml（114 ふるい線）', 'loc', '56行 inquiry_sieve.prefectures',
      'date', '2026-12-05', 'by', '松野（大佐経由）', 'says', '所在：愛知・岐阜・三重')
  )
  || case when m.muni_code = any (s.sheet) then jsonb_build_array(
    jsonb_build_object('doc', 'プランニングシート ver.3.1「物件購入検討エリア・条件」', 'loc', 'A1:A10',
      'date', '2025-11-24', 'by', '松野（神大家さん俱楽部で作成）', 'says', '希望エリア（海沿いは除外）')) else '[]'::jsonb end
  || case when m.muni_code = any (s.hawk) then jsonb_build_array(
    jsonb_build_object('doc', 'config/grok_property_search_criteria.yaml', 'loc',
      case when m.pref_code = '23' then '7-21行 priority_areas.primary' else '22-32行 priority_areas.secondary' end,
      'date', '2026-08-30', 'by', 'ホークの探し方（本人決定の原文は未確認）', 'says', '市名のヒント')) else '[]'::jsonb end,
  null,
  true,
  date '2026-12-11',
  'Miss Lemon（下書き）'
from public.jp_municipalities m
cross join (select
  array['23202','23209','23224','23212','23211','23204','23206','23215','23203',
        '21213','21201','21202',
        '24205','24202','24201','24207']::char(5)[] as sheet,
  array['23100','23229','23202','23209','23224','23212','23211','23204','23206','23215','23203',
        '21201','21213','21202','21209','24205','24202','24201','24207']::char(5)[] as hawk
) s
where m.ward_name is null
  and m.pref_code in ('21', '23', '24')
on conflict (muni_code) do nothing;

-- 試し20件の仮の印（岐阜・三重＝reference）は使わない。列は残すが、値は既定に戻し、意味はこの表に移す
update public.re_properties set scope = 'target', updated_at = now()
where is_test and scope = 'reference';

comment on column public.re_properties.scope is
  'Deprecated (2026-12-11): target/reference now comes from re_target_areas via v_re_prop_latest.scope. Not written by importers.';

-- 物件ごとの最新（scope を対象エリアの表から出す。列の並びは前の view と同じで、後ろに足すだけ）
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

revoke all on table public.v_re_prop_latest from anon, authenticated;
grant select on table public.v_re_prop_latest to service_role;
