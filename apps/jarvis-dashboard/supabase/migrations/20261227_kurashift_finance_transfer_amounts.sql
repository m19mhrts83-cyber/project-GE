-- 月次 BS（アイテム654）: 口座の残高をさかのぼるため、Zaim CSV の「振替」「残高調整」を残す
alter table public.kurashift_finance_transactions
  add column if not exists transfer_jpy numeric,
  add column if not exists adjustment_jpy numeric;

comment on column public.kurashift_finance_transactions.transfer_jpy is
  '口座間の振替の額（円）。Zaim CSV の「振替」。収入・支出には出ない';
comment on column public.kurashift_finance_transactions.adjustment_jpy is
  '残高調整の額（円・符号つき）。Zaim CSV の「残高調整」';

-- 法人税は G の下（F に入れない）。支払いは現金の出だけに数える
update public.kurashift_mq_account_map
   set mq_element = 'cash_out'
 where business_line = 'realestate'
   and category_match = '賃貸'
   and subcategory_match = '法人税'
   and mq_element = 'f';
