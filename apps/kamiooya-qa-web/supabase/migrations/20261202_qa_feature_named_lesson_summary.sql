-- Preparation only. Apply after explicit production approval.
-- Copy only the existing named owners, never reviewers or all administrators.
insert into public.qa_feature_flags(feature, stage, owner_ids, reviewer_ids, note)
select 'named_lesson_summary', 'owner', owner_ids, '{}'::text[],
  '講座名・WeStudyレッスンURLで指定された動画の字幕を優先して回答'
from public.qa_feature_flags where feature = 'answer_feedback'
on conflict (feature) do nothing;
