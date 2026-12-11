-- 物件の一次調査ログを地域と時期で比べる台帳（2026-12-11・アイテム365 1週目・松野さん決定 12/11）
-- jarvis-dashboard PJ（KURASHIFT と同じ本番 DB）。設計の正本は本人用の非公開メモ（property_db_design_20261208.md §2・§11〜§13）。
--
-- 足す表は4つだけ。kurashift_re_deals（受信箱の正）とその仲間の表は一切変えない（外部キーも張らない）。
--   jp_municipalities         自治体コード表（総務省の5桁。愛知・岐阜・三重。政令市は区のコード＋親の市コード）
--   re_properties             物件（1件1行・変わらない事実と住所。住所は原文・都道府県・市区町村・区・コード・精度）
--   re_property_observations  調査時点（1回の調査・価格変更・深掘りで1行。追記だけ。update は止め、delete は is_test の行だけ）
--   re_property_deal_links    物件・調査時点 ↔ deals の行（どのメール・どの列から写したか）
--
-- 決まり（12/8・12/11 松野さん）:
--   - 分からない値は空欄（NULL）。0 を入れない（価格・面積・家賃は > 0 の check）。
--   - 修繕費の 0 は理由（none_confirmed＝確認して不要／placeholder＝置き値／quote＝見積）と根拠がある時だけ。
--   - 利回り・土地割合は保存しない（販売価格と買付予定価格の2本で view が計算する）。CF の経費はステップ3の15%＋固都税（2週目の view）。
--   - 旧Excelの自作の物差し（収益還元・定量評価・NOI・キャップレート）は列にしない。
--   - 座標は addr_precision = 'lot'（番地まで）の時だけ。町名止まりに点を打たない。
--   - 同じ調査を2回取り込んでも行が増えない（unique (property_id, obs_key)・取込は on conflict do nothing）。
--   - 出典は field_sources（列名 → {deal_id, column, basis}）。どの deals の行のどの列から写したかまで戻れる。
--
-- 書く: scripts/jarvis_re_property_seed.py（service_role）。読む: ダッシュボード /property-map（サーバー側 service_role）。
-- anon / authenticated には何も付けない（個人の台帳）。何度当てても同じ結果になる。試しの行は is_test = true。

-- 1) 自治体コード表 -------------------------------------------------------------
create table if not exists public.jp_municipalities (
  muni_code char(5) primary key check (muni_code ~ '^[0-9]{5}$'),
  pref_code char(2) not null check (pref_code ~ '^[0-9]{2}$'),
  pref_name text not null,
  city_name text not null,
  ward_name text,
  parent_code char(5) references public.jp_municipalities (muni_code),
  valid_from date,
  valid_to date,
  source text not null default 'ksj_n03_2025',
  created_at timestamptz not null default now(),
  check (left(muni_code, 2) = pref_code)
);

alter table public.jp_municipalities enable row level security;
revoke all on table public.jp_municipalities from anon, authenticated;
grant select, insert, update on table public.jp_municipalities to service_role;

comment on table public.jp_municipalities is
  'Municipality codes (5-digit JIS, MIC). Aichi/Gifu/Mie from KSJ N03 2025. Designated-city wards carry parent_code (Nagoya 23100).';

