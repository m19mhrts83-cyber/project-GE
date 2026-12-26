-- 本番には 2026-12-24 に apply_migration（kurashift_re_deal_field_values_check_owner_due）で適用済み。
-- リポの記録を本番に合わせるためのファイル（if not exists なので再適用しても害なし）。
alter table public.kurashift_re_deal_field_values
  add column if not exists check_owner text,
  add column if not exists check_due date;

comment on column public.kurashift_re_deal_field_values.check_owner is '未確認の項目を確かめる担当（ボット名か人）';
comment on column public.kurashift_re_deal_field_values.check_due is '未確認の項目を次に確かめる日';

create index if not exists kurashift_re_deal_field_values_check_due_idx
  on public.kurashift_re_deal_field_values (check_due) where check_due is not null;
