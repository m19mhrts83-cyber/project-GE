-- 流動性: 残高の「銀行から取れた時刻」と、口座ごとの最新1行の view（アイテム827・アイテム822 の段5）
-- jarvis-dashboard PJ
-- 設計: 非公開（Mac の ~/.jarvis_reports/item822/design_v1_20261231.md §5.2）
--
-- 足すだけ（既存の行は書き換えない。過去の行の source_fetched_at は null＝時刻不明のまま）。何度当てても同じ結果になる。
--   liquidity_snapshots.source_fetched_at … Zaim の連携設定ページの「最終更新」（銀行から取れた時刻）。無ければ null
--   liquidity_accounts.watch_id           … 監視の名簿（config/zaim_bank_sync_watch.yaml）の口座 id。残高の時刻を引く時に使う
--   liquidity_accounts.stale_after_hours  … 取れた時刻がこの時間より古ければ「古い」（既定 72）
--   liquidity_accounts.count_in_assets    … true=資産の合計に入れる／false=入れない／null=未決（合計に入れず別に表示）
--   view liquidity_latest                 … 口座ごとの最新1行＋ freshness（none=行なし／unknown=時刻不明／stale=古い／fresh）
-- 書くのは Mac の scripts/jarvis_liquidity_weekly.py（service_role）。読む画面は liquidity_latest を読み、
-- この view が無い間は従来の読み方（as_of の新しい順に80行）のままで動く。
-- 口座の名前・番号・金額・人名は書かない（追加の口座の名前は非公開の手順で入れる）。

alter table public.liquidity_snapshots
  add column if not exists source_fetched_at timestamptz;

alter table public.liquidity_accounts
  add column if not exists watch_id text,
  add column if not exists stale_after_hours int not null default 72;

-- count_in_assets は「列を足した回だけ」既存の口座を true にする（従来どおり合計に入れる）。
-- 2回目以降は何もしない＝あとで null（未決）で足した口座を true に戻さない。
do $m$
begin
  if not exists (
    select 1
    from information_schema.columns
    where table_schema = 'public'
      and table_name = 'liquidity_accounts'
      and column_name = 'count_in_assets'
  ) then
    alter table public.liquidity_accounts add column count_in_assets boolean;
    update public.liquidity_accounts set count_in_assets = true;
  end if;
end
$m$;

-- 監視の名簿の id との結び付け。取り違えると別の口座の時刻になるので、読み替えが明らかな物だけ入れる。
-- 入れなかった口座（表記ゆれのある住信SBIの2行・PayPay銀行・三菱UFJ豊明）は null のまま＝時刻不明で見える。
update public.liquidity_accounts a
set watch_id = v.watch_id
from (values
  ('smbc_kariya', 'smbc_kariya'),
  ('mufg_apart', 'mufg_ap'),
  ('tokai_roukin', 'tokai_rokin'),
  ('shiga_kusatsu', 'shiga'),
  ('ogaki', 'ogaki'),
  ('meigin', 'nagoya'),
  ('kyoto_kariya', 'kyoto')
) as v(id, watch_id)
where a.id = v.id
  and a.watch_id is null;

create or replace view public.liquidity_latest
  with (security_invoker = true) as
select distinct on (a.id)
  a.id as account_id,
  a.name,
  a.kind,
  a.sort_order,
  a.count_in_assets,
  s.as_of,
  s.balance_jpy,
  s.source,
  s.source_fetched_at,
  case
    when s.id is null then 'none'
    when s.source_fetched_at is null then 'unknown'
    when s.source_fetched_at < now() - make_interval(hours => a.stale_after_hours) then 'stale'
    else 'fresh'
  end as freshness
from public.liquidity_accounts a
left join public.liquidity_snapshots s on s.account_id = a.id
where a.active
order by a.id, s.as_of desc nulls last, s.id desc;

-- 権限: anon には付けない。画面（authenticated）は読むだけ。service_role は読む・書く。
-- view は security_invoker なので、元の表の RLS（authenticated 全許可）がそのまま効く。
revoke all on table public.liquidity_latest from public, anon, authenticated, service_role;
grant select on table public.liquidity_latest to authenticated, service_role;

comment on view public.liquidity_latest is
  'Latest liquidity snapshot per active account with freshness (none/unknown/stale/fresh) and count_in_assets (true/false/null=undecided). security_invoker. Read by the dashboards instead of "newest 80 rows".';
comment on column public.liquidity_snapshots.source_fetched_at is
  'Time the balance was last fetched from the bank (Zaim online_accounts last-updated). null = unknown (all rows before 2027-01).';
comment on column public.liquidity_accounts.count_in_assets is
  'true = counted in asset totals; false = not counted; null = undecided (shown separately, outside the total).';