-- 2) 物件 -----------------------------------------------------------------------
create table if not exists public.re_properties (
  property_id uuid primary key default gen_random_uuid(),
  property_key text not null unique check (length(property_key) between 4 and 200),  -- 取込で同じ物件に寄せる鍵（例: 住所の正規形）
  fingerprint text,                                   -- deals.property_fingerprint の引き継ぎ（あれば）
  nickname text,
  address_raw text not null check (length(address_raw) between 1 and 500),
  pref_code char(2) not null check (pref_code ~ '^[0-9]{2}$'),
  pref_name text not null,
  muni_code char(5) references public.jp_municipalities (muni_code),  -- 一致しなければ空（要確認）
  city_name text,
  ward_name text,
  town text,
  block text,                                          -- 番地。分からなければ空。推測しない
  addr_precision text not null check (addr_precision in ('lot', 'chome', 'town', 'city')),
  lat numeric(9, 6) check (lat is null or lat between 20 and 46),
  lon numeric(9, 6) check (lon is null or lon between 122 and 154),
  geo_source text,
  property_type text not null check (property_type in ('kodate', 'ap', 'mansion_1', 'kubun', 'land', 'other')),
  structure text check (structure in ('wood', 'steel', 'light_steel', 'rc', 'other')),
  built_ym date check (built_ym is null or extract(day from built_ym) = 1),
  land_m2 numeric(10, 2) check (land_m2 is null or land_m2 > 0),
  land_m2_kind text check (land_m2_kind in ('registry', 'survey')),
  bldg_m2 numeric(10, 2) check (bldg_m2 is null or bldg_m2 > 0),
  unit_count integer check (unit_count is null or unit_count > 0),
  scope text not null default 'target' check (scope in ('target', 'reference')),  -- reference＝エリア外の参考（買付候補にしない）
  is_test boolean not null default false,
  field_sources jsonb not null default '{}'::jsonb check (jsonb_typeof(field_sources) = 'object'),
  unknown_reasons jsonb not null default '{}'::jsonb check (jsonb_typeof(unknown_reasons) = 'object'),
  facts_as_of date,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  check ((lat is null) = (lon is null)),
  check (lat is null or addr_precision = 'lot'),
  check (muni_code is null or left(muni_code, 2) = pref_code)
);

create index if not exists re_properties_muni_idx on public.re_properties (muni_code);

alter table public.re_properties enable row level security;
revoke all on table public.re_properties from anon, authenticated;
grant select, insert, update on table public.re_properties to service_role;

comment on table public.re_properties is
  'Property master (one row per real property): raw address, pref/municipality code, address precision, facts. Coordinates only for lot-level addresses. Personal use; service_role only.';

-- 3) 調査時点（追記だけ） ---------------------------------------------------------
create table if not exists public.re_property_observations (
  obs_id bigserial primary key,
  property_id uuid not null references public.re_properties (property_id),
  obs_key text not null check (length(obs_key) between 4 and 200),  -- 同じ調査の再取込で増やさない鍵（例: grok:<report_id>）
  observed_at timestamptz not null,
  listed_on date,
  researcher text not null check (researcher in ('hawk', 'banto', 'orca', 'matsuno', 'jugem')),
  run_id text,
  report_id text,
  kind text not null check (kind in ('first', 'recheck', 'price_change', 'deep')),
  portal text,
  listing_key text,
  listing_url text,
  asking_price_jpy bigint check (asking_price_jpy is null or asking_price_jpy > 0),
  offer_plan_price_jpy bigint check (offer_plan_price_jpy is null or offer_plan_price_jpy > 0),
  land_method text check (land_method in ('rosenka', 'bairitsu', 'unknown')),
  rosenka_year integer check (rosenka_year is null or rosenka_year between 2000 and 2100),
  rosenka_yen_m2_min integer check (rosenka_yen_m2_min is null or rosenka_yen_m2_min > 0),
  rosenka_yen_m2_max integer check (rosenka_yen_m2_max is null or rosenka_yen_m2_max > 0),
  land_value_jpy_min bigint check (land_value_jpy_min is null or land_value_jpy_min > 0),
  land_value_jpy_max bigint check (land_value_jpy_max is null or land_value_jpy_max > 0),
  rent_month_jpy integer check (rent_month_jpy is null or rent_month_jpy > 0),
  rent_kind text check (rent_kind in ('assumed', 'current')),
  rent_basis text,
  repair_est_jpy bigint check (repair_est_jpy is null or repair_est_jpy >= 0),
  repair_kind text check (repair_kind in ('none_confirmed', 'placeholder', 'quote')),
  repair_basis text,
  urbanization text check (urbanization in ('shigaika', 'chosei', 'hisenbiki', 'other')),
  rebuild_ok text check (rebuild_ok in ('yes', 'no', 'unknown')),
  road_access text,
  seismic text check (seismic in ('new', 'old', 'unknown')),
  flood_depth_m_min numeric(4, 1) check (flood_depth_m_min is null or flood_depth_m_min >= 0),
  flood_depth_m_max numeric(4, 1) check (flood_depth_m_max is null or flood_depth_m_max >= 0),
  hazard_eval text check (hazard_eval in ('ok', 'caution', 'exclude')),
  verdict text not null check (verdict in ('ask', 'hold', 'pass')),
  verdict_note text,
  verdict_reason text,                                  -- 原文に理由が無ければ空（補作しない）。空は fill rate で数える
  criteria_version text,
  applied_decision_ids jsonb,
  field_sources jsonb not null default '{}'::jsonb check (jsonb_typeof(field_sources) = 'object'),
  unknown_reasons jsonb not null default '{}'::jsonb check (jsonb_typeof(unknown_reasons) = 'object'),
  raw jsonb not null default '{}'::jsonb check (jsonb_typeof(raw) = 'object'),
  supersedes_obs_id bigint references public.re_property_observations (obs_id),
  is_test boolean not null default false,
  created_at timestamptz not null default now(),
  unique (property_id, obs_key),
  -- 修繕費の 0 は理由と根拠がある時だけ（12/8 決定）
  check (repair_est_jpy is null or repair_est_jpy > 0 or (repair_kind is not null and repair_basis is not null)),
  check (rosenka_yen_m2_min is null or rosenka_yen_m2_max is null or rosenka_yen_m2_min <= rosenka_yen_m2_max),
  check (land_value_jpy_min is null or land_value_jpy_max is null or land_value_jpy_min <= land_value_jpy_max),
  check (flood_depth_m_min is null or flood_depth_m_max is null or flood_depth_m_min <= flood_depth_m_max)
);

