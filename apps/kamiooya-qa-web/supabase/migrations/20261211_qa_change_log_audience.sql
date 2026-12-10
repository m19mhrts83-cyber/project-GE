-- 改善履歴の見せる相手（2026-12-11 松野さん「会員の皆さんに見せる改善履歴と、管理者に見せる改善履歴を区分け」）。
-- 'members' = 会員全員（今までの行はすべてこれ＝今の見え方のまま）、'admins' = 管理者（admin・master_admin）だけ。管理者は両方見る。
-- 役割で絞るのは raimo-auth（lib/changeLog.ts）。機能が全員に出た日に 'admins' → 'members' へ移す。
alter table public.qa_change_log
  add column if not exists audience text not null default 'members';
do $$ begin
  if not exists (select 1 from pg_constraint where conname = 'qa_change_log_audience_check') then
    alter table public.qa_change_log
      add constraint qa_change_log_audience_check check (audience in ('members', 'admins'));
  end if;
end $$;
notify pgrst, 'reload schema';
