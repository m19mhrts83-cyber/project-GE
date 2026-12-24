-- Preparation only. Apply after explicit production approval (松野さんの一言の後)。
-- スイッチ long_chat_light: 長いチャットで Chrome が固まるのを防ぐ（2026-12-25、A-1/A-2）。
-- 10往復を超えたら「新しいチャットをおすすめします」と「新しいチャットを始める」を出し、
-- 描くのは最新20往復だけ（前は「以前のやり取りを表示」）。回答の変換結果は本文ごとに覚えて使い回す。
-- まず松野さんだけ（answer_feedback と同じ owner）に出す。全員（all）は松野さんの画面確認の後、別に合図。
insert into public.qa_feature_flags(feature, stage, owner_ids, reviewer_ids, note)
select 'long_chat_light', 'owner', owner_ids, '{}'::text[],
  '長いチャットを軽くする（10往復超で新しいチャットの案内、最新20往復だけ描く、回答の変換結果を使い回す）'
from public.qa_feature_flags where feature = 'answer_feedback'
on conflict (feature) do nothing;