create index if not exists re_property_observations_prop_idx
  on public.re_property_observations (property_id, observed_at desc);
create index if not exists re_property_observations_month_idx
  on public.re_property_observations (observed_at);

-- 追記だけ: update は誰にも許さない。delete は試しの行（is_test）だけ。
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

drop trigger if exists re_property_observations_append_only on public.re_property_observations;
create trigger re_property_observations_append_only
  before update or delete on public.re_property_observations
  for each row execute function public.re_property_observations_append_only();

alter table public.re_property_observations enable row level security;
revoke all on table public.re_property_observations from anon, authenticated;
grant select, insert, delete on table public.re_property_observations to service_role;
grant usage, select on sequence public.re_property_observations_obs_id_seq to service_role;
revoke all on function public.re_property_observations_append_only() from public, anon, authenticated;

comment on table public.re_property_observations is
  'Append-only research snapshots per property (one row per research / price change / deep dive). Empty = unknown (never 0). field_sources maps column -> {deal_id, column, basis}. service_role only.';

-- 4) deals とのつなぎ -------------------------------------------------------------
create table if not exists public.re_property_deal_links (
  id bigserial primary key,
  property_id uuid not null references public.re_properties (property_id),
  obs_id bigint references public.re_property_observations (obs_id),
  deal_id uuid not null,                 -- kurashift_re_deals.id（deals 側を変えないため外部キーは張らない）
  link_kind text not null default 'source' check (link_kind in ('source', 'duplicate_mail')),
  is_test boolean not null default false,
  created_at timestamptz not null default now(),
  unique (property_id, deal_id)
);

create index if not exists re_property_deal_links_deal_idx on public.re_property_deal_links (deal_id);

alter table public.re_property_deal_links enable row level security;
revoke all on table public.re_property_deal_links from anon, authenticated;
grant select, insert, delete on table public.re_property_deal_links to service_role;
grant usage, select on sequence public.re_property_deal_links_id_seq to service_role;

comment on table public.re_property_deal_links is
  'Links properties / observations to kurashift_re_deals rows (no FK so deals stays untouched). service_role only.';

-- 5) 読む view（security_invoker。service_role だけが読める） -----------------------
-- 物件ごとの最新の時点＋物件の事実＋販売価格／買付予定価格の2本の計算（12/8 決定）
create or replace view public.v_re_prop_latest
with (security_invoker = true) as
select
  p.property_id, p.nickname, p.address_raw, p.pref_code, p.pref_name, p.muni_code, p.city_name, p.ward_name,
  coalesce(m.parent_code, p.muni_code) as city_code,
  p.town, p.block, p.addr_precision, p.lat, p.lon, p.property_type, p.structure, p.built_ym,
  p.land_m2, p.bldg_m2, p.scope, p.is_test,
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
  round(o.land_value_jpy_max * 100.0 / nullif(o.offer_plan_price_jpy, 0), 1) as land_ratio_offer_pct_max
