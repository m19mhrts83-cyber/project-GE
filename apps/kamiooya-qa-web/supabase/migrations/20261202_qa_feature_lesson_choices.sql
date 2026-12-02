-- Re-running the release preserves the operator's current rollout stage.
insert into public.qa_feature_flags(feature, stage, owner_ids, reviewer_ids, note)
select 'lesson_choices', 'owner', owner_ids, '{}'::text[], '候補の講座を選んで字幕を要約'
from public.qa_feature_flags where feature = 'named_lesson_summary'
  and cardinality(owner_ids) = 1
on conflict (feature) do nothing;
