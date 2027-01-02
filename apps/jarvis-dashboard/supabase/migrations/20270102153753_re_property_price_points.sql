-- 値下げの履歴 v2（案・本番には当てていない・ミッション013・アイテム861）
-- 観測の表（re_property_observations）を広げて、メールや見直しで取った「値段の点」も同じ表に書き足す。view を1つ足す。
--   足す：列11・決まり（check）11・置き換えの見張り1・取り消しの関数1・view v_re_property_price_points
--   広げる（今の決まりを変える）：researcher に 'mail' を足す／verdict の必須を「値段の点の行（point_only）だけ空でよい」にする
--   今の view 2つ（v_re_prop_latest・v_re_prop_history）は、値段の点の行を見ないように絞るだけ。列・並び・今の行での結果は変えない
--   追記だけの見張り（re_property_observations_append_only）は、値段の点の行に取り消しの印を1回だけ付けることを許す形にする
--   今の行は1行も書き換えない（足す列はどれも既定値か空）
-- 1つの取引で当てる。途中で外れたら全部戻る。
begin;

do $$
begin
  if to_regclass('public.re_property_observations') is null then raise exception 'price_v2: re_property_observations が無い'; end if;
  if to_regclass('public.v_re_property_numbers') is null then raise exception 'price_v2: 段C（v_re_property_numbers）が先に要る'; end if;
  if exists (select 1 from information_schema.columns where table_schema = 'public' and table_name = 're_property_observations' and column_name = 'point_only')
    then raise exception 'price_v2: もう当ててある'; end if;
end $$;

-- 1) 列を足す（今の行は既定値・空のまま）
alter table public.re_property_observations
  add column point_only boolean not null default false,          -- 値段の点だけの行（判断をしていない）。今の調査の行は false
  add column listing_state text,                                  -- 掲載の様子：listed（掲載中）・ended（掲載終了）・fetch_failed（取れなかった）・tracking（追跡の途中）
  add column price_basis text,                                    -- 値段の種類：asking（売出）・seller_change（売主の値下げ・値上げ）・relist（再掲載）・cross_site（別のサイトとの差）・offer（指値）・contract（成約）
  add column price_changed_on date,                               -- 掲載に書いてある値段の変わった日（無ければ空。推さない）。見つけた日は observed_at
  add column contract_price_jpy bigint,                           -- 成約の値段（price_basis = contract の行だけ）
  add column listing_confirmed boolean not null default false,    -- 同じ売買の対象で同じ募集だと確かめた時だけ true。true の行だけ listing_key で推移につなぐ
  add column candidate_key text,                                  -- 候補を探すだけの鍵（神大家の地域・No.・題名など）。推移にはつながない
  add column sources jsonb not null default '[]'::jsonb,          -- 同じ配信（R0）の出典を全部：[{"gmail_id","account","deal_id"}]。観測は1回
  add column write_batch text,                                    -- 書いた束の印（例 price-B1）。取り消しはこの印ごと
  add column voided_at timestamptz,                               -- 取り消しの印（値段の点の行だけ・1回だけ付けられる）
  add column void_reason text;

-- 2) 決まりを足す
alter table public.re_property_observations
  add constraint re_property_observations_listing_state_check check (listing_state in ('listed', 'ended', 'fetch_failed', 'tracking')),
  add constraint re_property_observations_price_basis_check check (price_basis in ('asking', 'seller_change', 'relist', 'cross_site', 'offer', 'contract')),
  add constraint re_property_observations_contract_price_check check (contract_price_jpy is null or (contract_price_jpy > 0 and price_basis = 'contract')),
  add constraint re_property_observations_sources_check check (jsonb_typeof(sources) = 'array'),
  -- 確かめた募集：掲載の番号（サイトの募集の番号）が完全に一致した時だけ。神大家の No. などの候補の鍵では付けない
  add constraint re_property_observations_confirmed_check check (not listing_confirmed or listing_key ~ '^(suumo|homes|kenbiya|rakumachi|athome):[0-9A-Za-z_]+$'),
  add constraint re_property_observations_batch_check check (not point_only or write_batch is not null),
  add constraint re_property_observations_void_check check ((voided_at is null) = (void_reason is null) and (voided_at is null or point_only)),
  add constraint re_property_observations_point_state_check check (not point_only or listing_state is not null),
  -- 掲載中の点は値段が要る。読めなかった時は unknown_reasons に理由を書く（元の行の値を使い回さない）
  add constraint re_property_observations_point_price_check check (not point_only or listing_state <> 'listed' or asking_price_jpy is not null or unknown_reasons ? 'asking_price_jpy'),
  add constraint re_property_observations_mail_check check (researcher <> 'mail' or (point_only and jsonb_array_length(sources) >= 1)),
  add constraint re_property_observations_verdict_point_check check (verdict is not null or point_only);

-- 3) 今の決まりを広げる（researcher に mail。verdict の必須は 2) の決まりへ移す）
alter table public.re_property_observations drop constraint re_property_observations_researcher_check;
alter table public.re_property_observations add constraint re_property_observations_researcher_check
  check (researcher in ('hawk', 'banto', 'orca', 'matsuno', 'jugem', 'mail'));
alter table public.re_property_observations alter column verdict drop not null;

create index re_property_observations_listing_idx
  on public.re_property_observations (property_id, listing_key, observed_at) where listing_confirmed;

-- 3b) 置き換え（supersedes_obs_id）は同じ種類の行どうしだけ。値段の点の行が調査の行を置き換えると、地図の「最新」から調査の行が消えるため
create function public.re_property_observations_supersede_same_kind()
returns trigger language plpgsql set search_path = '' as $f$
begin
  if new.supersedes_obs_id is not null and (select o.point_only from public.re_property_observations o where o.obs_id = new.supersedes_obs_id) is distinct from new.point_only then
    raise exception using errcode = '23514', message = 're_property_observations: supersedes_obs_id は同じ種類（値段の点どうし・調査どうし）の行だけ';
  end if;
  return new;
