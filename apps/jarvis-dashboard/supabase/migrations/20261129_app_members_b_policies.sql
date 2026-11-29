-- 権限の整理（2/2）: ログインした人なら誰でも、だった規則を名簿で確かめる形に差し替える。
--
-- 前提: 20261129_app_members_a_table.sql を当て、private.app_members に本人（owner）を入れてあること。
--       owner が1人もいなければ何も変えずに止まる（本人が締め出されないように）。
-- 結果:
--   - お金・家計の表（下の owner_patterns に合う表）: owner だけが読み書きできる。
--   - それ以外の表: 名簿に載った人（owner と bot）が読み書きできる。
--   - service_role は規則の外なので、GitHub Actions・Mac のスクリプト・サーバ処理は変わらない。
-- 1つのトランザクションで当てる（jarvis_supabase_apply_sql.py はファイル全体を1回で送る）。
-- 何度当てても同じ結果になる（差し替え済みの規則は対象にならない）。

do $$
declare
  -- owner だけにする表（表名の正規表現）。足す時はここに足し、B を当て直す。
  owner_patterns text[] := array[
    '^kurashift_finance_',
    '^kurashift_household_',
    '^kurashift_lifeplan_',
    '^kurashift_loan_tracker_',
    '^kurashift_money_ops$',
    '^kurashift_mq_',
    '^kurashift_tax_',
    '^kurashift_plan_snapshots$',
    '^kurashift_re_(actuals|annual_plans|gl_lines|statements)$',
    '^liquidity_',
    '^securities_',
    '^portfolio_',
    '^trade_',
    '^cashflow_',
    '^subscription_services$',
    '^metrics$'
  ];
  r record;
  is_owner boolean;
  fn text;
  pol text;
  n_owner int := 0;
  n_member int := 0;
  n_left int;
begin
  if not exists (select 1 from private.app_members where role = 'owner') then
    raise exception 'private.app_members に owner がいません。A を当てて本人を登録してから B を当ててください。';
  end if;

  for r in
    select p.tablename, p.policyname, p.cmd
    from pg_policies p
    where p.schemaname = 'public'
      and p.roles = array['authenticated']::name[]
      and p.qual = 'true'
      and (p.with_check = 'true' or (p.cmd = 'SELECT' and p.with_check is null))
    order by p.tablename, p.policyname
  loop
    is_owner := exists (select 1 from unnest(owner_patterns) x where r.tablename ~ x);
    fn := case when is_owner then '(select private.app_is_owner())' else '(select private.app_is_member())' end;
    pol := r.tablename || case when is_owner then '_owner' else '_members' end
                       || case when r.cmd = 'ALL' then '' else '_' || lower(r.cmd) end;

    execute format('drop policy %I on public.%I', r.policyname, r.tablename);
    if r.cmd = 'ALL' then
      execute format('create policy %I on public.%I for all to authenticated using (%s) with check (%s)',
                     pol, r.tablename, fn, fn);
    elsif r.cmd = 'SELECT' then
      execute format('create policy %I on public.%I for select to authenticated using (%s)',
                     pol, r.tablename, fn);
    elsif r.cmd = 'INSERT' then
      execute format('create policy %I on public.%I for insert to authenticated with check (%s)',
                     pol, r.tablename, fn);
    else
      execute format('create policy %I on public.%I for %s to authenticated using (%s) with check (%s)',
                     pol, r.tablename, lower(r.cmd), fn, fn);
    end if;

    if is_owner then n_owner := n_owner + 1; else n_member := n_member + 1; end if;
  end loop;

  -- 税の書類（Storage）は owner だけ
  if exists (select 1 from pg_policies where schemaname = 'storage' and tablename = 'objects'
             and policyname = 'kurashift_tax_objects_select') then
    drop policy kurashift_tax_objects_select on storage.objects;
    create policy kurashift_tax_objects_owner_select on storage.objects
      for select to authenticated
      using (bucket_id = 'kurashift-tax' and (select private.app_is_owner()));
  end if;

  select count(*) into n_left
  from pg_policies p
  where p.schemaname = 'public'
    and 'authenticated' = any (p.roles)
    and (p.qual = 'true' or p.with_check = 'true');
  if n_left > 0 then
    raise exception 'まだ true のままの規則が % 件あります（想定外の形）。中身を確かめてください。', n_left;
  end if;

  raise notice '差し替え: owner だけ % 件 / 名簿の人 % 件', n_owner, n_member;
end
$$;

-- 新しい表を作る時の規則（この後に作る表もこの形にする）:
--   create policy <表>_members on public.<表> for all to authenticated
--     using ((select private.app_is_member())) with check ((select private.app_is_member()));
--   お金・家計の表は private.app_is_owner() にし、上の owner_patterns にも足す。
--
-- 戻す時（緊急用。名簿で困った時だけ。本人の了承のうえで）:
--   B で作った規則（<表>_owner / <表>_members）を消し、for all to authenticated using (true) with check (true) を作り直す。
--   手順は非公開の点検記録に置いてある。
