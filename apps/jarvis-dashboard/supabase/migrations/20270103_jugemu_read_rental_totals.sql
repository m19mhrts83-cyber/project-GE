-- ジュゲムの読み口に賃貸の費用を足す: 合計の3ビュー（アイテム673・2026-12-28 本番に適用済み）
-- 前提: migrations/20270101_jugemu_read.sql。戻す時: rollback/20270103_jugemu_read_rental_drop.sql
-- 注意: これだけを当て直すと catalog がこの時点の16に戻る。当て直す時は、後ろの分（20270104 と非公開側）も順に当てる。
-- 摘要・メモ・口座・取引先・物件・自由文・jsonb は出さない。科目は決まった名前に置き換え、ほかは 'other'。
-- 1か月に1件しか無い科目は、合計がその明細の額と同じになる（txns = 1 で分かる）。

begin;

-- q・cash_end・depreciation_jpy は今は全行が空なので入れない。note は自由文なので出さない
create or replace view jugemu_private.v_rental_mq_monthly as
  select period_month, entity, pq, vq, f, f_annual, cash_in, cash_out, updated_at
    from public.kurashift_mq_period_facts
   where business_line = 'realestate' and scenario_kind = 'actual' and plan_variant_id = ''
     and period_month >= date '2026-01-01';

create or replace view jugemu_private.v_rental_txn_monthly as
  select date_trunc('month', txn_date::timestamp)::date as month, entity,
         case when kind = 'rent_income' then '家賃収入'
              when subcategory ~ 'ローン返済' then 'ローン返済'
              when subcategory ~ '管理' then '管理費'
              when subcategory ~ '修繕' then '修繕費'
              when subcategory ~ '不動産取得税' then '不動産取得税'
              when subcategory ~ '固定資産税|租税公課' then '固定資産税など'
              when subcategory ~ '法人税' then '法人税'
              when subcategory ~ '火災保険' then '火災保険'
              when subcategory ~ '税理士' then '税理士報酬'
              when subcategory ~ '広告料' then '広告料'
              when subcategory ~ '^経費' then 'その他の経費'
              else 'other' end as item,
         count(*) as txns, sum(income_jpy) as income_jpy, sum(expense_jpy) as expense_jpy
    from public.kurashift_finance_transactions
   where txn_date >= date '2026-01-01' and kind in ('rent_income', 'rental_expense', 'repair')
     and entity in ('personal', 'corporate')
   group by 1, 2, 3;

-- 貸借の差は kurashift_mq_bs_snapshots には無く、月次BSの保存（追記・版つき）にある。
-- *_latest は security_invoker のビューで、jugemu_reader では読めないので、元の表から最新の版を選ぶ
create or replace view jugemu_private.v_rental_bs_check as
  select distinct on (unit, as_of_month) as_of_month,
         case unit when 'corporate' then 'corporate' else 'personal' end as entity,
         data_through, partial, diff_jpy, revision, created_at as saved_at
    from public.kurashift_mq_monthly_bs_snapshots
   where unit in ('corporate', 'personal_re') and as_of_month >= '2026-01'
   order by unit, as_of_month, revision desc;

create or replace view jugemu_private.catalog as
  select * from (values
    ('schedule_heartbeats', 'day', '定時の動き（1日1仕事1行）'),
    ('red_signals', null, '続く赤の今の状態'),
    ('red_signal_stage', null, '続く赤の段階と次に見る日'),
    ('integrity_checks', 'check_date', '記録の健康の点検'),
    ('kpi_weekly_counts', 'week_start', '週の KPI の数。unmeasured は未計測で0ではない'),
    ('ai_token_usage', 'day', 'AI の使用量（日・モデル・ボットごとの合計）'),
    ('agent_handoffs', '(happened_at at time zone ''Asia/Tokyo'')::date', '4者の交代と在不在'),
    ('property_research_runs', 'run_date', '物件調査の回（3者共通）の件数と結果'),
    ('property_research_117_runs', 'run_date', '物件調査の代行（117）の回の件数と結果'),
    ('deal_stall_113_runs', 'day', '止まった案件の見張り（113）の件数'),
    ('owner_decision_counts', 'day', '松野さんの判断の件数（場所と種類ごと）'),
    ('watch_status_ops', null, '運用の見張りの今の状態'),
    ('mac_watch_status', null, 'Mac の見張りの今の状態'),
    ('rental_mq_monthly', null, '賃貸の月ごとの損益の要素（個人・法人別。2026年1月から）'),
    ('rental_txn_monthly', null, '賃貸の入出金の月・科目ごとの合計。ローン返済は元金と利息の合計'),
    ('rental_bs_check', null, '賃貸の月次BSの締め月・明細の基準日・貸借の差（最新の版）')
  ) c(name, day_expr, description);

revoke all on jugemu_private.catalog, jugemu_private.v_rental_mq_monthly, jugemu_private.v_rental_txn_monthly, jugemu_private.v_rental_bs_check
  from public, anon, authenticated, service_role;
grant select on jugemu_private.catalog, jugemu_private.v_rental_mq_monthly, jugemu_private.v_rental_txn_monthly, jugemu_private.v_rental_bs_check
  to jugemu_reader;

commit;
