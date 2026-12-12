-- 判断ログに確信度と見直し日（owner_decisions）— 2026-12-12 松野さん了承・アイテム458 E
-- 足すだけ。既存の行は空（null）のまま。
--   confidence  : 高 / 中 / 低（判断した時の確信度。空＝まだ付けていない）
--   review_on   : 見直す日。この日を過ぎても reviewed_on が空の判断が「見直し待ち」
--   reviewed_on : 見直した日（見直し待ちの一覧から外すために、足した）
-- 一覧の口: scripts/jarvis_decisions_review_due.py ／ KPI タブは「見直し待ちの数」だけ。

alter table public.owner_decisions add column if not exists confidence text;
alter table public.owner_decisions add column if not exists review_on date;
alter table public.owner_decisions add column if not exists reviewed_on date;

do $$
begin
  if not exists (select 1 from pg_constraint where conname = 'owner_decisions_confidence_check') then
    alter table public.owner_decisions
      add constraint owner_decisions_confidence_check check (confidence is null or confidence in ('高', '中', '低'));
  end if;
end $$;

create index if not exists owner_decisions_review_due_idx on public.owner_decisions (review_on) where review_on is not null and reviewed_on is null;
