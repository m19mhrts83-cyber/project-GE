-- ボット用アカウントの DB 権限を、trade-desk の API（lib/botGuard.ts）と同じ線にそろえる（アイテム373 C）。
--
-- 今（20261129_app_members_b_policies.sql の後）:
--   kurashift_money_ops / kurashift_jobs は「名簿の人（owner と bot）」が全操作できる。
--   API では bot は 403 になる操作（資金移動の承認・実行・完了、秘密の登録）も、
--   ブラウザから supabase-js で直接たたけば通ってしまう。
--
-- この後:
--   kurashift_money_ops
--     - 読む: 名簿の人（変更なし）
--     - 作る: owner は何でも。bot は status が approved / executing / done 以外（下書き・検討中など）だけ
--     - 直す: owner は何でも。bot は「今も直した後も」approved / executing / done でない行だけ
--     - 消す: owner だけ
--   kurashift_jobs
--     - 読む: 名簿の人（変更なし）
--     - 作る・直す: owner は何でも。bot は job_type が secrets_upsert でない行だけ
--     - 消す: owner だけ
--   service_role（GitHub Actions・Mac のスクリプト・サーバ処理）は規則の外なので変わらない。
--
-- 前提: private.app_is_member() / private.app_is_owner()（20261129_app_members_a_table.sql）。
-- 何度当てても同じ結果になる（drop policy if exists → create）。
-- 適用は松野さんの了承のあと（このファイルを置いただけでは本番は変わらない）。

begin;

-- ---- kurashift_money_ops ----
drop policy if exists kurashift_money_ops_members on public.kurashift_money_ops;
drop policy if exists kurashift_money_ops_members_select on public.kurashift_money_ops;
drop policy if exists kurashift_money_ops_owner on public.kurashift_money_ops;
drop policy if exists kurashift_money_ops_bot_insert on public.kurashift_money_ops;
drop policy if exists kurashift_money_ops_bot_update on public.kurashift_money_ops;

create policy kurashift_money_ops_members_select on public.kurashift_money_ops
  for select to authenticated
  using ((select private.app_is_member()));

create policy kurashift_money_ops_owner on public.kurashift_money_ops
  for all to authenticated
  using ((select private.app_is_owner()))
  with check ((select private.app_is_owner()));

create policy kurashift_money_ops_bot_insert on public.kurashift_money_ops
  for insert to authenticated
  with check (
    (select private.app_is_member())
    and coalesce(status, '') not in ('approved', 'executing', 'done')
  );

create policy kurashift_money_ops_bot_update on public.kurashift_money_ops
  for update to authenticated
  using (
    (select private.app_is_member())
    and coalesce(status, '') not in ('approved', 'executing', 'done')
  )
  with check (
    (select private.app_is_member())
    and coalesce(status, '') not in ('approved', 'executing', 'done')
  );

-- ---- kurashift_jobs ----
drop policy if exists kurashift_jobs_members on public.kurashift_jobs;
drop policy if exists kurashift_jobs_members_select on public.kurashift_jobs;
drop policy if exists kurashift_jobs_owner on public.kurashift_jobs;
drop policy if exists kurashift_jobs_bot_insert on public.kurashift_jobs;
drop policy if exists kurashift_jobs_bot_update on public.kurashift_jobs;

create policy kurashift_jobs_members_select on public.kurashift_jobs
  for select to authenticated
  using ((select private.app_is_member()));

create policy kurashift_jobs_owner on public.kurashift_jobs
  for all to authenticated
  using ((select private.app_is_owner()))
  with check ((select private.app_is_owner()));

create policy kurashift_jobs_bot_insert on public.kurashift_jobs
  for insert to authenticated
  with check (
    (select private.app_is_member())
    and job_type <> 'secrets_upsert'
  );

create policy kurashift_jobs_bot_update on public.kurashift_jobs
  for update to authenticated
  using (
    (select private.app_is_member())
    and job_type <> 'secrets_upsert'
  )
  with check (
    (select private.app_is_member())
    and job_type <> 'secrets_upsert'
  );

commit;

-- 戻す時（緊急用・本人の了承のうえで）:
--   上で作った 8 本を drop し、20261129 の形
--   create policy <表>_members on public.<表> for all to authenticated
--     using ((select private.app_is_member())) with check ((select private.app_is_member()));
--   を2表に作り直す。
