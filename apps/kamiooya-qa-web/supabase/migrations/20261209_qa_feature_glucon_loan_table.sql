-- Preparation only. Apply after explicit production approval (松野さんの一言の後)。
-- スイッチ glucon_loan_table: 「2026年11月のグルコンの融資情報を一覧にして」を運営の一覧と同じ列の表で答える（2026-12-09）。
-- まず松野さんだけ（answer_feedback と同じ owner）に出す。reviewers・管理者全員には広げない。
insert into public.qa_feature_flags(feature, stage, owner_ids, reviewer_ids, note)
select 'glucon_loan_table', 'owner', owner_ids, '{}'::text[],
  'グルコンの融資情報を、運営の「グルコン融資情報一覧」と同じ列の表で答える（字幕の融資情報の部分＋同じ期間のフォーラム融資情報1）'
from public.qa_feature_flags where feature = 'answer_feedback'
on conflict (feature) do nothing;
