-- KURASHIFT の月別予算に、収入の計画を持てるようにする（series = 'plan_income'）。
-- 支出の計画は今までどおり series = 'plan'。表の中身は変えない。
--
-- 戻し方（収入の行が残っていると制約を戻せないので、先に消す）:
--   delete from public.kurashift_lifeplan_budget_rows where series = 'plan_income';
--   alter table public.kurashift_lifeplan_budget_rows
--     drop constraint if exists kurashift_lifeplan_budget_rows_series_check,
--     add constraint kurashift_lifeplan_budget_rows_series_check
--       check (series in ('plan', 'actual_col', 'unknown'));

alter table public.kurashift_lifeplan_budget_rows
  drop constraint if exists kurashift_lifeplan_budget_rows_series_check,
  add constraint kurashift_lifeplan_budget_rows_series_check
    check (series in ('plan', 'actual_col', 'unknown', 'plan_income'));