end $f$;
create trigger re_property_observations_supersede_same_kind before insert on public.re_property_observations
  for each row execute function public.re_property_observations_supersede_same_kind();
revoke all on function public.re_property_observations_supersede_same_kind() from public, anon, authenticated;

-- 3c) 追記だけの見張り：今の決まりのまま。ただし値段の点の行に、取り消しの印（voided_at・void_reason）を1回だけ付けることは許す
create or replace function public.re_property_observations_append_only()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  if tg_op = 'UPDATE' then
    if old.point_only and old.voided_at is null and new.voided_at is not null and new.void_reason is not null
       and (to_jsonb(new) - 'voided_at' - 'void_reason') = (to_jsonb(old) - 'voided_at' - 'void_reason') then
      return new;
    end if;
    raise exception 're_property_observations is append-only (insert a new row with supersedes_obs_id instead)';
  end if;
  if tg_op = 'DELETE' and not old.is_test then
    raise exception 're_property_observations: only is_test rows can be deleted';
  end if;
  return old;
end;
$$;

-- 3d) 束ごとの取り消し（service_role だけ）。行は消さず、印を付けるだけ
create function public.re_property_price_void_batch(p_batch text, p_reason text)
returns integer language plpgsql security invoker set search_path = '' as $f$
declare n integer;
begin
  if coalesce(p_batch, '') = '' or coalesce(p_reason, '') = '' then raise exception 'batch と理由が要る'; end if;
  update public.re_property_observations set voided_at = now(), void_reason = p_reason
   where write_batch = p_batch and point_only and voided_at is null;
  get diagnostics n = row_count;
  return n;
end $f$;
revoke all on function public.re_property_price_void_batch(text, text) from public, anon, authenticated;
grant execute on function public.re_property_price_void_batch(text, text) to service_role;

comment on column public.re_property_observations.point_only is 'Price point only (mail / recheck). No verdict. Existing views v_re_prop_latest / v_re_prop_history skip these rows.';
comment on column public.re_property_observations.listing_confirmed is 'Set by the program only when the portal listing number exactly matches an earlier point of the same property. Other pairs stay unconfirmed and go to the manager. Prices are never used. candidate_key never chains.';
comment on column public.re_property_observations.sources is 'All copies of the same delivery (R0): [{gmail_id, account, deal_id}]. One delivery = one observation.';

-- 4) 今の view は値段の点の行を見ない（列と並びは同じ）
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
  where x.property_id = p.property_id and not x.point_only
) f on true
left join lateral (
  select x.*
  from public.re_property_observations x
  where x.property_id = p.property_id and not x.point_only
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
where not o.point_only
window w as (partition by o.property_id order by o.observed_at, o.obs_id);

revoke all on table public.v_re_prop_latest, public.v_re_prop_history from public, anon, authenticated;
grant select on table public.v_re_prop_latest, public.v_re_prop_history to service_role;

-- 5) 番号から値段の推移を引く view（service_role だけ・security_invoker）
create view public.v_re_property_price_points
with (security_invoker = true) as
with pts as (
  select
    o.property_id, o.obs_id, o.observed_at, o.listed_on, o.price_changed_on, o.asking_price_jpy, o.contract_price_jpy,
    o.price_basis, o.listing_state, o.kind, o.researcher, o.portal, o.listing_url, o.listing_key, o.listing_confirmed,
    o.candidate_key, jsonb_array_length(o.sources) as source_count, o.point_only, o.write_batch, o.is_test,
    -- 確かめた募集だけが1本の推移：同じ物件で、同じ掲載の番号に「確かめ済み」の行がある点（その募集の最初の点も含む）。
    -- ほかの点は1点ずつ別（候補の鍵・値段ではつながない）
    case when o.listing_key is not null and exists (select 1 from public.re_property_observations c
           where c.property_id = o.property_id and c.listing_key = o.listing_key and c.listing_confirmed and c.voided_at is null)
         then 'listing:' || o.listing_key else 'obs:' || o.obs_id end as series_key
  from public.re_property_observations o
  where (o.point_only or o.asking_price_jpy is not null)
    and o.voided_at is null
    and not exists (select 1 from public.re_property_observations y where y.supersedes_obs_id = o.obs_id)
)
select
  n.property_no, s.*,
  min(s.observed_at) over w_all as series_first_at,
  first_p.asking_price_jpy as series_first_price_jpy,
  lag(s.asking_price_jpy) over w as prev_price_jpy,
  round((s.asking_price_jpy * 100.0 / nullif(first_p.asking_price_jpy, 0)) - 100, 1) as pct_from_first,
  (s.observed_at::date - (min(s.observed_at) over w_all)::date) as days_from_first,
  count(*) over w_all as series_points
from pts s
left join public.v_re_property_numbers n on n.property_id = s.property_id
left join lateral (
  select z.asking_price_jpy from pts z
  where z.property_id = s.property_id and z.series_key = s.series_key and z.asking_price_jpy is not null
  order by z.observed_at, z.obs_id limit 1
) first_p on true
window w as (partition by s.property_id, s.series_key order by s.observed_at, s.obs_id),
       w_all as (partition by s.property_id, s.series_key);

revoke all on table public.v_re_property_price_points from public, anon, authenticated, service_role;
grant select on table public.v_re_property_price_points to service_role;

comment on view public.v_re_property_price_points is
  'Price points per property number. series_key chains only confirmed listings (listing_confirmed). Prices are never used to decide identity. service_role only.';

commit;