from public.re_properties p
left join public.jp_municipalities m on m.muni_code = p.muni_code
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

-- 同じ物件の時点を並べる（価格・判定の変化）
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

revoke all on table public.v_re_prop_latest, public.v_re_prop_history from anon, authenticated;
grant select on table public.v_re_prop_latest, public.v_re_prop_history to service_role;

-- 6) 自治体コード（国土数値情報 行政区域 N03 2025-01-01 の東海3県＋名古屋市の親） -----------
insert into public.jp_municipalities (muni_code, pref_code, pref_name, city_name, ward_name, parent_code)
select v.muni_code, v.pref_code, v.pref_name, v.city_name, v.ward_name, null
from (values
  ('21201', '21', '岐阜県', '岐阜市', null, null),
  ('21202', '21', '岐阜県', '大垣市', null, null),
  ('21203', '21', '岐阜県', '高山市', null, null),
  ('21204', '21', '岐阜県', '多治見市', null, null),
  ('21205', '21', '岐阜県', '関市', null, null),
  ('21206', '21', '岐阜県', '中津川市', null, null),
  ('21207', '21', '岐阜県', '美濃市', null, null),
  ('21208', '21', '岐阜県', '瑞浪市', null, null),
  ('21209', '21', '岐阜県', '羽島市', null, null),
  ('21210', '21', '岐阜県', '恵那市', null, null),
  ('21211', '21', '岐阜県', '美濃加茂市', null, null),
  ('21212', '21', '岐阜県', '土岐市', null, null),
  ('21213', '21', '岐阜県', '各務原市', null, null),
  ('21214', '21', '岐阜県', '可児市', null, null),
  ('21215', '21', '岐阜県', '山県市', null, null),
  ('21216', '21', '岐阜県', '瑞穂市', null, null),
  ('21217', '21', '岐阜県', '飛騨市', null, null),
  ('21218', '21', '岐阜県', '本巣市', null, null),
  ('21219', '21', '岐阜県', '郡上市', null, null),
  ('21220', '21', '岐阜県', '下呂市', null, null),
  ('21221', '21', '岐阜県', '海津市', null, null),
  ('21302', '21', '岐阜県', '岐南町', null, null),
  ('21303', '21', '岐阜県', '笠松町', null, null),
  ('21341', '21', '岐阜県', '養老町', null, null),
  ('21361', '21', '岐阜県', '垂井町', null, null),
  ('21362', '21', '岐阜県', '関ケ原町', null, null),
  ('21381', '21', '岐阜県', '神戸町', null, null),
  ('21382', '21', '岐阜県', '輪之内町', null, null),
  ('21383', '21', '岐阜県', '安八町', null, null),
  ('21401', '21', '岐阜県', '揖斐川町', null, null),
  ('21403', '21', '岐阜県', '大野町', null, null),
  ('21404', '21', '岐阜県', '池田町', null, null),
  ('21421', '21', '岐阜県', '北方町', null, null),
  ('21501', '21', '岐阜県', '坂祝町', null, null),
  ('21502', '21', '岐阜県', '富加町', null, null),
  ('21503', '21', '岐阜県', '川辺町', null, null),
  ('21504', '21', '岐阜県', '七宗町', null, null),
  ('21505', '21', '岐阜県', '八百津町', null, null),
  ('21506', '21', '岐阜県', '白川町', null, null),
  ('21507', '21', '岐阜県', '東白川村', null, null),
  ('21521', '21', '岐阜県', '御嵩町', null, null),
  ('21604', '21', '岐阜県', '白川村', null, null),
  ('23100', '23', '愛知県', '名古屋市', null, null),
  ('23101', '23', '愛知県', '名古屋市', '千種区', '23100'),
  ('23102', '23', '愛知県', '名古屋市', '東区', '23100'),
  ('23103', '23', '愛知県', '名古屋市', '北区', '23100'),
  ('23104', '23', '愛知県', '名古屋市', '西区', '23100'),
  ('23105', '23', '愛知県', '名古屋市', '中村区', '23100'),
  ('23106', '23', '愛知県', '名古屋市', '中区', '23100'),
  ('23107', '23', '愛知県', '名古屋市', '昭和区', '23100'),
  ('23108', '23', '愛知県', '名古屋市', '瑞穂区', '23100'),
  ('23109', '23', '愛知県', '名古屋市', '熱田区', '23100'),
  ('23110', '23', '愛知県', '名古屋市', '中川区', '23100'),
  ('23111', '23', '愛知県', '名古屋市', '港区', '23100'),
  ('23112', '23', '愛知県', '名古屋市', '南区', '23100'),
  ('23113', '23', '愛知県', '名古屋市', '守山区', '23100'),
  ('23114', '23', '愛知県', '名古屋市', '緑区', '23100'),
  ('23115', '23', '愛知県', '名古屋市', '名東区', '23100'),
  ('23116', '23', '愛知県', '名古屋市', '天白区', '23100'),
  ('23201', '23', '愛知県', '豊橋市', null, null),
  ('23202', '23', '愛知県', '岡崎市', null, null),
  ('23203', '23', '愛知県', '一宮市', null, null),
  ('23204', '23', '愛知県', '瀬戸市', null, null),
  ('23205', '23', '愛知県', '半田市', null, null),
  ('23206', '23', '愛知県', '春日井市', null, null),
  ('23207', '23', '愛知県', '豊川市', null, null),
  ('23208', '23', '愛知県', '津島市', null, null),
  ('23209', '23', '愛知県', '碧南市', null, null),
  ('23210', '23', '愛知県', '刈谷市', null, null),
  ('23211', '23', '愛知県', '豊田市', null, null),
  ('23212', '23', '愛知県', '安城市', null, null),
  ('23213', '23', '愛知県', '西尾市', null, null),
  ('23214', '23', '愛知県', '蒲郡市', null, null),
  ('23215', '23', '愛知県', '犬山市', null, null),
  ('23216', '23', '愛知県', '常滑市', null, null),
  ('23217', '23', '愛知県', '江南市', null, null),
  ('23219', '23', '愛知県', '小牧市', null, null),
  ('23220', '23', '愛知県', '稲沢市', null, null),
  ('23221', '23', '愛知県', '新城市', null, null),
  ('23222', '23', '愛知県', '東海市', null, null),
  ('23223', '23', '愛知県', '大府市', null, null),
  ('23224', '23', '愛知県', '知多市', null, null),
  ('23225', '23', '愛知県', '知立市', null, null),
  ('23226', '23', '愛知県', '尾張旭市', null, null),
  ('23227', '23', '愛知県', '高浜市', null, null),
  ('23228', '23', '愛知県', '岩倉市', null, null),
  ('23229', '23', '愛知県', '豊明市', null, null),
  ('23230', '23', '愛知県', '日進市', null, null),
  ('23231', '23', '愛知県', '田原市', null, null),
  ('23232', '23', '愛知県', '愛西市', null, null),
  ('23233', '23', '愛知県', '清須市', null, null),
  ('23234', '23', '愛知県', '北名古屋市', null, null),
  ('23235', '23', '愛知県', '弥富市', null, null),
  ('23236', '23', '愛知県', 'みよし市', null, null),
  ('23237', '23', '愛知県', 'あま市', null, null),
  ('23238', '23', '愛知県', '長久手市', null, null),
  ('23302', '23', '愛知県', '東郷町', null, null),
  ('23342', '23', '愛知県', '豊山町', null, null),
  ('23361', '23', '愛知県', '大口町', null, null),
  ('23362', '23', '愛知県', '扶桑町', null, null),
  ('23424', '23', '愛知県', '大治町', null, null),
  ('23425', '23', '愛知県', '蟹江町', null, null),
  ('23427', '23', '愛知県', '飛島村', null, null),
  ('23441', '23', '愛知県', '阿久比町', null, null),
  ('23442', '23', '愛知県', '東浦町', null, null),
  ('23445', '23', '愛知県', '南知多町', null, null),
  ('23446', '23', '愛知県', '美浜町', null, null),
  ('23447', '23', '愛知県', '武豊町', null, null),
  ('23501', '23', '愛知県', '幸田町', null, null),
  ('23561', '23', '愛知県', '設楽町', null, null),
  ('23562', '23', '愛知県', '東栄町', null, null),
  ('23563', '23', '愛知県', '豊根村', null, null),
  ('24201', '24', '三重県', '津市', null, null),
  ('24202', '24', '三重県', '四日市市', null, null),
  ('24203', '24', '三重県', '伊勢市', null, null),
  ('24204', '24', '三重県', '松阪市', null, null),
  ('24205', '24', '三重県', '桑名市', null, null),
  ('24207', '24', '三重県', '鈴鹿市', null, null),
  ('24208', '24', '三重県', '名張市', null, null),
  ('24209', '24', '三重県', '尾鷲市', null, null),
  ('24210', '24', '三重県', '亀山市', null, null),
  ('24211', '24', '三重県', '鳥羽市', null, null),
  ('24212', '24', '三重県', '熊野市', null, null),
  ('24214', '24', '三重県', 'いなべ市', null, null),
  ('24215', '24', '三重県', '志摩市', null, null),
  ('24216', '24', '三重県', '伊賀市', null, null),
  ('24303', '24', '三重県', '木曽岬町', null, null),
  ('24324', '24', '三重県', '東員町', null, null),
  ('24341', '24', '三重県', '菰野町', null, null),
  ('24343', '24', '三重県', '朝日町', null, null),
  ('24344', '24', '三重県', '川越町', null, null),
  ('24441', '24', '三重県', '多気町', null, null),
  ('24442', '24', '三重県', '明和町', null, null),
  ('24443', '24', '三重県', '大台町', null, null),
  ('24461', '24', '三重県', '玉城町', null, null),
  ('24470', '24', '三重県', '度会町', null, null),
  ('24471', '24', '三重県', '大紀町', null, null),
  ('24472', '24', '三重県', '南伊勢町', null, null),
  ('24543', '24', '三重県', '紀北町', null, null),
  ('24561', '24', '三重県', '御浜町', null, null),
  ('24562', '24', '三重県', '紀宝町', null, null)
) as v (muni_code, pref_code, pref_name, city_name, ward_name, parent_code)
on conflict (muni_code) do nothing;

