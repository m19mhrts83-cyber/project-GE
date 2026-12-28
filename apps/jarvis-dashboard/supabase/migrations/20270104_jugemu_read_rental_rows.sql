-- ジュゲムの読み口に賃貸の明細を足す（アイテム673・2026-12-28 松野さん「明細も見せる」・本番に適用済み）。20270103 の後に当てる
-- 当て直すと catalog が17に戻る。その後に非公開側の分も当てる。
-- 足すのは明細の額（1件ずつ）と金融機関名だけ。摘要・メモ・支店・口座番号・カード番号・取引先・物件は出さない。
-- 金融機関名は「〜銀行」の部分だけを取り、銀行以外は「カード」か 'other' にする。

begin;

create or replace view jugemu_private.v_rental_txn_rows as
  select txn_date, entity,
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
         case when acct ~ '^MUFG' then 'MUFG'
              when acct ~ '^[A-Za-zぁ-んァ-ヶー一-龠]{1,12}銀行' then substring(acct from '^[A-Za-zぁ-んァ-ヶー一-龠]{1,12}?銀行')
              when acct ~ 'カード|アメリカン・エキスプレス' then 'カード'
              else 'other' end as bank,
         income_jpy, expense_jpy
    from (select t.*, ltrim(coalesce(nullif(t.from_account, '-'), t.to_account), '★ ') as acct
            from public.kurashift_finance_transactions t) x
   where txn_date >= date '2026-01-01' and kind in ('rent_income', 'rental_expense', 'repair')
     and entity in ('personal', 'corporate');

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
    ('rental_bs_check', null, '賃貸の月次BSの締め月・明細の基準日・貸借の差（最新の版）'),
    ('rental_txn_rows', 'txn_date', '賃貸の入出金の明細（日付・科目・額・金融機関名）')
  ) c(name, day_expr, description);

revoke all on jugemu_private.catalog, jugemu_private.v_rental_txn_rows
  from public, anon, authenticated, service_role;
grant select on jugemu_private.catalog, jugemu_private.v_rental_txn_rows
  to jugemu_reader;

commit;