-- 政令市の区に親コードを付ける（親の行が入った後）
update public.jp_municipalities m
set parent_code = v.parent_code
from (values
  ('21201', '21', '岐阜県', '岐阜市', null, null),
  ('21202', '21', '岐阜県', '大垣市', null, null),
  ('21203', '21', '岐阜県', '高山市', null, null),
  ('21204', '21', '岐阜県', '多治見市', null, null),
  ('21205', '21', '岐阜県', '関市', null, null),
  ('21206', '21', '岐阜県', '中津川市', null, null),
  ('21207', '21', '岐阜県', '美濃市', null, null),
  ('21208', '21', '岐阜県', '瑞浪市', null, null),
  ('21209', '21', '岐阜県', '羽島市', null, null),
  ('21210', '21', '岐阜県', '恵那市', null, null),
  ('21211', '21', '岐阜県', '美濃加茂市', null, null),
  ('21212', '21', '岐阜県', '土岐市', null, null),
  ('21213', '21', '岐阜県', '各務原市', null, null),
  ('21214', '21', '岐阜県', '可児市', null, null),
  ('21215', '21', '岐阜県', '山県市', null, null),
  ('21216', '21', '岐阜県', '瑞穂市', null, null),
  ('21217', '21', '岐阜県', '飛騨市', null, null),
  ('21218', '21', '岐阜県', '本巣市', null, null),
  ('21219', '21', '岐阜県', '郡上市', null, null),
  ('21220', '21', '岐阜県', '下呂市', null, null),
  ('21221', '21', '岐阜県', '海津市', null, null),
  ('21302', '21', '岐阜県', '岐南町', null, null),
  ('21303', '21', '岐阜県', '笠松町', null, null),
  ('21341', '21', '岐阜県', '養老町', null, null),
  ('21361', '21', '岐阜県', '垂井町', null, null),
  ('21362', '21', '岐阜県', '関ケ原町', null, null),
  ('21381', '21', '岐阜県', '神戸町', null, null),
  ('21382', '21', '岐阜県', '輪之内町', null, null),
  ('21383', '21', '岐阜県', '安八町', null, null),
  ('21401', '21', '岐阜県', '揖斐川町', null, null),
  ('21403', '21', '岐阜県', '大野町', null, null),
  ('21404', '21', '岐阜県', '池田町', null, null),
  ('21421', '21', '岐阜県', '北方町', null, null),
  ('21501', '21', '岐阜県', '坂祝町', null, null),
  ('21502', '21', '岐阜県', '富加町', null, null),
  ('21503', '21', '岐阜県', '川辺町', null, null),
  ('21504', '21', '岐阜県', '七宗町', null, null),
  ('21505', '21', '岐阜県', '八百津町', null, null),
  ('21506', '21', '岐阜県', '白川町', null, null),
  ('21507', '21', '岐阜県', '東白川村', null, null),
  ('21521', '21', '岐阜県', '御嵩町', null, null),
  ('21604', '21', '岐阜県', '白川村', null, null),
  ('23100', '23', '愛知県', '名古屋市', null, null),
  ('23101', '23', '愛知県', '名古屋市', '千種区', '23100'),
  ('23102', '23', '愛知県', '名古屋市', '東区', '23100'),
  ('23103', '23', '愛知県', '名古屋市', '北区', '23100'),
  ('23104', '23', '愛知県', '名古屋市', '西区', '23100'),
  ('23105', '23', '愛知県', '名古屋市', '中村区', '23100'),
  ('23106', '23', '愛知県', '名古屋市', '中区', '23100'),
  ('23107', '23', '愛知県', '名古屋市', '昭和区', '23100'),
  ('23108', '23', '愛知県', '名古屋市', '瑞穂区', '23100'),
  ('23109', '23', '愛知県', '名古屋市', '熱田区', '23100'),
  ('23110', '23', '愛知県', '名古屋市', '中川区', '23100'),
  ('23111', '23', '愛知県', '名古屋市', '港区', '23100'),
  ('23112', '23', '愛知県', '名古屋市', '南区', '23100'),
  ('23113', '23', '愛知県', '名古屋市', '守山区', '23100'),
  ('23114', '23', '愛知県', '名古屋市', '緑区', '23100'),
  ('23115', '23', '愛知県', '名古屋市', '名東区', '23100'),
  ('23116', '23', '愛知県', '名古屋市', '天白区', '23100'),
  ('23201', '23', '愛知県', '豊橋市', null, null),
  ('23202', '23', '愛知県', '岡崎市', null, null),
  ('23203', '23', '愛知県', '一宮市', null, null),
  ('23204', '23', '愛知県', '瀬戸市', null, null),
  ('23205', '23', '愛知県', '半田市', null, null),
  ('23206', '23', '愛知県', '春日井市', null, null),
  ('23207', '23', '愛知県', '豊川市', null, null),
  ('23208', '23', '愛知県', '津島市', null, null),
  ('23209', '23', '愛知県', '碧南市', null, null),
  ('23210', '23', '愛知県', '刈谷市', null, null),
  ('23211', '23', '愛知県', '豊田市', null, null),
  ('23212', '23', '愛知県', '安城市', null, null),
  ('23213', '23', '愛知県', '西尾市', null, null),
  ('23214', '23', '愛知県', '蒲郡市', null, null),
  ('23215', '23', '愛知県', '犬山市', null, null),
  ('23216', '23', '愛知県', '常滑市', null, null),
  ('23217', '23', '愛知県', '江南市', null, null),
  ('23219', '23', '愛知県', '小牧市', null, null),
  ('23220', '23', '愛知県', '稲沢市', null, null),
  ('23221', '23', '愛知県', '新城市', null, null),
  ('23222', '23', '愛知県', '東海市', null, null),
  ('23223', '23', '愛知県', '大府市', null, null),
  ('23224', '23', '愛知県', '知多市', null, null),
  ('23225', '23', '愛知県', '知立市', null, null),
  ('23226', '23', '愛知県', '尾張旭市', null, null),
  ('23227', '23', '愛知県', '高浜市', null, null),
  ('23228', '23', '愛知県', '岩倉市', null, null),
  ('23229', '23', '愛知県', '豊明市', null, null),
  ('23230', '23', '愛知県', '日進市', null, null),
  ('23231', '23', '愛知県', '田原市', null, null),
  ('23232', '23', '愛知県', '愛西市', null, null),
  ('23233', '23', '愛知県', '清須市', null, null),
  ('23234', '23', '愛知県', '北名古屋市', null, null),
  ('23235', '23', '愛知県', '弥富市', null, null),
  ('23236', '23', '愛知県', 'みよし市', null, null),
  ('23237', '23', '愛知県', 'あま市', null, null),
  ('23238', '23', '愛知県', '長久手市', null, null),
  ('23302', '23', '愛知県', '東郷町', null, null),
  ('23342', '23', '愛知県', '豊山町', null, null),
  ('23361', '23', '愛知県', '大口町', null, null),
  ('23362', '23', '愛知県', '扶桑町', null, null),
  ('23424', '23', '愛知県', '大治町', null, null),
  ('23425', '23', '愛知県', '蟹江町', null, null),
  ('23427', '23', '愛知県', '飛島村', null, null),
  ('23441', '23', '愛知県', '阿久比町', null, null),
  ('23442', '23', '愛知県', '東浦町', null, null),
  ('23445', '23', '愛知県', '南知多町', null, null),
  ('23446', '23', '愛知県', '美浜町', null, null),
  ('23447', '23', '愛知県', '武豊町', null, null),
  ('23501', '23', '愛知県', '幸田町', null, null),
  ('23561', '23', '愛知県', '設楽町', null, null),
  ('23562', '23', '愛知県', '東栄町', null, null),
  ('23563', '23', '愛知県', '豊根村', null, null),
  ('24201', '24', '三重県', '津市', null, null),
  ('24202', '24', '三重県', '四日市市', null, null),
  ('24203', '24', '三重県', '伊勢市', null, null),
  ('24204', '24', '三重県', '松阪市', null, null),
  ('24205', '24', '三重県', '桑名市', null, null),
  ('24207', '24', '三重県', '鈴鹿市', null, null),
  ('24208', '24', '三重県', '名張市', null, null),
  ('24209', '24', '三重県', '尾鷲市', null, null),
  ('24210', '24', '三重県', '亀山市', null, null),
  ('24211', '24', '三重県', '鳥羽市', null, null),
  ('24212', '24', '三重県', '熊野市', null, null),
  ('24214', '24', '三重県', 'いなべ市', null, null),
  ('24215', '24', '三重県', '志摩市', null, null),
  ('24216', '24', '三重県', '伊賀市', null, null),
  ('24303', '24', '三重県', '木曽岬町', null, null),
  ('24324', '24', '三重県', '東員町', null, null),
  ('24341', '24', '三重県', '菰野町', null, null),
  ('24343', '24', '三重県', '朝日町', null, null),
  ('24344', '24', '三重県', '川越町', null, null),
  ('24441', '24', '三重県', '多気町', null, null),
  ('24442', '24', '三重県', '明和町', null, null),
  ('24443', '24', '三重県', '大台町', null, null),
  ('24461', '24', '三重県', '玉城町', null, null),
  ('24470', '24', '三重県', '度会町', null, null),
  ('24471', '24', '三重県', '大紀町', null, null),
  ('24472', '24', '三重県', '南伊勢町', null, null),
  ('24543', '24', '三重県', '紀北町', null, null),
  ('24561', '24', '三重県', '御浜町', null, null),
  ('24562', '24', '三重県', '紀宝町', null, null)
) as v (muni_code, pref_code, pref_name, city_name, ward_name, parent_code)
where m.muni_code = v.muni_code and v.parent_code is not null and m.parent_code is distinct from v.parent_code;
